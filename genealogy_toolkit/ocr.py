from __future__ import annotations

import csv
import json
import re
import shutil
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .downloader import hash_file
from .htr import run_kraken
from .imaging import prepare_document_packet
from .local_htr import run_local_htr

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}
TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".json", ".xml", ".html", ".htm"}
PDF_EXTENSIONS = {".pdf"}
SUPPORTED_EXTENSIONS = IMAGE_EXTENSIONS | TEXT_EXTENSIONS | PDF_EXTENSIONS


@dataclass(frozen=True)
class OCRResult:
    page_number: int
    engine: str
    language: str | None
    preset: str
    text: str
    mean_confidence: float | None
    text_path: Path
    image_path: Path | None
    metadata_path: Path | None = None


def _require(command: str) -> str:
    path = shutil.which(command)
    if not path:
        raise RuntimeError(f"Required command is not installed: {command}")
    return path


def _mean_confidence(tsv_path: Path) -> float | None:
    if not tsv_path.exists():
        return None
    values: list[float] = []
    with tsv_path.open(encoding="utf-8", errors="replace") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            try:
                confidence = float(row.get("conf", "-1"))
            except ValueError:
                continue
            if confidence >= 0 and row.get("text", "").strip():
                values.append(confidence)
    if not values:
        return None
    return round(sum(values) / len(values), 2)


def _run_tesseract(
    image_path: Path,
    output_base: Path,
    *,
    language: str,
    psm: int,
    force: bool,
    preset: str,
    page_number: int,
) -> OCRResult:
    text_path = output_base.with_suffix(".txt")
    tsv_path = output_base.with_suffix(".tsv")
    if force or not text_path.exists():
        command = [
            _require("tesseract"),
            str(image_path),
            str(output_base),
            "-l",
            language,
            "--psm",
            str(psm),
            "txt",
            "tsv",
        ]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise RuntimeError(
                f"Tesseract failed for {image_path}: {result.stderr.strip()}"
            )
    text = text_path.read_text(encoding="utf-8", errors="replace")
    return OCRResult(
        page_number=page_number,
        engine="tesseract",
        language=language,
        preset=preset,
        text=text,
        mean_confidence=_mean_confidence(tsv_path),
        text_path=text_path.resolve(),
        image_path=image_path.resolve(),
    )


def _candidate_score(result: OCRResult) -> float:
    text = result.text
    alphanumeric = sum(character.isalnum() for character in text)
    visible = sum(not character.isspace() for character in text)
    cyrillic = len(re.findall(r"[А-Яа-яЁё]", text))
    line_lengths = [
        sum(character.isalnum() for character in line)
        for line in text.splitlines()
        if line.strip()
    ]
    confidence = result.mean_confidence or 0.0
    cyrillic_ratio = cyrillic / max(1, alphanumeric)
    density_bonus = min(alphanumeric, 1200) / 120.0
    mean_line_length = (
        sum(line_lengths) / len(line_lengths) if line_lengths else 0.0
    )
    coherence_bonus = min(mean_line_length, 80.0) / 4.0
    fragmented_ratio = (
        sum(length <= 2 for length in line_lengths) / len(line_lengths)
        if line_lengths
        else 1.0
    )
    noise_penalty = max(0, visible - alphanumeric * 2) / 100.0
    return round(
        confidence
        + density_bonus
        + cyrillic_ratio * 4.0
        + coherence_bonus
        - fragmented_ratio * 10.0
        - noise_penalty,
        3,
    )


def _consensus_terms(results: list[OCRResult], minimum_support: int = 2) -> list[str]:
    support: Counter[str] = Counter()
    display: dict[str, str] = {}
    for result in results:
        words = {
            word.lower()
            for word in re.findall(r"[0-9A-Za-zА-Яа-яЁё-]{3,}", result.text)
        }
        for word in words:
            support[word] += 1
            display.setdefault(word, word)
    terms = [
        display[word]
        for word, count in support.items()
        if count >= minimum_support and re.search(r"[А-Яа-яЁё]", word)
    ]
    return sorted(terms)[:400]


