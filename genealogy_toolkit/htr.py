from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image

from .downloader import hash_file
from .imaging import prepare_document_packet

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_KRAKEN_BINARY = ROOT / "scripts" / "kraken_wrapper.sh"
DEFAULT_KRAKEN_MODEL = (
    ROOT
    / "models"
    / "kraken"
    / "party-multilingual-20642057"
    / "model.safetensors"
)


@dataclass(frozen=True)
class HTRResult:
    text: str
    text_path: Path
    image_path: Path
    metadata_path: Path
    engine: str
    model_path: Path


def resolve_kraken_binary(path: str | Path | None = None) -> Path:
    if path is not None:
        candidate = Path(path).expanduser().resolve()
    elif DEFAULT_KRAKEN_BINARY.is_file():
        candidate = DEFAULT_KRAKEN_BINARY.resolve()
    else:
        discovered = shutil.which("kraken")
        if discovered is None:
            raise RuntimeError(
                "Kraken HTR is required for --preset handwriting. "
                "Run scripts/setup_kraken.sh or provide --kraken-bin."
            )
        candidate = Path(discovered).resolve()
    if not candidate.is_file() or not os.access(candidate, os.X_OK):
        raise RuntimeError(f"Kraken executable is missing or not executable: {candidate}")
    return candidate


def resolve_kraken_model(path: str | Path | None = None) -> Path:
    candidate = (
        Path(path).expanduser().resolve()
        if path is not None
        else DEFAULT_KRAKEN_MODEL.resolve()
    )
    if not candidate.is_file():
        raise RuntimeError(
            "A Kraken recognition model is required for --preset handwriting. "
            f"Expected {candidate}. Run scripts/setup_kraken.sh or provide "
            "--kraken-model."
        )
    return candidate


@lru_cache(maxsize=16)
def _model_sha256(path: str) -> str:
    return hash_file(Path(path))


def _kraken_version(binary: Path) -> str:
    result = subprocess.run(
        [str(binary), "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    value = (result.stdout or result.stderr).strip()
    return value or "unknown"


def run_kraken(
    image_path: str | Path,
    output_dir: str | Path,
    *,
    model_path: str | Path | None = None,
    binary_path: str | Path | None = None,
    device: str = "cpu",
    threads: int | None = None,
    layout: str = "auto",
    force: bool = False,
) -> HTRResult:
    source = Path(image_path).resolve()
    binary = resolve_kraken_binary(binary_path)
    model = resolve_kraken_model(model_path)
    destination = Path(output_dir).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    text_path = destination / "kraken.txt"
    metadata_path = destination / "kraken_manifest.json"

    packet = prepare_document_packet(
        source,
        destination / "document",
        preset="handwriting",
        deskew=True,
        detect_tables=True,
    )
    normalized = Path(packet["variants"]["normalized"]).resolve()
    if layout not in {"auto", "page", "line"}:
        raise ValueError("Kraken layout must be auto, page or line")
    with Image.open(normalized) as image:
        width, height = image.size
    effective_layout = (
        "line" if layout == "auto" and width >= height * 4 else layout
    )
    if effective_layout == "auto":
        effective_layout = "page"
    thread_count = threads or max(1, min(4, os.cpu_count() or 1))
    command = [
        str(binary),
        "-i",
        str(normalized),
        str(text_path),
        "--device",
        device,
        "--threads",
        str(thread_count),
        "--raise-on-error",
    ]
    if effective_layout == "page":
        command.extend(["segment", "--baseline"])
    command.extend(
        [
            "ocr",
            "--model",
            str(model),
            "--num-line-workers",
            "0",
        ]
    )
    if effective_layout == "line":
        command.append("--no-segmentation")

    if force or not text_path.exists():
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            details = (result.stderr or result.stdout).strip()
            raise RuntimeError(f"Kraken failed for {source}: {details}")
        if not text_path.is_file():
            raise RuntimeError(
                f"Kraken reported success but did not create {text_path}"
            )
        execution = {
            "returncode": result.returncode,
            "stdout": result.stdout[-4000:],
            "stderr": result.stderr[-4000:],
        }
    else:
        execution = {"cached": True}

    text = text_path.read_text(encoding="utf-8", errors="replace")
    metadata = {
        "version": 1,
        "engine": "kraken-party",
        "kraken_version": _kraken_version(binary),
        "source_image": str(source),
        "normalized_image": str(normalized),
        "text_path": str(text_path),
        "model": {
            "path": str(model),
            "sha256": _model_sha256(str(model)),
            "source": "https://zenodo.org/records/20642057",
            "doi": "10.5281/zenodo.20642057",
        },
        "device": device,
        "threads": thread_count,
        "layout": effective_layout,
        "image_size": {"width": width, "height": height},
        "command": command,
        "document_manifest": packet["manifest_path"],
        "execution": execution,
    }
    metadata_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return HTRResult(
        text=text,
        text_path=text_path,
        image_path=normalized,
        metadata_path=metadata_path,
        engine="kraken-party",
        model_path=model,
    )
