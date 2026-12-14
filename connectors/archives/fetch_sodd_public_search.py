#!/usr/bin/env python3
"""Capture the public SODD NAF advanced-search results reproducibly.

The script calls only the anonymous endpoint used by the site's public
advanced-search form.  It does not authenticate, order files, or access
non-public digital objects.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import time
import urllib.request
from pathlib import Path

API_URL = "https://sodd.by/api/v1/search"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch_page(
    query: str,
    page: int,
    page_size: int,
    digital_only: bool,
    year_from: int | None,
    year_to: int | None,
    archive_codes: list[str],
    fund_code: str,
    inventory_code: str,
) -> bytes:
    payload = {
        "sentence_search": query,
        "ekdi_list": [],
        "year_from": year_from,
        "year_to": year_to,
        "page_size": page_size,
        "page": page,
        "archive_codes": archive_codes,
        "flag_files": digital_only,
        "fund_code": fund_code,
        "inventory_code": inventory_code,
        "file_code": "",
        "flag_search_request": page == 0,
    }
    raw_payload = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        API_URL,
        data=raw_payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "genealogy-evidence-research/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def clean_tsv(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        value = ",".join(str(item) for item in value)
    return str(value).replace("\t", " ").replace("\r", " ").replace("\n", " ")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("query")
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--year-from", type=int)
    parser.add_argument("--year-to", type=int)
    parser.add_argument("--archive-code", action="append", default=[])
    parser.add_argument("--fund-code", default="")
    parser.add_argument("--inventory-code", default="")
    parser.add_argument(
        "--digital-only",
        action="store_true",
        help="Use the public form's 'Digital objects' filter.",
    )
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    pages: list[dict[str, object]] = []
    records: list[dict[str, object]] = []

    page = 0
    total_pages = 1
    reported_total: int | None = None
    while page < total_pages:
        raw = fetch_page(
            args.query,
            page,
            args.page_size,
            args.digital_only,
            args.year_from,
            args.year_to,
            args.archive_code,
            args.fund_code,
            args.inventory_code,
        )
        parsed = json.loads(raw)
        if reported_total is None:
            reported_total = int(parsed["total_elements"])
            total_pages = int(parsed["total_pages"])
        elif int(parsed["total_elements"]) != reported_total:
            raise RuntimeError("SODD total changed during capture")

        filename = f"page-{page + 1:03d}.json"
        (args.output_dir / filename).write_bytes(raw)
        content = parsed.get("content") or []
        records.extend(content)
        pages.append(
            {
                "page_zero_based": page,
                "filename": filename,
                "sha256": sha256(raw),
                "record_count": len(content),
            }
        )
        page += 1
        if page < total_pages:
            time.sleep(args.delay)

    manifest = {
        "access_date": datetime.date.today().isoformat(),
        "endpoint": API_URL,
        "query": args.query,
        "anonymous": True,
        "digital_only": args.digital_only,
        "year_from": args.year_from,
        "year_to": args.year_to,
        "archive_codes": args.archive_code,
        "fund_code": args.fund_code,
        "inventory_code": args.inventory_code,
        "page_size": args.page_size,
        "reported_total": reported_total,
        "captured_records": len(records),
        "pages": pages,
        "boundary": (
            "Public catalogue/search metadata only. A result is a locator, not "
            "a reading of the underlying archival file or proof of identity."
        ),
    }
    manifest_raw = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
    (args.output_dir / "manifest.json").write_bytes(manifest_raw)

    columns = [
        "essence_id",
        "level",
        "key",
        "title",
        "content",
        "years",
        "archive_code",
        "fund_code",
        "inventory_code",
        "file_code",
        "has_children",
        "has_digital_objects",
    ]
    with (args.output_dir / "records.tsv").open("w", encoding="utf-8") as stream:
        stream.write("\t".join(columns) + "\n")
        for record in records:
            stream.write("\t".join(clean_tsv(record.get(column)) for column in columns) + "\n")

    print(
        f"query={args.query!r} total={reported_total} "
        f"pages={len(pages)} records={len(records)}"
    )


if __name__ == "__main__":
    main()
