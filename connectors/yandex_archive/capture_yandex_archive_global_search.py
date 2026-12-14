#!/usr/bin/env python3
"""Capture public Yandex Archive search JSON without an authenticated session."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch(url: str) -> bytes:
    # The public Yandex endpoint currently rejects urllib's TLS fingerprint
    # while accepting the same anonymous HTTP request from curl.
    result = subprocess.run(
        [
            "curl",
            "-sS",
            "--fail",
            "--max-time",
            "60",
            "-A",
            (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36"
            ),
            "-H",
            "Accept: application/json,text/plain,*/*",
            url,
        ],
        check=True,
        stdout=subprocess.PIPE,
    )
    return result.stdout


def relay_json(raw: bytes) -> dict:
    text = raw.decode("utf-8")
    marker = "Markdown Content:\n"
    if marker not in text:
        raise ValueError("Jina relay response has no Markdown Content marker")
    return json.loads(text.split(marker, 1)[1].strip())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--build-id", required=True)
    parser.add_argument("--query", action="append", required=True)
    parser.add_argument(
        "--index",
        choices=("archive", "books"),
        default="archive",
        help="Search the archival corpus or the digitized-books corpus.",
    )
    parser.add_argument(
        "--books-source-id",
        help="Optional Yandex Books source UUID used with --index books.",
    )
    parser.add_argument(
        "--books-series-id",
        help="Optional Yandex Books series UUID used with --index books.",
    )
    parser.add_argument(
        "--book-id",
        help="Optional Yandex Book UUID used with --index books.",
    )
    parser.add_argument(
        "--archive-id",
        help="Optional Yandex Archive archive UUID used with --index archive.",
    )
    parser.add_argument(
        "--fund-id",
        help="Optional Yandex Archive fund UUID used with --index archive.",
    )
    parser.add_argument(
        "--inventory-id",
        help="Optional Yandex Archive inventory UUID used with --index archive.",
    )
    parser.add_argument(
        "--file-id",
        help="Optional Yandex Archive file UUID used with --index archive.",
    )
    parser.add_argument("--page-limit", type=int)
    parser.add_argument("--delay", type=float, default=0.25)
    parser.add_argument(
        "--direct",
        action="store_true",
        help="Fetch the public Next.js JSON directly instead of through Jina Reader",
    )
    args = parser.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    manifest = {
        "accessDate": dt.date.today().isoformat(),
        "nextBuildId": args.build_id,
        "scopeParam": (
            "fileId"
            if args.file_id
            else "inventoryId"
            if args.inventory_id
            else "fundId"
            if args.fund_id
            else "archiveId"
            if args.archive_id
            else "bookId"
            if args.book_id
            else "booksSeriesId"
            if args.books_series_id
            else "booksSourceId"
            if args.books_source_id
            else "global"
        ),
        "scopeId": (
            args.file_id
            or args.inventory_id
            or args.fund_id
            or args.archive_id
            or args.book_id
            or args.books_series_id
            or args.books_source_id
        ),
        "index": args.index,
        "fuzzy": False,
        "acquisition": {
            "route": (
                "Yandex public Next.js search JSON fetched directly"
                if args.direct
                else "Yandex public Next.js search JSON relayed verbatim in Jina Reader output"
            ),
            "authenticatedSessionUsed": False,
        },
        "queries": [],
    }

    for query_index, query in enumerate(args.query, 1):
        query_key = f"{query_index:02d}-{hashlib.sha256(query.encode()).hexdigest()[:12]}"
        query_dir = args.out / query_key
        query_dir.mkdir(exist_ok=True)
        query_entry = {
            "query": query,
            "queryKey": query_key,
            "fuzzy": False,
            "totalDocs": None,
            "totalPages": None,
            "capturedPages": 0,
            "pageLimit": args.page_limit,
            "truncated": False,
            "pages": [],
        }

        page_num = 1
        while True:
            params = {"index": args.index, "text": query, "pageNum": page_num}
            if args.books_source_id:
                params["booksSourceId"] = args.books_source_id
            if args.books_series_id:
                params["booksSeriesId"] = args.books_series_id
            if args.book_id:
                params["bookId"] = args.book_id
            if args.archive_id:
                params["archiveId"] = args.archive_id
            if args.fund_id:
                params["fundId"] = args.fund_id
            if args.inventory_id:
                params["inventoryId"] = args.inventory_id
            if args.file_id:
                params["fileId"] = args.file_id
            source_url = (
                f"https://ya.ru/archive/_next/data/{args.build_id}/search.json?"
                + urllib.parse.urlencode(params)
            )
            relay_url = (
                None
                if args.direct
                else "https://r.jina.ai/http://ya.ru/"
                + source_url.removeprefix("https://ya.ru/")
            )
            request_url = source_url if args.direct else relay_url
            raw = fetch(request_url)
            payload = json.loads(raw) if args.direct else relay_json(raw)
            props = payload["pageProps"]
            items = props.get("items", [])
            total_docs = int(props.get("totalDocs", len(items)))
            total_pages = int(props.get("totalPages", 1))
            query_entry["totalDocs"] = total_docs
            query_entry["totalPages"] = total_pages

            raw_name = (
                f"page-{page_num:03d}.source.json"
                if args.direct
                else f"page-{page_num:03d}.relay.txt"
            )
            json_name = f"page-{page_num:03d}.json"
            json_bytes = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode()
            (query_dir / raw_name).write_bytes(raw)
            (query_dir / json_name).write_bytes(json_bytes)
            query_entry["pages"].append(
                {
                    "pageNum": page_num,
                    "sourceUrl": source_url,
                    "relayUrl": relay_url,
                    "rawName": raw_name,
                    "rawSha256": sha256(raw),
                    "jsonName": json_name,
                    "jsonSha256": sha256(json_bytes),
                    "itemCount": len(items),
                    "items": [
                        {
                            "id": item.get("id"),
                            "parentId": item.get("parentId"),
                            "sheetPageNumber": item.get("sheetPageNumber"),
                            "dateFrom": item.get("dateFrom"),
                            "dateTo": item.get("dateTo"),
                            "snippet": item.get("snippet"),
                        }
                        for item in items
                    ],
                }
            )
            query_entry["capturedPages"] += 1

            if page_num >= total_pages:
                break
            if args.page_limit is not None and page_num >= args.page_limit:
                query_entry["truncated"] = True
                break
            page_num += 1
            time.sleep(args.delay)

        manifest["queries"].append(query_entry)

    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
    (args.out / "manifest.json").write_bytes(manifest_bytes)
    print(json.dumps({
        "out": str(args.out),
        "queries": [
            {
                "query": q["query"],
                "totalDocs": q["totalDocs"],
                "totalPages": q["totalPages"],
                "capturedPages": q["capturedPages"],
            }
            for q in manifest["queries"]
        ],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
