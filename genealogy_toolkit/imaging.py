from __future__ import annotations

import json
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from .downloader import hash_file

LANCZOS = getattr(Image, "Resampling", Image).LANCZOS
BILINEAR = getattr(Image, "Resampling", Image).BILINEAR


@dataclass
class Region:
    id: str
    x: int
    y: int
    width: int
    height: int
    center_x: int
    center_y: int
    area: int
    label: str | None = None
    order: int | None = None
    confidence: float | None = None


def _open_rgb(path: str | Path) -> Image.Image:
    image = Image.open(path)
    image.load()
    return image.convert("RGB")


def otsu_threshold(gray: Image.Image) -> int:
    values = np.asarray(gray.convert("L"), dtype=np.uint8)
    histogram = np.bincount(values.ravel(), minlength=256).astype(np.float64)
    total = values.size
    sum_total = np.dot(np.arange(256), histogram)
    weight_background = 0.0
    sum_background = 0.0
    best_variance = -1.0
    best_threshold = 127
    for threshold in range(256):
        weight_background += histogram[threshold]
        if weight_background == 0:
            continue
        weight_foreground = total - weight_background
        if weight_foreground == 0:
            break
        sum_background += threshold * histogram[threshold]
        mean_background = sum_background / weight_background
        mean_foreground = (sum_total - sum_background) / weight_foreground
        variance = (
            weight_background
            * weight_foreground
            * (mean_background - mean_foreground) ** 2
        )
        if variance > best_variance:
            best_variance = variance
            best_threshold = threshold
    return best_threshold


def prepare_variants(
    source: str | Path,
    output_dir: str | Path,
    *,
    kind: str = "handwriting",
    crop: tuple[int, int, int, int] | None = None,
    rotate: float = 0.0,
) -> dict[str, Path]:
    source_path = Path(source)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    image = _open_rgb(source_path)
    if crop:
        x, y, width, height = crop
        image = image.crop((x, y, x + width, y + height))
    if rotate:
        image = image.rotate(rotate, expand=True, fillcolor="white")

    base = source_path.stem
    original_path = destination / f"{base}_prepared_original.png"
    image.save(original_path)

    gray = ImageOps.grayscale(image)
    gray = ImageOps.autocontrast(gray, cutoff=1)
    if kind in {"handwriting", "captcha"}:
        gray = ImageEnhance.Contrast(gray).enhance(1.65)
        gray = gray.filter(ImageFilter.MedianFilter(size=3))
        gray = gray.filter(ImageFilter.UnsharpMask(radius=1.4, percent=180, threshold=2))
    else:
        gray = gray.filter(ImageFilter.UnsharpMask(radius=1.0, percent=140, threshold=2))

    if max(gray.size) < 2600:
        factor = 2
        gray = gray.resize(
            (gray.width * factor, gray.height * factor), LANCZOS
        )

    gray_path = destination / f"{base}_gray.png"
    gray.save(gray_path)
    threshold = otsu_threshold(gray)
    binary = gray.point(lambda pixel: 255 if pixel > threshold else 0)
    binary_path = destination / f"{base}_binary.png"
    binary.save(binary_path)
    inverted_path = destination / f"{base}_inverted.png"
    ImageOps.invert(binary).save(inverted_path)
    return {
        "original": original_path.resolve(),
        "gray": gray_path.resolve(),
        "binary": binary_path.resolve(),
        "inverted": inverted_path.resolve(),
    }


