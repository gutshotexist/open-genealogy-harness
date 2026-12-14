#!/usr/bin/env python3
"""Map RSL identifiers in Internet Archive multi-file items to record titles."""

from __future__ import annotations

import argparse
import concurrent.futures
import html
import json
import re
import time
import urllib.request
from pathlib import Path

TITLE_RE = re.compile(r"<title>(.*?)</title>", re.I | re.S)
ID_RE = re.compile(r"(?:rsl)?(\d{11})(?:_djvu\.txt)$")


def fetch_title(identifier: str, attempts: int = 3) -> tuple[str, str, str]:
    url = f"https://search.rsl.ru/ru/record/{identifier}"
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(request, timeout=45) as response:
                page = response.read().decode("utf-8", "replace")
            match = TITLE_RE.search(page)
            if not match:
                raise RuntimeError("HTML title not found")
            title = html.unescape(re.sub(r"\s+", " ", match.group(1))).strip()
            title = re.sub(r"\s+- Search RSL$", "", title)
            return identifier, title, "ok"
        except Exception as exc:
            if attempt + 1 == attempts:
                return identifier, "", f"{type(exc).__name__}: {exc}"
            time.sleep(1 + attempt)
    raise AssertionError("unreachable")


def identifiers(paths: list[Path]) -> list[str]:
    result = set()
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        for record in data.get("files", []):
            match = ID_RE.search(record.get("name", ""))
            if match:
                result.add(match.group(1))
    return sorted(result)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("metadata", nargs="+", type=Path)
    parser.add_argument("--workers", type=int, default=16)
    args = parser.parse_args()

    existing: dict[str, tuple[str, str]] = {}
    if args.output.exists():
        for line in args.output.read_text(encoding="utf-8").splitlines()[1:]:
            ident, title, status = line.split("\t", 2)
            existing[ident] = (title, status)

    ids = identifiers(args.metadata)
    pending = [ident for ident in ids if existing.get(ident, ("", ""))[1] != "ok"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(fetch_title, ident): ident for ident in pending}
        for future in concurrent.futures.as_completed(futures):
            ident, title, status = future.result()
            existing[ident] = (title, status)
            print(f"{ident}\t{status}", flush=True)

    lines = ["rsl_id\ttitle\tstatus"]
    lines.extend(
        f"{ident}\t{existing.get(ident, ('', 'missing'))[0]}\t"
        f"{existing.get(ident, ('', 'missing'))[1]}"
        for ident in ids
    )
    args.output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    errors = [ident for ident in ids if existing.get(ident, ("", "missing"))[1] != "ok"]
    print(f"records={len(ids)} errors={len(errors)}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
