#!/usr/bin/env python3
"""Capture and map every public child record of an RSL series record."""

from __future__ import annotations

import argparse
import csv
import html as html_lib
import json
import re
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

from lxml import html

LANDING_URL = "https://search.rsl.ru/ru/search"
PARTICULAR_URL = "https://search.rsl.ru/site/ajax-particular?language=ru"


def normalize(value: str) -> str:
    return " ".join(html_lib.unescape(value).split())


def capture(up_record_id: str, catalog: str) -> dict:
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    landing_request = urllib.request.Request(LANDING_URL, headers={"User-Agent": "Mozilla/5.0"})
    with opener.open(landing_request, timeout=90) as response:
        landing = response.read().decode("utf-8", errors="replace")
    csrf_match = re.search(r'<meta name="csrf-token" content="([^"]+)"', landing)
    if not csrf_match:
        raise RuntimeError("RSL CSRF token not found")
    csrf = html_lib.unescape(csrf_match.group(1))

    form = urllib.parse.urlencode(
        {"_csrf": csrf, "upRecordId": up_record_id, "cat": catalog}
    ).encode("utf-8")
    request = urllib.request.Request(
        PARTICULAR_URL,
        data=form,
        headers={
            "User-Agent": "Mozilla/5.0",
            "X-Requested-With": "XMLHttpRequest",
            "X-CSRF-Token": csrf,
        },
    )
    with opener.open(request, timeout=240) as response:
        return json.load(response)


def parse_rows(payload: dict) -> list[dict[str, str]]:
    root = html.fromstring(payload.get("contentItems") or "<div/>")
    rows: list[dict[str, str]] = []
    for item in root.xpath(
        "//div[contains(concat(' ', normalize-space(@class), ' '), ' search-subitem ')]"
    ):
        rsl_id = item.get("data-id") or ""
        description = item.xpath(
            ".//span[contains(concat(' ', normalize-space(@class), ' '), ' search-descr ')]/span[1]"
        )
        view_links = item.xpath(".//a[starts-with(@href, '/ru/view/')]/@href")
        rows.append(
            {
                "rsl_id": rsl_id,
                "decade": item.get("data-decade") or "",
                "record_url": f"https://search.rsl.ru/ru/record/{rsl_id}",
                "view_url": "https://search.rsl.ru" + view_links[0] if view_links else "",
                "description": normalize(" ".join(description[0].itertext())) if description else "",
            }
        )
    return rows


def write_tsv(path: Path, rows: list[dict[str, str]], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--up-record-id", required=True, help="RSL parent (series) record id")
    parser.add_argument("--catalog", default="rsl01")
    parser.add_argument("--compare-tsv", type=Path)
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    payload = capture(args.up_record_id, args.catalog)
    (args.output_dir / "rsl-series-children.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    rows = parse_rows(payload)
    fields = ["rsl_id", "decade", "record_url", "view_url", "description"]
    write_tsv(args.output_dir / "rsl-series-children.tsv", rows, fields)

    summary: dict[str, object] = {
        "up_record_id": args.up_record_id,
        "catalog": args.catalog,
        "reported_total_hits": payload.get("TotalHits"),
        "reported_page_size": payload.get("PageSize"),
        "captured_rows": len(rows),
        "captured_unique_ids": len({row["rsl_id"] for row in rows}),
        "rows_with_public_view": sum(bool(row["view_url"]) for row in rows),
    }

    if args.compare_tsv:
        with args.compare_tsv.open(encoding="utf-8") as stream:
            comparison_rows = list(csv.DictReader(stream, delimiter="\t"))
        comparison_ids = {row["rsl_id"] for row in comparison_rows}
        rsl_by_id = {row["rsl_id"]: row for row in rows}
        rsl_ids = set(rsl_by_id)
        diff_rows: list[dict[str, str]] = []
        for rsl_id in sorted(rsl_ids - comparison_ids):
            diff_rows.append({"side": "RSL_ONLY", **rsl_by_id[rsl_id]})
        for rsl_id in sorted(comparison_ids - rsl_ids):
            comparison = next(row for row in comparison_rows if row["rsl_id"] == rsl_id)
            diff_rows.append(
                {
                    "side": "COMPARISON_ONLY",
                    "rsl_id": rsl_id,
                    "decade": "",
                    "record_url": f"https://search.rsl.ru/ru/record/{rsl_id}",
                    "view_url": "",
                    "description": comparison.get("title", ""),
                }
            )
        diff_fields = ["side", *fields]
        write_tsv(args.output_dir / "rsl-vs-comparison-diff.tsv", diff_rows, diff_fields)
        summary.update(
            {
                "comparison_unique_ids": len(comparison_ids),
                "rsl_only_ids": len(rsl_ids - comparison_ids),
                "comparison_only_ids": len(comparison_ids - rsl_ids),
            }
        )

    (args.output_dir / "capture-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