def estimate_skew(
    image: Image.Image,
    *,
    max_angle: float = 4.0,
    step: float = 0.5,
    analysis_size: int = 1400,
) -> tuple[float, list[dict[str, float]]]:
    gray = ImageOps.autocontrast(image.convert("L"), cutoff=1)
    if max(gray.size) > analysis_size:
        scale = analysis_size / max(gray.size)
        gray = gray.resize(
            (max(1, round(gray.width * scale)), max(1, round(gray.height * scale))),
            LANCZOS,
        )
    threshold = otsu_threshold(gray)
    scores: list[dict[str, float]] = []
    best_angle = 0.0
    best_score = -1.0
    count = round((max_angle * 2) / step)
    for index in range(count + 1):
        angle = -max_angle + index * step
        rotated = gray.rotate(angle, resample=BILINEAR, expand=False, fillcolor=255)
        mask = np.asarray(rotated, dtype=np.uint8) <= threshold
        projection = mask.sum(axis=1).astype(np.float64)
        ink = float(mask.sum())
        score = (
            float(np.square(np.diff(projection)).sum()) / max(1.0, ink)
            if projection.size > 1
            else 0.0
        )
        scores.append({"angle": round(angle, 3), "score": round(score, 5)})
        if score > best_score:
            best_score = score
            best_angle = angle
    return round(best_angle, 3), scores


def normalize_background(gray: Image.Image, radius: float | None = None) -> Image.Image:
    source = ImageOps.autocontrast(gray.convert("L"), cutoff=0.5)
    blur_radius = radius or max(8.0, min(source.size) / 45.0)
    background = source.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    values = np.asarray(source, dtype=np.float32)
    background_values = np.asarray(background, dtype=np.float32)
    normalized = np.clip((values + 1.0) / (background_values + 1.0) * 242.0, 0, 255)
    return Image.fromarray(normalized.astype(np.uint8), mode="L")


def adaptive_threshold(
    gray: Image.Image,
    *,
    radius: float | None = None,
    offset: float = 11.0,
    median_size: int | None = None,
) -> Image.Image:
    source = gray.convert("L")
    if median_size and median_size >= 3:
        if median_size % 2 == 0:
            raise ValueError("median_size must be an odd integer")
        source = source.filter(ImageFilter.MedianFilter(size=median_size))
    local_radius = radius or max(6.0, min(source.size) / 65.0)
    local_background = source.filter(ImageFilter.GaussianBlur(radius=local_radius))
    values = np.asarray(source, dtype=np.int16)
    background = np.asarray(local_background, dtype=np.int16)
    ink = (values < (background - round(offset))) | (values < 75)
    return Image.fromarray(np.where(ink, 0, 255).astype(np.uint8), mode="L")


def _long_run_mask(mask: np.ndarray, minimum_run: int) -> np.ndarray:
    result = np.zeros(mask.shape, dtype=np.bool_)
    for line_index in range(mask.shape[0]):
        positions = np.flatnonzero(mask[line_index])
        if positions.size == 0:
            continue
        breaks = np.flatnonzero(np.diff(positions) > 1)
        starts = np.r_[0, breaks + 1]
        ends = np.r_[breaks, positions.size - 1]
        for start_index, end_index in zip(starts, ends):
            start = int(positions[start_index])
            end = int(positions[end_index])
            if end - start + 1 >= minimum_run:
                result[line_index, start : end + 1] = True
    return result


