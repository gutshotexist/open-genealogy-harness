#!/usr/bin/env python3
"""Probe the public GАSO inventory tab without login or retained cookies."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from camoufox import DefaultAddons
from camoufox.sync_api import Camoufox


def sanitize_url(url: str) -> str:
    """Remove JSF session identifiers while retaining public query parameters."""
    return re.sub(r";jsessionid=[^?]+", "", url)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--query")
    parser.add_argument("--rows-per-page", type=int)
    parser.add_argument("--page-number", type=int)
    parser.add_argument("--target-code")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--screenshot", required=True, type=Path)
    parser.add_argument("--wait-ms", type=int, default=5_000)
    args = parser.parse_args()

    responses: list[dict[str, object]] = []
    with Camoufox(headless=True, humanize=True, exclude_addons=list(DefaultAddons)) as browser:
        context = browser.new_context(
            locale="ru-RU",
            viewport={"width": 1440, "height": 1000},
            ignore_https_errors=True,
        )
        page = context.new_page()

        def on_response(response) -> None:
            responses.append(
                {
                    "status": response.status,
                    "url": sanitize_url(response.url),
                    "method": response.request.method,
                    "content_type": response.headers.get("content-type", ""),
                }
            )

        page.on("response", on_response)
        page.goto(args.url, wait_until="domcontentloaded", timeout=120_000)
        page.wait_for_timeout(args.wait_ms)

        units = page.get_by_text("Единицы хранения", exact=True)
        units.click(timeout=30_000)
        page.wait_for_timeout(args.wait_ms)

        search = page.get_by_placeholder("Введите номер или фрагмент заголовка дела...")
        if args.query and search.count():
            search.fill("")
            search.press_sequentially(args.query, delay=80)
            search.press("Enter")
            page.wait_for_timeout(args.wait_ms)

        if args.rows_per_page:
            rpp = page.locator("select.ui-paginator-rpp-options").last
            rpp.select_option(str(args.rows_per_page))
            page.wait_for_timeout(args.wait_ms)

        if args.page_number:
            paginator = page.locator("div.ui-paginator-bottom").last
            paginator.get_by_text(str(args.page_number), exact=True).click(timeout=30_000)
            page.wait_for_timeout(args.wait_ms)

        target_row_before = ""
        target_row_after = ""
        if args.target_code:
            target_cell = page.get_by_text(args.target_code, exact=True)
            if target_cell.count():
                target_row = target_cell.first.locator("xpath=ancestor::tr")
                target_row_before = target_row.inner_text().strip()
                target_row.locator("a.ui-commandlink").click(timeout=30_000)
                page.wait_for_timeout(args.wait_ms)
                refreshed_cell = page.get_by_text(args.target_code, exact=True)
                if refreshed_cell.count():
                    target_row_after = refreshed_cell.first.locator("xpath=ancestor::tr").inner_text().strip()

        rows = []
        for row in page.locator("table tbody tr").all():
            text = row.inner_text().strip()
            if text:
                rows.append(text)

        result = {
            "requested_url": sanitize_url(args.url),
            "final_url": sanitize_url(page.url),
            "title": page.title(),
            "query": args.query,
            "rows_per_page": args.rows_per_page,
            "page_number": args.page_number,
            "target_code": args.target_code,
            "target_row_before": target_row_before,
            "target_row_after": target_row_after,
            "body_text": page.locator("body").inner_text(timeout=30_000)[:200_000],
            "table_rows": rows[:2_000],
            "responses": responses[:5_000],
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.screenshot.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        page.screenshot(path=str(args.screenshot), full_page=True)
        context.close()


if __name__ == "__main__":
    main()
