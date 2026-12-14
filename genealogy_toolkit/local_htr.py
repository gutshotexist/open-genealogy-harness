from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from statistics import median
from typing import Any

from PIL import Image

from .downloader import hash_file
from .htr import DEFAULT_KRAKEN_BINARY
from .imaging import prepare_document_packet

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HTR_PYTHON = ROOT / ".venv-htr" / "bin" / "python"
DEFAULT_TROCR_MODEL = (
    ROOT / "models" / "htr" / "kansallisarkisto-cyrillic-large-handwritten"
)
DEFAULT_CRNN_MODEL = (
    ROOT / "models" / "htr" / "crnn-ctc-ukrainian" / "best_model.pt"
)


@dataclass(frozen=True)
class LocalHTRResult:
    text: str
    text_path: Path
    image_path: Path
    metadata_path: Path
    engine: str
    mean_confidence: float | None


def _executable(path: str | Path | None, default: Path, label: str) -> Path:
    # Do not resolve venv/bin/python: it is intentionally a symlink to the
    # base interpreter, and resolving it would bypass the virtual environment.
    candidate = (
        Path(path).expanduser().absolute()
        if path
        else default.expanduser().absolute()
    )
    if not candidate.is_file() or not os.access(candidate, os.X_OK):
        raise RuntimeError(f"{label} is missing or not executable: {candidate}")
    return candidate


def resolve_local_model(
    engine: str,
    path: str | Path | None = None,
) -> Path:
    default = DEFAULT_TROCR_MODEL if engine == "trocr" else DEFAULT_CRNN_MODEL
    candidate = Path(path).expanduser().resolve() if path else default.resolve()
    required = (
        candidate / "model.safetensors"
        if engine == "trocr" and candidate.is_dir()
        else candidate
    )
    if not required.is_file():
        raise RuntimeError(
            f"Local {engine} HTR model is missing: {required}. "
            "Run scripts/setup_local_htr.sh."
        )
    return candidate


@lru_cache(maxsize=16)
def _model_sha256(path: str) -> str:
    candidate = Path(path)
    weights = (
        candidate / "model.safetensors"
        if candidate.is_dir()
        else candidate
    )
    return hash_file(weights)


def _segment_page(
    image_path: Path,
    output_dir: Path,
    *,
    document_packet: dict[str, Any],
    kraken_binary: str | Path | None,
    threads: int,
    force: bool,
) -> tuple[Path, list[dict[str, Any]]]:
    binary = _executable(
        kraken_binary,
        DEFAULT_KRAKEN_BINARY,
        "Kraken line segmenter",
    )
    segmentation_path = output_dir / "segmentation.json"
    if force or not segmentation_path.is_file():
        command = [
            str(binary),
            "-i",
            str(image_path),
            str(segmentation_path),
            "--device",
            "cpu",
            "--threads",
            str(threads),
            "--raise-on-error",
            "segment",
            "--baseline",
        ]
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            details = (result.stderr or result.stdout).strip()
            raise RuntimeError(f"Kraken line segmentation failed: {details}")

    payload = json.loads(segmentation_path.read_text(encoding="utf-8"))
    fragments: list[dict[str, Any]] = []
    for source_index, line in enumerate(payload.get("lines") or [], start=1):
        boundary = line.get("boundary") or []
        if len(boundary) < 3:
            continue
        xs = [int(point[0]) for point in boundary]
        ys = [int(point[1]) for point in boundary]
        width = max(xs) - min(xs)
        height = max(ys) - min(ys)
        if width < 40 or height < 8:
            continue
        baseline = line.get("baseline") or []
        fragments.append(
            {
                "source_index": source_index,
                "source_id": line.get("id"),
                "boundary": boundary,
                "bbox": [min(xs), min(ys), max(xs), max(ys)],
                "baseline_y": (
                    float(median(point[1] for point in baseline))
                    if baseline
                    else float(max(ys))
                ),
            }
        )
    entries = _merge_segmented_lines(
        fragments,
        width=int(document_packet["width"]),
        height=int(document_packet["height"]),
        rows=document_packet.get("rows") or [],
        vertical_lines=(
            document_packet.get("table", {}).get("vertical_lines") or []
        ),
    )
    entries.sort(key=lambda entry: entry["sort_key"])
    return segmentation_path, entries


