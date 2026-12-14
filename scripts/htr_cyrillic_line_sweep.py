#!/usr/bin/env python3
"""Run a reproducible sliding-line HTR sweep over selected metric-book pages.

This is a navigation aid only. Every candidate must be checked against the
full primary image; model output is never promoted to a genealogical fact.
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import torch
from PIL import Image, ImageEnhance, ImageOps
from transformers import TrOCRProcessor, VisionEncoderDecoderModel


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--pages", nargs="+", required=True)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--top-ratio", type=float, default=0.13)
    parser.add_argument("--bottom-ratio", type=float, default=0.96)
    parser.add_argument("--left-ratio", type=float, default=0.55)
    parser.add_argument("--right-ratio", type=float, default=0.96)
    parser.add_argument("--window-height", type=int, default=150)
    parser.add_argument("--stride", type=int, default=55)
    parser.add_argument("--max-new-tokens", type=int, default=48)
    parser.add_argument(
        "--batch-across-pages",
        action="store_true",
        help=(
            "Keep a partial batch between pages instead of flushing at each page. "
            "This improves GPU utilization for narrow sweeps."
        ),
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    dtype = torch.float16 if device == "cuda" else torch.float32

    processor = TrOCRProcessor.from_pretrained(
        args.model / "processor", local_files_only=True
    )
    model = VisionEncoderDecoderModel.from_pretrained(
        args.model, local_files_only=True, dtype=dtype
    ).to(device)
    model.eval()

    items: list[dict[str, object]] = []
    crops: list[Image.Image] = []
    metas: list[dict[str, object]] = []

    completed_batches = 0

    def save_payload() -> None:
        payload = {
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "model": "Kansallisarkisto/cyrillic-htr-model",
            "modelPath": str(args.model),
            "device": device,
            "parameters": {
                "pages": args.pages,
                "topRatio": args.top_ratio,
                "bottomRatio": args.bottom_ratio,
                "leftRatio": args.left_ratio,
                "rightRatio": args.right_ratio,
                "windowHeight": args.window_height,
                "stride": args.stride,
                "batchSize": args.batch_size,
                "maxNewTokens": args.max_new_tokens,
            },
            "warning": (
                "Navigation-only HTR. Sliding windows overlap and may cut or join "
                "lines; every name requires visual confirmation in the source image."
            ),
            "count": len(items),
            "items": items,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.output.with_suffix(args.output.suffix + ".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, args.output)

    def flush() -> None:
        nonlocal completed_batches
        if not crops:
            return
        pixels = processor(images=crops, return_tensors="pt").pixel_values
        pixels = pixels.to(device=device, dtype=dtype)
        with torch.inference_mode():
            generated = model.generate(
                pixels, max_new_tokens=args.max_new_tokens, num_beams=1
            )
        texts = processor.batch_decode(generated, skip_special_tokens=True)
        for meta, text in zip(metas, texts):
            items.append({**meta, "text": text.strip()})
        crops.clear()
        metas.clear()
        completed_batches += 1
        print(
            f"batch={completed_batches} items={len(items)} "
            f"last_page={items[-1]['page']}",
            flush=True,
        )

    for page in args.pages:
        path = args.input_dir / f"NIAB_LA_2301_12_144_{page}.jpg"
        if not path.is_file():
            print(f"missing_page={page} path={path}", flush=True)
            continue
        image = Image.open(path).convert("L")
        width, height = image.size
        x0 = round(width * args.left_ratio)
        x1 = round(width * args.right_ratio)
        y0 = round(height * args.top_ratio)
        y1 = round(height * args.bottom_ratio)

        for top in range(y0, max(y0 + 1, y1 - args.window_height + 1), args.stride):
            bottom = min(top + args.window_height, y1)
            crop = image.crop((x0, top, x1, bottom))
            crop = ImageOps.autocontrast(crop, cutoff=1)
            crop = ImageEnhance.Contrast(crop).enhance(1.15).convert("RGB")
            crops.append(crop)
            metas.append(
                {
                    "page": page,
                    "source": path.name,
                    "crop": [x0, top, x1, bottom],
                }
            )
            if len(crops) >= args.batch_size:
                flush()
        if not args.batch_across_pages:
            flush()
        save_payload()

    flush()
    save_payload()


if __name__ == "__main__":
    main()
