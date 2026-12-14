#!/usr/bin/env python3
"""Render and OCR a bounded range of pages from a public DjVu volume."""

from __future__ import annotations

import argparse
import concurrent.futures
import os
import subprocess
import tempfile
from pathlib import Path


def process_page(
    page: int, source: Path, output: Path, ddjvu: Path, scale: int
) -> tuple[int, str]:
    target = output / f"page-{page:04d}.txt"
    if target.exists():
        return page, "cached"
    env = os.environ.copy()
    env["OMP_THREAD_LIMIT"] = "1"
    try:
        with tempfile.TemporaryDirectory(prefix=f"djvu-{page:04d}-", dir=output) as tmp:
            image = Path(tmp) / "page.tif"
            subprocess.run(
                [
                    str(ddjvu),
                    f"-page={page}",
                    "-format=tiff",
                    f"-scale={scale}",
                    str(source),
                    str(image),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                env=env,
            )
            result = subprocess.run(
                [
                    "tesseract",
                    str(image),
                    "stdout",
                    "-l",
                    "rus+eng",
                    "--psm",
                    "3",
                ],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=env,
            )
            target.write_bytes(result.stdout)
        return page, "ok"
    except Exception as exc:
        (output / f"page-{page:04d}.error").write_text(
            f"{type(exc).__name__}: {exc}\n", encoding="utf-8"
        )
        return page, f"error:{type(exc).__name__}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("first", type=int)
    parser.add_argument("last", type=int)
    parser.add_argument("--ddjvu", type=Path, default=Path("ddjvu"))
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--scale", type=int, default=200)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    pages = range(args.first, args.last + 1)
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(
                process_page,
                page,
                args.source,
                args.output,
                args.ddjvu,
                args.scale,
            ): page
            for page in pages
        }
        for future in concurrent.futures.as_completed(futures):
            result = future.result()
            results.append(result)
            print(f"{result[0]}\t{result[1]}", flush=True)
    errors = [result for result in results if result[1].startswith("error:")]
    print(f"pages={len(results)} errors={len(errors)}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