def _merge_segmented_lines(
    fragments: list[dict[str, Any]],
    *,
    width: int,
    height: int,
    rows: list[dict[str, Any]],
    vertical_lines: list[int],
) -> list[dict[str, Any]]:
    """Merge Kraken baseline fragments into complete lines within columns.

    The generic baseline detector often emits several polygons for one
    cursive line.  Document analysis independently finds text-band centers
    and vertical ruling, which provide stable anchors for joining those
    fragments without merging neighboring table columns.
    """

    if not fragments:
        return []
    minimum_column_width = max(80, round(width * 0.07))
    boundaries = [0]
    boundaries.extend(
        sorted({int(value) for value in vertical_lines if 0 < value < width})
    )
    boundaries.append(width)
    columns = [
        (left, right)
        for left, right in zip(boundaries, boundaries[1:])
        if right - left >= minimum_column_width
    ]
    if not columns:
        columns = [(0, width)]

    anchors = sorted(
        float(row["y"]) + float(row["height"]) / 2
        for row in rows
        if int(row.get("height", 0)) > 0
    )
    fragment_heights = [
        max(1, int(entry["bbox"][3]) - int(entry["bbox"][1]))
        for entry in fragments
    ]
    typical_height = float(median(fragment_heights))
    if len(anchors) >= 2:
        typical_gap = float(
            median(
                right - left
                for left, right in zip(anchors, anchors[1:])
                if right > left
            )
        )
        anchor_tolerance = max(24.0, typical_gap * 0.48)
    else:
        anchor_tolerance = max(24.0, typical_height * 1.8)

    grouped: dict[tuple[str, float, int], list[dict[str, Any]]] = {}
    unmatched_centers: list[float] = []
    for entry in sorted(fragments, key=lambda item: item["baseline_y"]):
        left, _, right, _ = entry["bbox"]
        center_x = (left + right) / 2
        column_index = next(
            (
                index
                for index, (column_left, column_right) in enumerate(columns)
                if column_left <= center_x <= column_right
            ),
            None,
        )
        if column_index is None:
            continue

        baseline_y = float(entry["baseline_y"])
        nearest_anchor = (
            min(anchors, key=lambda value: abs(value - baseline_y))
            if anchors
            else None
        )
        if (
            nearest_anchor is not None
            and abs(nearest_anchor - baseline_y) <= anchor_tolerance
        ):
            group_key = ("anchor", nearest_anchor, column_index)
        else:
            cluster_tolerance = max(15.0, typical_height * 0.65)
            nearest_cluster = (
                min(
                    unmatched_centers,
                    key=lambda value: abs(value - baseline_y),
                )
                if unmatched_centers
                else None
            )
            if (
                nearest_cluster is None
                or abs(nearest_cluster - baseline_y) > cluster_tolerance
            ):
                unmatched_centers.append(baseline_y)
                nearest_cluster = baseline_y
            group_key = ("extra", nearest_cluster, column_index)
        grouped.setdefault(group_key, []).append(entry)

    merged: list[dict[str, Any]] = []
    for (group_kind, group_y, column_index), items in grouped.items():
        column_left, column_right = columns[column_index]
        ink_left = min(int(item["bbox"][0]) for item in items)
        ink_right = max(int(item["bbox"][2]) for item in items)
        ink_width = ink_right - ink_left
        if ink_width < max(40, round((column_right - column_left) * 0.08)):
            continue
        top = min(int(item["bbox"][1]) for item in items)
        bottom = max(int(item["bbox"][3]) for item in items)
        padding = max(6, round(typical_height * 0.25))
        merged.append(
            {
                "source_indices": [
                    item["source_index"] for item in items
                ],
                "source_ids": [item.get("source_id") for item in items],
                "source_boundaries": [
                    item["boundary"] for item in items
                ],
                "group_kind": group_kind,
                "bbox": [
                    column_left,
                    max(0, top - padding),
                    column_right,
                    min(height, bottom + padding),
                ],
                "sort_key": [group_y, column_left],
            }
        )
    return merged


def _line_crops(
    image_path: Path,
    entries: list[dict[str, Any]],
    output_dir: Path,
) -> list[dict[str, Any]]:
    output_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(image_path) as source:
        image = source.convert("RGB")
    requests: list[dict[str, Any]] = []
    for order, entry in enumerate(entries, start=1):
        left, top, right, bottom = entry["bbox"]
        padding = max(4, round((bottom - top) * 0.12))
        box = (
            max(0, left - padding),
            max(0, top - padding),
            min(image.width, right + padding),
            min(image.height, bottom + padding),
        )
        crop_path = output_dir / f"line_{order:04d}.png"
        image.crop(box).save(crop_path)
        entry["order"] = order
        entry["crop_box"] = list(box)
        entry["crop_path"] = str(crop_path.resolve())
        requests.append(
            {
                "id": f"line-{order:04d}",
                "path": str(crop_path.resolve()),
            }
        )
    return requests


