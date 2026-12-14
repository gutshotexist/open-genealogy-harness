#!/usr/bin/env python3
"""Capture a public RSL catalogue search result set (default: conviction registers)."""

from __future__ import annotations

import argparse
import csv
import html as html_lib
import json
import re
import time
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

from lxml import html

SEARCH_PAGE = "https://search.rsl.ru/ru/search"
SEARCH_API = "https://search.rsl.ru/site/ajax-search?language=ru"
DEFAULT_QUERY = "title:(Ведомость справок о судимости)"


def normalize(value: str) -> str:
    return " ".join(html_lib.unescape(value).split())


def post_page(
    opener: urllib.request.OpenerDirector,
    csrf: str,
    query: str,
    page: int,
    year_from: str = "",
    year_to: str = "",
) -> dict:
    form = {
        "_csrf": csrf,
        "SearchFilterForm[search]": query,
        "SearchFilterForm[page]": str(page),
        "SearchFilterForm[updatedFields][]": "search" if page == 1 else "page",
        "SearchFilterForm[pubyearfrom]": year_from,
        "SearchFilterForm[pubyearto]": year_to,
    }
    request = urllib.request.Request(
        SEARCH_API,
        data=urllib.parse.urlencode(form).encode("utf-8"),
        headers={
            "User-Agent": "Mozilla/5.0",
            "X-Requested-With": "XMLHttpRequest",
            "X-CSRF-Token": csrf,
        },
    )
    last_error: Exception | None = None
    for attempt in range(1, 6):
        try:
            with opener.open(request, timeout=180) as response:
                payload = json.load(response)
            if int(payload.get("TotalHits") or 0) == 0:
                raise RuntimeError(f"RSL returned a zero-hit page for page {page}")
            return payload
        except Exception as exc:  # network and transient catalogue errors are both retryable
            last_error = exc
            if attempt < 5:
                time.sleep(attempt * 2)
    raise RuntimeError(f"RSL page {page} failed after retries: {last_error}")


def extract_rows(payload: dict, page: int) -> list[dict[str, str | int]]:
    root = html.fromstring(payload.get("content") or payload.get("contentItems") or "<div/>")
    rows: list[dict[str, str | int]] = []
    for item in root.xpath("//div[contains(concat(' ', normalize-space(@class), ' '), ' search-item ')]"):
        record_links = item.xpath(".//a[starts-with(@href, '/ru/record/')]/@href")
        if not record_links:
            continue
        record_url = record_links[0]
        record_match = re.search(r"/ru/record/(\d+)", record_url)
        if not record_match:
            continue
        main_info = item.xpath(
            ".//span[contains(concat(' ', normalize-space(@class), ' '), ' js-item-maininfo ')]"
        )
        text = normalize(" ".join(main_info[0].itertext())) if main_info else normalize(" ".join(item.itertext()))
        view_links = item.xpath(".//a[starts-with(@href, '/ru/view/')]/@href")
        rows.append(
            {
                "page": page,
                "rank_on_page": len(rows) + 1,
                "rsl_id": record_match.group(1),
                "record_url": "https://search.rsl.ru" + record_url,
                "view_url": "https://search.rsl.ru" + view_links[0] if view_links else "",
                "main_info": text,
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--query", default=DEFAULT_QUERY)
    parser.add_argument("--year-from", default="")
    parser.add_argument("--year-to", default="")
    parser.add_argument("--delay", type=float, default=0.2)
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = args.output_dir / "raw"
    raw_dir.mkdir(exist_ok=True)

    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    request = urllib.request.Request(SEARCH_PAGE, headers={"User-Agent": "Mozilla/5.0"})
    with opener.open(request, timeout=60) as response:
        landing = response.read().decode("utf-8", errors="replace")
    csrf_match = re.search(r'<meta name="csrf-token" content="([^"]+)"', landing)
    if not csrf_match:
        raise RuntimeError("RSL CSRF token not found")
    csrf = html_lib.unescape(csrf_match.group(1))

    first = post_page(opener, csrf, args.query, 1, args.year_from, args.year_to)
    max_page = int(first.get("MaxDisplayPage") or first.get("MaxPage") or 1)
    rows: list[dict[str, str | int]] = []
    for page in range(1, max_page + 1):
        raw_path = raw_dir / f"page-{page:03d}.json"
        payload = None
        if raw_path.exists():
            try:
                candidate = json.loads(raw_path.read_text(encoding="utf-8"))
                if int(candidate.get("TotalHits") or 0) == int(first.get("TotalHits") or 0):
                    payload = candidate
            except (OSError, ValueError):
                pass
        if payload is None:
            payload = (
                first
                if page == 1
                else post_page(opener, csrf, args.query, page, args.year_from, args.year_to)
            )
        raw_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        page_rows = extract_rows(payload, page)
        rows.extend(page_rows)
        print(f"page {page}/{max_page}: {len(page_rows)} records", flush=True)
        if page < max_page:
            time.sleep(args.delay)

    fields = ["page", "rank_on_page", "rsl_id", "record_url", "view_url", "main_info"]
    with (args.output_dir / "rsl-search-records.tsv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)

    summary = {
        "query": args.query,
        "publication_year_from": args.year_from,
        "publication_year_to": args.year_to,
        "reported_total_hits": first.get("TotalHits"),
        "reported_total_hits_exact": first.get("TotalHitsExact"),
        "reported_max_display_page": max_page,
        "captured_rows": len(rows),
        "captured_unique_rsl_ids": len({str(row["rsl_id"]) for row in rows}),
    }
    (args.output_dir / "capture-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