def _ensemble_ocr_image(
    image_path: Path,
    cache: Path,
    *,
    language: str,
    preset: str,
    page_number: int,
    force: bool,
    psm: int | None,
) -> OCRResult:
    if preset == "handwriting":
        raise RuntimeError(
            "Tesseract ensemble is disabled for handwriting; use an HTR engine"
        )
    packet_dir = cache / f"document_{page_number:04d}"
    packet = prepare_document_packet(
        image_path,
        packet_dir,
        preset=preset,
        deskew=True,
        detect_tables=True,
    )
    variants = {
        key: Path(value) for key, value in packet["variants"].items()
    }
    if psm is not None:
        plan = [
            ("normalized", psm),
            ("normalized_clean", psm),
            ("adaptive", psm),
        ]
    elif preset == "table":
        plan = [
            ("normalized_clean", 6),
            ("table_clean", 6),
            ("adaptive", 6),
            ("normalized", 11),
        ]
    else:
        plan = [
            ("normalized", 6),
            ("adaptive", 6),
            ("normalized_clean", 6),
        ]

    candidates: list[tuple[str, int, OCRResult]] = []
    for variant_name, segmentation_mode in plan:
        result = _run_tesseract(
            variants[variant_name],
            packet_dir / f"ocr_{variant_name}_psm{segmentation_mode}",
            language=language,
            psm=segmentation_mode,
            force=force,
            preset=f"{preset}:{variant_name}:psm{segmentation_mode}",
            page_number=page_number,
        )
        candidates.append((variant_name, segmentation_mode, result))

    row_entries = packet.get("rows", [])
    if 1 <= len(row_entries) <= 60:
        row_results: list[OCRResult] = []
        row_texts: list[str] = []
        for row_index, row in enumerate(row_entries, start=1):
            row_path = Path(row["path"])
            row_result = _run_tesseract(
                row_path,
                packet_dir / "rows" / f"ocr_row_{row_index:03d}",
                language=language,
                psm=7,
                force=force,
                preset=f"{preset}:rows:psm7",
                page_number=page_number,
            )
            row_results.append(row_result)
            if row_result.text.strip():
                row_texts.append(row_result.text.strip())
        combined_path = packet_dir / "ocr_rows_psm7.txt"
        combined_text = "\n".join(row_texts)
        combined_path.write_text(combined_text + "\n", encoding="utf-8")
        confidences = [
            result.mean_confidence
            for result in row_results
            if result.mean_confidence is not None
        ]
        candidates.append(
            (
                "detected_rows",
                7,
                OCRResult(
                    page_number=page_number,
                    engine="tesseract-rows",
                    language=language,
                    preset=f"{preset}:rows:psm7",
                    text=combined_text,
                    mean_confidence=(
                        round(sum(confidences) / len(confidences), 2)
                        if confidences
                        else None
                    ),
                    text_path=combined_path.resolve(),
                    image_path=variants["normalized_clean"].resolve(),
                ),
            )
        )

    ranked = sorted(
        candidates, key=lambda item: _candidate_score(item[2]), reverse=True
    )
    selected_variant, selected_psm, selected = ranked[0]
    consensus = _consensus_terms([item[2] for item in candidates])
    final_text = selected.text.rstrip()
    if consensus:
        final_text += "\n\n[OCR consensus terms]\n" + " ".join(consensus)
    final_text += "\n"
    final_path = packet_dir / "ensemble_selected.txt"
    final_path.write_text(final_text, encoding="utf-8")

    metadata = {
        "version": 1,
        "source_image": str(image_path),
        "page_number": page_number,
        "preset": preset,
        "language": language,
        "document_manifest": packet["manifest_path"],
        "selected": {
            "variant": selected_variant,
            "psm": selected_psm,
            "score": _candidate_score(selected),
            "confidence": selected.mean_confidence,
            "text_path": str(selected.text_path),
            "image_path": str(selected.image_path) if selected.image_path else None,
        },
        "consensus_terms": consensus,
        "candidates": [
            {
                "variant": variant_name,
                "psm": segmentation_mode,
                "engine": result.engine,
                "preset": result.preset,
                "score": _candidate_score(result),
                "confidence": result.mean_confidence,
                "text_path": str(result.text_path),
                "image_path": str(result.image_path) if result.image_path else None,
            }
            for variant_name, segmentation_mode, result in ranked
        ],
    }
    metadata_path = packet_dir / "ensemble_manifest.json"
    metadata_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return OCRResult(
        page_number=page_number,
        engine="tesseract-ensemble",
        language=language,
        preset=f"{preset}-ensemble",
        text=final_text,
        mean_confidence=selected.mean_confidence,
        text_path=final_path.resolve(),
        image_path=selected.image_path,
        metadata_path=metadata_path.resolve(),
    )