def _dilate_mask(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    dilated = mask.copy()
    height, width = mask.shape
    for shift_y in range(-radius, radius + 1):
        for shift_x in range(-radius, radius + 1):
            source_y1 = max(0, -shift_y)
            source_y2 = min(height, height - shift_y)
            source_x1 = max(0, -shift_x)
            source_x2 = min(width, width - shift_x)
            target_y1 = source_y1 + shift_y
            target_y2 = source_y2 + shift_y
            target_x1 = source_x1 + shift_x
            target_x2 = source_x2 + shift_x
            dilated[target_y1:target_y2, target_x1:target_x2] |= mask[
                source_y1:source_y2, source_x1:source_x2
            ]
    return dilated


def detect_table_lines(
    binary: Image.Image,
    *,
    horizontal_ratio: float = 0.18,
    vertical_ratio: float = 0.22,
) -> tuple[np.ndarray, np.ndarray]:
    ink = np.asarray(binary.convert("L"), dtype=np.uint8) < 128
    horizontal = _long_run_mask(
        ink, max(35, round(binary.width * horizontal_ratio))
    )
    vertical = _long_run_mask(
        ink.T, max(35, round(binary.height * vertical_ratio))
    ).T
    return _dilate_mask(horizontal, 1), _dilate_mask(vertical, 1)


def _group_indices(
    active: np.ndarray, *, maximum_gap: int = 0, minimum_size: int = 1
) -> list[tuple[int, int]]:
    positions = np.flatnonzero(active)
    if positions.size == 0:
        return []
    groups: list[tuple[int, int]] = []
    start = previous = int(positions[0])
    for raw_position in positions[1:]:
        position = int(raw_position)
        if position - previous > maximum_gap + 1:
            if previous - start + 1 >= minimum_size:
                groups.append((start, previous + 1))
            start = position
        previous = position
    if previous - start + 1 >= minimum_size:
        groups.append((start, previous + 1))
    return groups


def _line_positions(mask: np.ndarray, axis: int, threshold: int) -> list[int]:
    counts = mask.sum(axis=axis)
    groups = _group_indices(counts >= threshold, maximum_gap=2)
    return [round((start + end - 1) / 2) for start, end in groups]


def detect_text_bands(
    binary: Image.Image,
    *,
    ignored_mask: np.ndarray | None = None,
) -> list[tuple[int, int, int, int]]:
    ink = np.asarray(binary.convert("L"), dtype=np.uint8) < 128
    if ignored_mask is not None:
        ink = ink & ~ignored_mask
    row_counts = ink.sum(axis=1)
    baseline = float(np.percentile(row_counts, 35))
    high = float(np.percentile(row_counts, 90))
    dynamic_threshold = baseline + (high - baseline) * 0.45
    active = row_counts >= max(5, round(binary.width * 0.002), dynamic_threshold)
    bands = _group_indices(active, maximum_gap=5, minimum_size=5)
    result: list[tuple[int, int, int, int]] = []
    for start, end in bands:
        y1 = max(0, start - 5)
        y2 = min(binary.height, end + 5)
        columns = np.flatnonzero(ink[y1:y2].sum(axis=0) > 0)
        if columns.size == 0:
            continue
        x1 = max(0, int(columns[0]) - 8)
        x2 = min(binary.width, int(columns[-1]) + 9)
        if x2 - x1 >= 15 and y2 - y1 >= 8:
            result.append((x1, y1, x2 - x1, y2 - y1))
    return result


def prepare_document_packet(
    source: str | Path,
    output_dir: str | Path,
    *,
    preset: str = "handwriting",
    deskew: bool = True,
    detect_tables: bool = True,
) -> dict[str, Any]:
    source_path = Path(source).resolve()
    destination = Path(output_dir).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    original = _open_rgb(source_path)

    scale = 1.0
    if original.height < 900 and max(original.size) < 7000:
        scale = min(2.0, 900 / max(1, original.height), 7000 / max(original.size))
    if scale > 1.05:
        original = original.resize(
            (round(original.width * scale), round(original.height * scale)), LANCZOS
        )

    angle = 0.0
    angle_scores: list[dict[str, float]] = []
    if deskew:
        angle, angle_scores = estimate_skew(original)
        if abs(angle) >= 0.25:
            original = original.rotate(
                angle, resample=BILINEAR, expand=True, fillcolor="white"
            )

    deskewed_path = destination / "deskewed.png"
    original.save(deskewed_path)
    gray = ImageOps.grayscale(original)
    normalized = normalize_background(gray)
    normalized_path = destination / "background_normalized.png"
    normalized.save(normalized_path)
    if preset == "table":
        threshold_offset, median_size = 32.0, 5
    elif preset == "handwriting":
        threshold_offset, median_size = 18.0, 3
    else:
        threshold_offset, median_size = 22.0, 3
    adaptive = adaptive_threshold(
        normalized,
        offset=threshold_offset,
        median_size=median_size,
    )
    adaptive_path = destination / "adaptive_binary.png"
    adaptive.save(adaptive_path)

    horizontal = np.zeros((adaptive.height, adaptive.width), dtype=np.bool_)
    vertical = np.zeros_like(horizontal)
    if detect_tables:
        horizontal, vertical = detect_table_lines(adaptive)
    line_mask = horizontal | vertical
    adaptive_values = np.asarray(adaptive, dtype=np.uint8).copy()
    adaptive_values[line_mask] = 255
    table_clean = Image.fromarray(adaptive_values, mode="L")
    table_clean_path = destination / "table_lines_removed.png"
    table_clean.save(table_clean_path)

    normalized_values = np.asarray(normalized, dtype=np.uint8).copy()
    normalized_values[line_mask] = 255
    normalized_clean = Image.fromarray(normalized_values, mode="L")
    normalized_clean_path = destination / "normalized_lines_removed.png"
    normalized_clean.save(normalized_clean_path)

    row_boxes = detect_text_bands(adaptive, ignored_mask=line_mask)
    row_dir = destination / "rows"
    row_dir.mkdir(exist_ok=True)
    rows: list[dict[str, Any]] = []
    for index, (x, y, width, height) in enumerate(row_boxes, start=1):
        crop_path = row_dir / f"row_{index:03d}.png"
        normalized_clean.crop((x, y, x + width, y + height)).save(crop_path)
        rows.append(
            {
                "id": f"row-{index:03d}",
                "x": x,
                "y": y,
                "width": width,
                "height": height,
                "path": str(crop_path),
            }
        )

    horizontal_positions = _line_positions(
        horizontal, axis=1, threshold=max(10, round(adaptive.width * 0.08))
    )
    vertical_positions = _line_positions(
        vertical, axis=0, threshold=max(10, round(adaptive.height * 0.08))
    )
    cells: list[dict[str, int | str]] = []
    if len(horizontal_positions) >= 2 and len(vertical_positions) >= 2:
        for row_index, (y1, y2) in enumerate(
            zip(horizontal_positions, horizontal_positions[1:]), start=1
        ):
            for column_index, (x1, x2) in enumerate(
                zip(vertical_positions, vertical_positions[1:]), start=1
            ):
                if x2 - x1 < 12 or y2 - y1 < 8:
                    continue
                cells.append(
                    {
                        "id": f"cell-{row_index:03d}-{column_index:03d}",
                        "x": x1 + 2,
                        "y": y1 + 2,
                        "width": max(1, x2 - x1 - 4),
                        "height": max(1, y2 - y1 - 4),
                    }
                )
                if len(cells) >= 500:
                    break
            if len(cells) >= 500:
                break

    manifest = {
        "version": 1,
        "source_path": str(source_path),
        "source_sha256": hash_file(source_path),
        "preset": preset,
        "scale": round(scale, 4),
        "deskew_angle": angle,
        "deskew_scores": angle_scores,
        "width": original.width,
        "height": original.height,
        "variants": {
            "deskewed": str(deskewed_path),
            "normalized": str(normalized_path),
            "adaptive": str(adaptive_path),
            "table_clean": str(table_clean_path),
            "normalized_clean": str(normalized_clean_path),
        },
        "table": {
            "horizontal_lines": horizontal_positions,
            "vertical_lines": vertical_positions,
            "cells": cells,
        },
        "rows": rows,
    }
    manifest_path = destination / "document_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def _component_boxes(mask: np.ndarray, min_area: int) -> list[tuple[int, int, int, int, int]]:
    height, width = mask.shape
    visited = np.zeros(mask.shape, dtype=np.bool_)
    boxes: list[tuple[int, int, int, int, int]] = []
    for y, x in np.argwhere(mask):
        if visited[y, x]:
            continue
        queue: deque[tuple[int, int]] = deque([(int(y), int(x))])
        visited[y, x] = True
        min_x = max_x = int(x)
        min_y = max_y = int(y)
        area = 0
        while queue:
            current_y, current_x = queue.popleft()
            area += 1
            min_x = min(min_x, current_x)
            max_x = max(max_x, current_x)
            min_y = min(min_y, current_y)
            max_y = max(max_y, current_y)
            for next_y in range(max(0, current_y - 1), min(height, current_y + 2)):
                for next_x in range(max(0, current_x - 1), min(width, current_x + 2)):
                    if (
                        not visited[next_y, next_x]
                        and bool(mask[next_y, next_x])
                    ):
                        visited[next_y, next_x] = True
                        queue.append((next_y, next_x))
        if area >= min_area:
            boxes.append((min_x, min_y, max_x + 1, max_y + 1, area))
    return boxes


def _near_or_overlapping(
    left: tuple[int, int, int, int, int],
    right: tuple[int, int, int, int, int],
    margin: int,
) -> bool:
    return not (
        left[2] + margin < right[0]
        or right[2] + margin < left[0]
        or left[3] + margin < right[1]
        or right[3] + margin < left[1]
    )


def _merge_boxes(
    boxes: list[tuple[int, int, int, int, int]], margin: int
) -> list[tuple[int, int, int, int, int]]:
    pending = boxes[:]
    merged: list[tuple[int, int, int, int, int]] = []
    while pending:
        current = pending.pop(0)
        changed = True
        while changed:
            changed = False
            remaining = []
            for candidate in pending:
                if _near_or_overlapping(current, candidate, margin):
                    current = (
                        min(current[0], candidate[0]),
                        min(current[1], candidate[1]),
                        max(current[2], candidate[2]),
                        max(current[3], candidate[3]),
                        current[4] + candidate[4],
                    )
                    changed = True
                else:
                    remaining.append(candidate)
            pending = remaining
        merged.append(current)
    return merged


def segment_regions(
    source: str | Path,
    *,
    min_area: int = 35,
    max_area_ratio: float = 0.30,
    merge_margin: int = 4,
    max_dimension: int = 1800,
) -> tuple[Image.Image, list[Region]]:
    original = _open_rgb(source)
    scale = 1.0
    working = original
    if max(original.size) > max_dimension:
        scale = max_dimension / max(original.size)
        working = original.resize(
            (round(original.width * scale), round(original.height * scale)),
            LANCZOS,
        )
    gray = ImageOps.autocontrast(ImageOps.grayscale(working), cutoff=1)
    threshold = otsu_threshold(gray)
    array = np.asarray(gray)
    dark_mask = array <= threshold
    light_mask = array > threshold
    mask = dark_mask if dark_mask.mean() < light_mask.mean() else light_mask
    boxes = _component_boxes(mask, max(1, round(min_area * scale * scale)))
    boxes = _merge_boxes(boxes, max(1, round(merge_margin * scale)))

    maximum_area = working.width * working.height * max_area_ratio
    filtered = [
        box
        for box in boxes
        if box[4] <= maximum_area
        and (box[2] - box[0]) >= 3
        and (box[3] - box[1]) >= 3
    ]
    filtered.sort(key=lambda box: (box[1], box[0]))
    regions: list[Region] = []
    for index, (x1, y1, x2, y2, area) in enumerate(filtered, start=1):
        x1 = round(x1 / scale)
        y1 = round(y1 / scale)
        x2 = round(x2 / scale)
        y2 = round(y2 / scale)
        width = x2 - x1
        height = y2 - y1
        regions.append(
            Region(
                id=f"r{index:03d}",
                x=x1,
                y=y1,
                width=width,
                height=height,
                center_x=x1 + width // 2,
                center_y=y1 + height // 2,
                area=round(area / (scale * scale)),
            )
        )
    return original, regions


def render_regions(
    image: Image.Image,
    regions: list[Region],
    output: str | Path,
) -> Path:
    rendered = image.copy()
    draw = ImageDraw.Draw(rendered)
    try:
        font = ImageFont.truetype(
            "DejaVuSans.ttf", max(12, round(max(image.size) / 90))
        )
    except OSError:
        font = ImageFont.load_default()
    line_width = max(2, round(max(image.size) / 700))
    for region in regions:
        x2 = region.x + region.width
        y2 = region.y + region.height
        color = "#e53935" if region.order is None else "#1565c0"
        draw.rectangle((region.x, region.y, x2, y2), outline=color, width=line_width)
        label = region.id
        if region.label:
            label += f":{region.label}"
        if region.order is not None:
            label = f"{region.order}. {label}"
        try:
            text_box = draw.textbbox((region.x, region.y), label, font=font)
        except (AttributeError, ValueError):
            text_width, text_height = draw.textsize(label, font=font)
            text_box = (
                region.x,
                region.y,
                region.x + text_width,
                region.y + text_height,
            )
        draw.rectangle(text_box, fill="white")
        draw.text((region.x, region.y), label, fill=color, font=font)
    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    rendered.save(output_path)
    return output_path.resolve()


def create_vision_packet(
    source: str | Path,
    output_dir: str | Path,
    *,
    kind: str,
    crop: tuple[int, int, int, int] | None = None,
    rotate: float = 0.0,
    segment: bool | None = None,
) -> Path:
    source_path = Path(source).resolve()
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    variants = prepare_variants(
        source_path, destination, kind=kind, crop=crop, rotate=rotate
    )
    regions: list[Region] = []
    annotated_path = None
    should_segment = kind == "captcha" if segment is None else segment
    if should_segment:
        image, regions = segment_regions(variants["original"])
        annotated_path = render_regions(
            image, regions, destination / f"{source_path.stem}_regions.png"
        )
    prompt = (
        "Transcribe literally. Preserve line order. Put uncertain characters in "
        "[square brackets] and do not silently normalize names."
        if kind == "handwriting"
        else "Identify the displayed symbols and map each required symbol to a "
        "region id. Do not infer missing symbols."
    )
    with Image.open(variants["original"]) as prepared_image:
        prepared_width, prepared_height = prepared_image.size
    manifest = {
        "version": 1,
        "kind": kind,
        "source_path": str(source_path),
        "source_sha256": hash_file(source_path),
        "width": prepared_width,
        "height": prepared_height,
        "crop": list(crop) if crop else None,
        "rotate": rotate,
        "variants": {key: str(value) for key, value in variants.items()},
        "annotated_path": str(annotated_path) if annotated_path else None,
        "prompt": prompt,
        "regions": [asdict(region) for region in regions],
    }
    manifest_path = destination / "vision_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (destination / "vision_prompt.txt").write_text(prompt + "\n", encoding="utf-8")
    return manifest_path.resolve()


def label_region(
    manifest_path: str | Path,
    region_id: str,
    *,
    label: str | None = None,
    order: int | None = None,
    confidence: float | None = None,
) -> dict[str, Any]:
    path = Path(manifest_path)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    for region in manifest.get("regions", []):
        if region["id"] != region_id:
            continue
        if label is not None:
            region["label"] = label
        if order is not None:
            region["order"] = order
        if confidence is not None:
            region["confidence"] = confidence
        path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        regions = [Region(**item) for item in manifest["regions"]]
        annotated = Path(manifest_path).with_name("vision_regions_labeled.png")
        render_regions(_open_rgb(manifest["variants"]["original"]), regions, annotated)
        manifest["annotated_labeled_path"] = str(annotated.resolve())
        path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return region
    raise ValueError(f"Unknown region id: {region_id}")


def ordered_clicks(manifest_path: str | Path) -> list[dict[str, Any]]:
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    labelled = [
        region for region in manifest.get("regions", []) if region.get("order") is not None
    ]
    labelled.sort(key=lambda region: int(region["order"]))
    return [
        {
            "order": region["order"],
            "label": region.get("label"),
            "x": region["center_x"],
            "y": region["center_y"],
            "region_id": region["id"],
            "confidence": region.get("confidence"),
        }
        for region in labelled
    ]
