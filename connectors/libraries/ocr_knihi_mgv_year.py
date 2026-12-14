#!/usr/bin/env python3
"""Download and OCR one public year of Mogilevskie gubernskie vedomosti.

The Knihi corpus stores every issue as a separate image-only PDF.  This
utility keeps only the derived OCR and a manifest; PDFs and rendered pages
are temporary.  Existing ``.done`` markers make interrupted runs resumable.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import os
import re
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

INDEX_URL = "https://knihi.com/none/Mohilovskije_hubiernskije_viedomosti_zip.html"
URL_RE = re.compile(
    r'href="(https://files\.knihi\.com/Knihi/archivy/'
    r'Mohilovskije_hubiernskije_viedomosti\.zip/(?P<year>\d{4})/'
    r'(?P<name>[^"/]+\.pdf))"'
)
ISSUE_RE = re.compile(
    r'href="(?P<url>https://files\.knihi\.com/Knihi/archivy/'
    r'Mohilovskije_hubiernskije_viedomosti\.zip/(?P<year>\d{4})/'
    r'(?P<name>[^"/]+\.pdf))".*?showPagesFile\('
    r"'[^']+', '[^']+', (?P<pages>\d+),",
    re.DOTALL,
)
PREVIEW_ROOT = "https://files.knihi.com/.preview/"


def fetch_bytes(url: str, timeout: int = 120) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def issue_urls(year: int) -> list[str]:
    html = fetch_bytes(INDEX_URL).decode("utf-8", "replace")
    found = {
        match.group(1)
        for match in URL_RE.finditer(html)
        if int(match.group("year")) == year
    }
    return sorted(found)


def issue_records(year: int) -> list[tuple[str, int]]:
    html = fetch_bytes(INDEX_URL).decode("utf-8", "replace")
    found = {
        match.group("url"): int(match.group("pages"))
        for match in ISSUE_RE.finditer(html)
        if int(match.group("year")) == year
    }
    return sorted(found.items())


def page_number(path: Path) -> int:
    match = re.search(r"-(\d+)\.jpg$", path.name)
    if not match:
        raise ValueError(f"Cannot parse page number from {path}")
    return int(match.group(1))


def run_issue(
    url: str,
    expected_pages: int,
    output: Path,
    scale: int,
    lang: str,
    previews: bool,
) -> tuple[str, int, str]:
    stem = Path(urllib.parse.urlparse(url).path).stem
    done_path = output / f"{stem}.done"
    error_path = output / f"{stem}.error"
    if done_path.exists():
        pages = len(list(output.glob(f"{stem}_p*.txt")))
        return stem, pages, "cached"

    try:
        with tempfile.TemporaryDirectory(prefix=f"mgv-{stem}-", dir=output / ".work") as tmp:
            tmpdir = Path(tmp)
            if previews:
                source_path = urllib.parse.urlparse(url).path.lstrip("/")
                images = []
                for page in range(1, expected_pages + 1):
                    image = tmpdir / f"page-{page}.jpg"
                    preview_url = (
                        f"{PREVIEW_ROOT}{source_path}/{page}_{scale}x{scale}.jpeg"
                    )
                    image.write_bytes(fetch_bytes(preview_url))
                    images.append(image)
            else:
                pdf_path = tmpdir / f"{stem}.pdf"
                pdf_path.write_bytes(fetch_bytes(url))
                render_base = tmpdir / "page"
                subprocess.run(
                    [
                        "pdftoppm",
                        "-jpeg",
                        "-scale-to",
                        str(scale),
                        "-jpegopt",
                        "quality=90",
                        str(pdf_path),
                        str(render_base),
                    ],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                )
                images = sorted(tmpdir.glob("page-*.jpg"), key=page_number)
            if not images:
                raise RuntimeError("pdftoppm produced no pages")
            for image in images:
                page = page_number(image)
                target = output / f"{stem}_p{page}.txt"
                ocr_env = os.environ.copy()
                # One Tesseract process otherwise starts several OpenMP threads.
                # The year-level runner already parallelizes independent issues.
                ocr_env["OMP_THREAD_LIMIT"] = "1"
                result = subprocess.run(
                    [
                        "tesseract",
                        str(image),
                        "stdout",
                        "-l",
                        lang,
                        "--psm",
                        "3",
                    ],
                    check=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    env=ocr_env,
                )
                target.write_bytes(result.stdout)
            done_path.write_text(f"{len(images)}\n", encoding="utf-8")
            error_path.unlink(missing_ok=True)
            return stem, len(images), "ok"
    except Exception as exc:  # retain a resumable per-issue failure ledger
        error_path.write_text(f"{type(exc).__name__}: {exc}\n", encoding="utf-8")
        return stem, 0, f"error:{type(exc).__name__}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("year", type=int)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--scale", type=int, default=2600)
    parser.add_argument("--lang", default="rus+eng")
    parser.add_argument("--previews", action="store_true")
    args = parser.parse_args()

    args.output.mkdir(parents=True, exist_ok=True)
    work = args.output / ".work"
    work.mkdir(exist_ok=True)
    records = issue_records(args.year)
    if not records:
        raise SystemExit(f"No issue URLs found for {args.year}")

    results: list[tuple[str, str, int, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
        future_urls = {
            executor.submit(
                run_issue,
                url,
                pages,
                args.output,
                args.scale,
                args.lang,
                args.previews,
            ): url
            for url, pages in records
        }
        for future in concurrent.futures.as_completed(future_urls):
            url = future_urls[future]
            stem, pages, status = future.result()
            results.append((stem, url, pages, status))
            print(f"{stem}\t{pages}\t{status}", flush=True)

    manifest = args.output / f"mgv-{args.year}-issues.tsv"
    lines = ["issue\turl\tpages\tstatus"]
    lines.extend("\t".join(map(str, row)) for row in sorted(results))
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    shutil.rmtree(work, ignore_errors=True)
    errors = [row for row in results if row[3].startswith("error:")]
    print(f"issues={len(results)} pages={sum(row[2] for row in results)} errors={len(errors)}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
