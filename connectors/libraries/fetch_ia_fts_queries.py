#!/usr/bin/env python3
"""Save reproducible Internet Archive full-text search query results."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ENDPOINT = "https://archive.org/services/search/beta/page_production/"


def slugify(value: str) -> str:
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:10]
    words = re.sub(r"[^0-9A-Za-zЀ-ӿ]+", "-", value).strip("-").lower()
    return f"{words[:80]}-{digest}"


def fetch(query: str, page: int, hits_per_page: int) -> tuple[dict, str]:
    params = urllib.parse.urlencode(
        {
            "service_backend": "fts",
            "user_query": query,
            "page": page,
            "hits_per_page": hits_per_page,
        }
    )
    url = f"{ENDPOINT}?{params}"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "genealogy-evidence-research/1.0"},
    )
    for attempt in range(1, 4):
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                return json.load(response), url
        except (TimeoutError, urllib.error.URLError) as error:
            if attempt == 3:
                raise
            print(f"retry {attempt}/3 after {error}", flush=True)
            time.sleep(3 * attempt)
    raise RuntimeError("unreachable")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--query", action="append", required=True)
    parser.add_argument("--hits-per-page", type=int, default=100)
    parser.add_argument("--max-pages", type=int, default=2)
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    manifest: list[dict] = []
    for query_number, query in enumerate(args.query, 1):
        query_dir = args.output_dir / slugify(query)
        query_dir.mkdir(exist_ok=True)
        print(f"[{query_number}/{len(args.query)}] {query}", flush=True)
        total = 0
        returned = 0
        pages_saved = 0
        source_urls: list[str] = []
        for page in range(1, args.max_pages + 1):
            payload, source_url = fetch(query, page, args.hits_per_page)
            hits = payload.get("response", {}).get("body", {}).get("hits", {})
            total = int(hits.get("total", 0) or 0)
            batch = hits.get("hits", []) or []
            returned += len(batch)
            pages_saved += 1
            source_urls.append(source_url)
            output_path = query_dir / f"page-{page}.json"
            output_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(f"  page {page}: {len(batch)} of {total}", flush=True)
            if returned >= total or not batch:
                break
        record = {
            "query": query,
            "total": total,
            "returned": returned,
            "pages_saved": pages_saved,
            "directory": query_dir.name,
            "source_urls": source_urls,
        }
        (query_dir / "summary.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        manifest.append(record)

    (args.output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
