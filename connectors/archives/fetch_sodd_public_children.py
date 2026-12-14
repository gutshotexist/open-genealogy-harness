#!/usr/bin/env python3
"""Capture every public child record of a SODD catalogue record.

The script uses only the anonymous pagination endpoints called by SODD's
public catalogue pages.  It does not authenticate, order copies, or attempt
to bypass access controls around archival images.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

ENDPOINTS = {
    "fund": "inventories",
    "inventory": "archive_files",
    "file": "documents",
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def clean_tsv(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value).replace("\t", " ").replace("\r", " ").replace("\n", " ")


def fetch_page(
    endpoint: str,
    parent_uuid: str,
    query: str,
    page: int,
    page_size: int,
) -> tuple[str, bytes]:
    params = urllib.parse.urlencode(
        {"q": query, "page": page, "size": page_size},
    )
    url = (
        f"https://sodd.by/api/v1/search/{endpoint}/parent/"
        f"{parent_uuid}/page?{params}"
    )
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "genealogy-evidence-research/1.0",
        },
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return url, response.read()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("parent_level", choices=ENDPOINTS)
    parser.add_argument("parent_uuid")
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--query", default="")
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--delay", type=float, default=1.0)
    args = parser.parse_args()

    if args.page_size < 1:
        parser.error("--page-size must be positive")

    endpoint = ENDPOINTS[args.parent_level]
    args.output_dir.mkdir(parents=True, exist_ok=True)

    pages: list[dict[str, object]] = []
    records: list[dict[str, object]] = []
    total_pages = 1
    reported_total: int | None = None
    page = 0

    while page < total_pages:
        url, raw = fetch_page(
            endpoint,
            args.parent_uuid,
            args.query,
            page,
            args.page_size,
        )
        parsed = json.loads(raw)
        current_total = int(parsed["total_elements"])
        current_pages = int(parsed["total_pages"])
        if reported_total is None:
            reported_total = current_total
            total_pages = current_pages
        elif current_total != reported_total or current_pages != total_pages:
            raise RuntimeError("SODD child count changed during capture")

        content = parsed.get("content") or []
        filename = f"page-{page + 1:03d}.json"
        (args.output_dir / filename).write_bytes(raw)
        pages.append(
            {
                "page_zero_based": page,
                "url": url,
                "filename": filename,
                "sha256": sha256(raw),
                "record_count": len(content),
            }
        )
        records.extend(content)
        page += 1
        if page < total_pages:
            time.sleep(args.delay)

    manifest = {
        "access_date": datetime.date.today().isoformat(),
        "endpoint_kind": endpoint,
        "parent_level": args.parent_level,
        "parent_uuid": args.parent_uuid,
        "query": args.query,
        "anonymous": True,
        "page_size": args.page_size,
        "reported_total": reported_total,
        "captured_records": len(records),
        "pages": pages,
        "boundary": (
            "Public catalogue metadata only. A child record is an archival "
            "locator, not a reading of the underlying file or proof of identity."
        ),
    }
    manifest_raw = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
    (args.output_dir / "manifest.json").write_bytes(manifest_raw)

    with (args.output_dir / "records.jsonl").open("w", encoding="utf-8") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
            stream.write("\n")

    columns = [
        "uuid",
        "level",
        "cipher",
        "number",
        "name",
        "summary",
        "dates",
        "quantity",
        "has_children",
        "digital_object_count",
        "archive_code",
        "fund_code",
        "pstate",
    ]
    with (args.output_dir / "records.tsv").open("w", encoding="utf-8") as stream:
        stream.write("\t".join(columns) + "\n")
        for record in records:
            row = dict(record)
            row["digital_object_count"] = len(record.get("digital_objects") or [])
            stream.write("\t".join(clean_tsv(row.get(column)) for column in columns))
            stream.write("\n")

    print(
        f"parent={args.parent_uuid} level={args.parent_level} "
        f"total={reported_total} pages={len(pages)} records={len(records)}"
    )


if __name__ == "__main__":
    main()