def _pdf_page_count(path: Path) -> int | None:
    pdfinfo = shutil.which("pdfinfo")
    if not pdfinfo:
        return None
    result = subprocess.run(
        [pdfinfo, str(path)], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        return None
    match = re.search(r"^Pages:\s+(\d+)", result.stdout, flags=re.MULTILINE)
    return int(match.group(1)) if match else None


def parse_pages(spec: str | None, total: int | None, default_limit: int = 25) -> list[int]:
    if spec in {None, ""}:
        end = min(total or default_limit, default_limit)
        return list(range(1, end + 1))
    if spec == "all":
        if total is None:
            raise ValueError("Cannot use --pages all because PDF page count is unknown")
        return list(range(1, total + 1))
    pages: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_text, end_text = part.split("-", 1)
            start, end = int(start_text), int(end_text)
            if end < start:
                raise ValueError(f"Invalid page range: {part}")
            pages.update(range(start, end + 1))
        else:
            pages.add(int(part))
    if total is not None and any(page > total for page in pages):
        raise ValueError(f"Requested page exceeds PDF page count ({total})")
    if any(page < 1 for page in pages):
        raise ValueError("PDF pages are numbered from 1")
    return sorted(pages)


def _digital_pdf_text(path: Path, output: Path, force: bool) -> str:
    if force or not output.exists():
        result = subprocess.run(
            [_require("pdftotext"), "-layout", str(path), str(output)],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            return ""
    return output.read_text(encoding="utf-8", errors="replace") if output.exists() else ""


HTR_ENGINES = ("local-trocr", "local-crnn", "kraken")


def _run_handwriting_htr(
    image_path: Path,
    output_dir: Path,
    *,
    page_number: int,
    language: str,
    preset: str,
    force: bool,
    htr_engine: str,
    kraken_model: str | Path | None,
    kraken_binary: str | Path | None,
    htr_layout: str,
    local_htr_model: str | Path | None,
    local_htr_python: str | Path | None,
    htr_threads: int,
    htr_batch_size: int,
    transkribus_model_id: int,
    transkribus_max_wait: int,
    psm: int | None = None,
    ensemble: bool | None = None,
) -> OCRResult:
    """Route one raster page to the right engine.

    Handwriting goes to a local HTR engine: NAF TrOCR by default (Kraken only
    segments lines), CRNN-CTC as a fast fallback, or Kraken Party end to end.
    Print, table and captcha presets go to Tesseract, with the multi-variant
    ensemble unless ``ensemble`` is explicitly False.
    """
    if htr_engine not in HTR_ENGINES:
        raise ValueError(
            f"Unknown HTR engine {htr_engine!r}; choose one of {', '.join(HTR_ENGINES)}"
        )
    if preset != "handwriting":
        cache = output_dir.parent
        if ensemble is False:
            return _run_tesseract(
                image_path,
                cache / f"tesseract_{page_number:04d}",
                language=language,
                psm=psm or 6,
                force=force,
                preset=preset,
                page_number=page_number,
            )
        return _ensemble_ocr_image(
            image_path,
            cache,
            language=language,
            preset=preset,
            page_number=page_number,
            force=force,
            psm=psm,
        )
    if htr_engine in {"local-trocr", "local-crnn"}:
        local = run_local_htr(
            image_path,
            output_dir.with_name(output_dir.name.replace("raster", htr_engine)),
            engine="trocr" if htr_engine == "local-trocr" else "crnn-ctc",
            model_path=local_htr_model,
            python_path=local_htr_python,
            kraken_binary=kraken_binary,
            layout=htr_layout,
            threads=htr_threads,
            batch_size=htr_batch_size,
            force=force,
        )
        return OCRResult(
            page_number=page_number,
            engine=local.engine,
            language=language,
            preset=preset,
            text=local.text,
            mean_confidence=local.mean_confidence,
            text_path=local.text_path,
            image_path=local.image_path,
            metadata_path=local.metadata_path,
        )
    htr = run_kraken(
        image_path,
        output_dir,
        model_path=kraken_model,
        binary_path=kraken_binary,
        layout=htr_layout,
        threads=htr_threads,
        force=force,
    )
    return OCRResult(
        page_number=page_number,
        engine=htr.engine,
        language=language,
        preset=preset,
        text=htr.text,
        mean_confidence=None,
        text_path=htr.text_path,
        image_path=htr.image_path,
        metadata_path=htr.metadata_path,
    )


def ocr_path(
    path: str | Path,
    cache_root: str | Path,
    *,
    language: str = "rus",
    preset: str = "print",
    pages: str | None = None,
    force: bool = False,
    psm: int | None = None,
    ensemble: bool | None = None,
    kraken_model: str | Path | None = None,
    kraken_binary: str | Path | None = None,
    htr_layout: str = "auto",
    htr_engine: str = "local-trocr",
    local_htr_model: str | Path | None = None,
    local_htr_python: str | Path | None = None,
    htr_threads: int = 4,
    htr_batch_size: int = 1,
    transkribus_model_id: int = 0,
    transkribus_max_wait: int = 900,
) -> list[OCRResult]:
    source = Path(path).resolve()
    extension = source.suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported OCR/index extension: {extension}")
    digest = hash_file(source)
    cache = Path(cache_root) / digest[:2] / digest
    cache.mkdir(parents=True, exist_ok=True)

    if htr_engine not in HTR_ENGINES:
        raise ValueError(
            f"Unknown HTR engine {htr_engine!r}; choose one of {', '.join(HTR_ENGINES)}"
        )

    if extension in TEXT_EXTENSIONS:
        text = source.read_text(encoding="utf-8", errors="replace")
        text_path = cache / "text.txt"
        text_path.write_text(text, encoding="utf-8")
        return [
            OCRResult(
                page_number=0,
                engine="text",
                language=None,
                preset="native",
                text=text,
                mean_confidence=100.0,
                text_path=text_path.resolve(),
                image_path=None,
            )
        ]

    if extension in IMAGE_EXTENSIONS:
        return [
            _run_handwriting_htr(
                source,
                cache / "raster_page_0000",
                page_number=0,
                language=language,
                preset=preset,
                force=force,
                htr_engine=htr_engine,
                kraken_model=kraken_model,
                kraken_binary=kraken_binary,
                htr_layout=htr_layout,
                local_htr_model=local_htr_model,
                local_htr_python=local_htr_python,
                htr_threads=htr_threads,
                htr_batch_size=htr_batch_size,
                transkribus_model_id=transkribus_model_id,
                transkribus_max_wait=transkribus_max_wait,
                psm=psm,
                ensemble=ensemble,
            )
        ]

    digital_text_path = cache / "pdf_native.txt"
    digital_text = _digital_pdf_text(source, digital_text_path, force)
    if len(re.sub(r"\s+", "", digital_text)) >= 80 and pages in {None, "", "all"}:
        return [
            OCRResult(
                page_number=0,
                engine="pdftotext",
                language=None,
                preset="native",
                text=digital_text,
                mean_confidence=100.0,
                text_path=digital_text_path.resolve(),
                image_path=None,
            )
        ]

    total_pages = _pdf_page_count(source)
    selected_pages = parse_pages(pages, total_pages)
    results: list[OCRResult] = []
    for page_number in selected_pages:
        rendered_base = cache / f"render_{page_number:04d}"
        rendered_path = rendered_base.with_suffix(".png")
        if force or not rendered_path.exists():
            command = [
                _require("pdftoppm"),
                "-f",
                str(page_number),
                "-l",
                str(page_number),
                "-r",
                "300",
                "-png",
                "-singlefile",
                str(source),
                str(rendered_base),
            ]
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            if result.returncode != 0:
                raise RuntimeError(
                    f"pdftoppm failed for {source}, page {page_number}: "
                    f"{result.stderr.strip()}"
                )
        results.append(
            _run_handwriting_htr(
                rendered_path,
                cache / f"raster_page_{page_number:04d}",
                page_number=page_number,
                language=language,
                preset=preset,
                force=force,
                htr_engine=htr_engine,
                kraken_model=kraken_model,
                kraken_binary=kraken_binary,
                htr_layout=htr_layout,
                local_htr_model=local_htr_model,
                local_htr_python=local_htr_python,
                htr_threads=htr_threads,
                htr_batch_size=htr_batch_size,
                transkribus_model_id=transkribus_model_id,
                transkribus_max_wait=transkribus_max_wait,
                psm=psm,
                ensemble=ensemble,
            )
        )
    return results
