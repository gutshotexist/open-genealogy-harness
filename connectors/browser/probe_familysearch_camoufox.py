#!/usr/bin/env python3
"""Open a FamilySearch image-group page with a saved Camoufox profile.

The diagnostic output is deliberately sanitized: it records response URLs and
page-visible text, but never cookies, request headers, or storage-state data.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from camoufox import DefaultAddons
from camoufox.sync_api import Camoufox

INTERESTING_TOKENS = (
    "api",
    "ark:",
    "dgs",
    "film",
    "graphql",
    "image",
    "manifest",
    "record",
    "waypoint",
)


def sanitize_url(url: str) -> str:
    """Drop query strings/fragments that can carry transient credentials."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--storage-state", required=True, type=Path)
    parser.add_argument("--url", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--screenshot", required=True, type=Path)
    parser.add_argument("--wait-ms", default=15_000, type=int)
    args = parser.parse_args()

    responses: list[dict[str, object]] = []

    # The diagnostic does not need content-blocking extensions.  Excluding the
    # default addon also keeps the run reproducible when AMO is slow or offline.
    with Camoufox(
        headless=True,
        humanize=True,
        exclude_addons=list(DefaultAddons),
    ) as browser:
        context = browser.new_context(
            storage_state=str(args.storage_state),
            locale="ru-RU",
            viewport={"width": 1440, "height": 1000},
        )
        page = context.new_page()

        def on_response(response) -> None:
            raw_url = response.url
            lowered = raw_url.lower()
            if any(token in lowered for token in INTERESTING_TOKENS):
                responses.append(
                    {
                        "status": response.status,
                        "url": sanitize_url(raw_url),
                        "content_type": response.headers.get("content-type", ""),
                    }
                )

        page.on("response", on_response)
        page.goto(args.url, wait_until="domcontentloaded", timeout=90_000)
        page.wait_for_timeout(args.wait_ms)

        body_text = page.locator("body").inner_text(timeout=30_000)
        links = []
        for anchor in page.locator("a").all():
            href = anchor.get_attribute("href")
            text = anchor.inner_text().strip()
            if href:
                links.append({"text": text[:240], "href": sanitize_url(href)})

        images = []
        for image in page.locator("img").all():
            src = image.get_attribute("src") or ""
            alt = image.get_attribute("alt") or ""
            if src:
                images.append({"alt": alt[:240], "src": sanitize_url(src)})

        result = {
            "requested_url": sanitize_url(args.url),
            "final_url": sanitize_url(page.url),
            "title": page.title(),
            "body_text": body_text[:50_000],
            "links": links[:500],
            "images": images[:500],
            "responses": responses[:2_000],
        }

        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.screenshot.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        page.screenshot(path=str(args.screenshot), full_page=True)
        context.close()


if __name__ == "__main__":
    main()