def run_local_htr(
    image_path: str | Path,
    output_dir: str | Path,
    *,
    engine: str = "trocr",
    model_path: str | Path | None = None,
    python_path: str | Path | None = None,
    kraken_binary: str | Path | None = None,
    layout: str = "auto",
    threads: int = 4,
    batch_size: int = 1,
    force: bool = False,
) -> LocalHTRResult:
    if engine not in {"trocr", "crnn-ctc"}:
        raise ValueError("Local HTR engine must be trocr or crnn-ctc")
    if layout not in {"auto", "page", "line"}:
        raise ValueError("HTR layout must be auto, page or line")

    source = Path(image_path).resolve()
    destination = Path(output_dir).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    text_path = destination / "local_htr.txt"
    metadata_path = destination / "local_htr_manifest.json"
    worker_result_path = destination / "worker_result.json"
    request_path = destination / "worker_request.json"
    model = resolve_local_model(engine, model_path)
    python = _executable(
        python_path,
        DEFAULT_HTR_PYTHON,
        "Local HTR Python",
    )

    if not force and text_path.is_file() and metadata_path.is_file():
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        return LocalHTRResult(
            text=text_path.read_text(encoding="utf-8", errors="replace"),
            text_path=text_path,
            image_path=Path(metadata["recognition_image"]),
            metadata_path=metadata_path,
            engine=metadata["engine"],
            mean_confidence=metadata.get("mean_confidence"),
        )

    packet = prepare_document_packet(
        source,
        destination / "document",
        preset="handwriting",
        deskew=True,
        detect_tables=True,
    )
    normalized = Path(packet["variants"]["normalized"]).resolve()
    with Image.open(source) as source_image:
        width, height = source_image.size
    effective_layout = (
        "line" if layout == "auto" and width >= height * 4 else layout
    )
    if effective_layout == "auto":
        effective_layout = "page"

    segmentation_path: Path | None = None
    line_entries: list[dict[str, Any]] = []
    if effective_layout == "line":
        recognition_image = source
        requests = [{"id": "line-0001", "path": str(source)}]
    else:
        recognition_image = normalized
        segmentation_path, line_entries = _segment_page(
            recognition_image,
            destination,
            document_packet=packet,
            kraken_binary=kraken_binary,
            threads=threads,
            force=force,
        )
        requests = _line_crops(
            recognition_image,
            line_entries,
            destination / "lines",
        )
        if not requests:
            raise RuntimeError(f"No text lines detected in {source}")

    request_path.write_text(
        json.dumps({"images": requests}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    command = [
        str(python),
        "-m",
        "genealogy_toolkit.htr_worker",
        "--engine",
        engine,
        "--model",
        str(model),
        "--request",
        str(request_path),
        "--output",
        str(worker_result_path),
        "--threads",
        str(max(1, threads)),
        "--batch-size",
        str(max(1, batch_size)),
    ]
    result = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        details = (result.stderr or result.stdout).strip()
        raise RuntimeError(f"Local {engine} HTR failed: {details}")
    worker_payload = json.loads(worker_result_path.read_text(encoding="utf-8"))
    worker_results = worker_payload.get("results") or []
    result_by_id = {entry["id"]: entry for entry in worker_results}

    text_lines: list[str] = []
    confidences: list[float] = []
    for request in requests:
        recognized = result_by_id.get(request["id"]) or {}
        text = (recognized.get("text") or "").strip()
        if text:
            text_lines.append(text)
        confidence = recognized.get("confidence")
        if confidence is not None:
            confidences.append(float(confidence))
    text = "\n".join(text_lines) + ("\n" if text_lines else "")
    text_path.write_text(text, encoding="utf-8")
    mean_confidence = (
        round(sum(confidences) / len(confidences) * 100, 2)
        if confidences
        else None
    )

    if line_entries:
        for entry in line_entries:
            recognized = result_by_id.get(f"line-{entry['order']:04d}") or {}
            entry["text"] = recognized.get("text")
            entry["confidence"] = recognized.get("confidence")

    engine_name = f"local-{engine}"
    metadata = {
        "version": 1,
        "engine": engine_name,
        "source_image": str(source),
        "recognition_image": str(recognition_image),
        "layout": effective_layout,
        "model": {
            "path": str(model),
            "sha256": _model_sha256(str(model)),
            "license": (
                "Apache-2.0"
                if engine in {"trocr", "crnn-ctc"}
                else None
            ),
            "source": (
                "https://huggingface.co/Kansallisarkisto/"
                "cyrillic-large-handwritten"
                if engine == "trocr"
                else "https://huggingface.co/achimrabus/crnn-ctc-ukrainian"
            ),
        },
        "document_manifest": packet["manifest_path"],
        "segmentation_path": str(segmentation_path) if segmentation_path else None,
        "text_path": str(text_path),
        "worker_request_path": str(request_path),
        "worker_result_path": str(worker_result_path),
        "line_count": len(requests),
        "lines": line_entries,
        "mean_confidence": mean_confidence,
        "worker": worker_payload,
        "command": command,
    }
    metadata_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return LocalHTRResult(
        text=text,
        text_path=text_path,
        image_path=recognition_image,
        metadata_path=metadata_path,
        engine=engine_name,
        mean_confidence=mean_confidence,
    )
