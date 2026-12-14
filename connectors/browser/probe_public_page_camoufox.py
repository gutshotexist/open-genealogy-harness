#!/usr/bin/env python3
"""Capture a public web page with Camoufox without retaining credentials."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from camoufox import DefaultAddons
from camoufox.sync_api import Camoufox


def sanitize_url(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--screenshot", required=True, type=Path)
    parser.add_argument(
        "--skip-screenshot",
        action="store_true",
        help="Skip the full-page screenshot when only the response transcript is needed.",
    )
    parser.add_argument("--wait-ms", type=int, default=20_000)
    parser.add_argument(
        "--ignore-https-errors",
        action="store_true",
        help="Allow capture when a public historical portal serves an incomplete TLS chain.",
    )
    args = parser.parse_args()

    responses: list[dict[str, object]] = []
    with Camoufox(headless=True, humanize=True, exclude_addons=list(DefaultAddons)) as browser:
        context = browser.new_context(
            locale="ru-RU",
            viewport={"width": 1440, "height": 1000},
            ignore_https_errors=args.ignore_https_errors,
        )
        page = context.new_page()

        def on_response(response) -> None:
            responses.append(
                {
                    "status": response.status,
                    "url": sanitize_url(response.url),
                    "method": response.request.method,
                    "post_data": response.request.post_data,
                    "content_type": response.headers.get("content-type", ""),
                }
            )

        page.on("response", on_response)
        page.goto(args.url, wait_until="domcontentloaded", timeout=120_000)
        page.wait_for_timeout(args.wait_ms)

        links = []
        for anchor in page.locator("a").all():
            href = anchor.get_attribute("href")
            if href:
                links.append(
                    {"text": anchor.inner_text().strip()[:240], "href": sanitize_url(href)}
                )

        result = {
            "requested_url": sanitize_url(args.url),
            "final_url": sanitize_url(page.url),
            "title": page.title(),
            "body_text": page.locator("body").inner_text(timeout=30_000)[:100_000],
            "links": links[:2_000],
            "responses": responses[:5_000],
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.screenshot.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        if not args.skip_screenshot:
            page.screenshot(path=str(args.screenshot), full_page=True)
        context.close()


if __name__ == "__main__":
    main()
