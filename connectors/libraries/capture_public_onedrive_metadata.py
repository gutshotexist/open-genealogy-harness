#!/usr/bin/env python3
"""Capture safe metadata from an anonymous public OneDrive folder.

The browser may obtain a short-lived anonymous Microsoft token while rendering
the public share.  This script never records headers, request bodies, signed
download URLs, cookies, or tokens.  It preserves only folder/file identity and
parent structure needed to audit the public corpus.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from camoufox import DefaultAddons
from camoufox.sync_api import Camoufox


def clean_url(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def clean_parent(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    allowed = ("driveId", "driveType", "id", "name", "path")
    return {key: value[key] for key in allowed if key in value}


def clean_item(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    item: dict[str, object] = {}
    for key in ("id", "name", "size", "createdDateTime", "lastModifiedDateTime"):
        if key in value:
            item[key] = value[key]
    if isinstance(value.get("folder"), dict):
        item["folder"] = {
            key: value["folder"][key]
            for key in ("childCount", "view")
            if key in value["folder"]
        }
    if isinstance(value.get("file"), dict):
        item["file"] = {
            key: value["file"][key]
            for key in ("mimeType", "hashes")
            if key in value["file"]
        }
    parent = clean_parent(value.get("parentReference"))
    if parent:
        item["parentReference"] = parent
    return item


def clean_payload(payload: object) -> dict[str, object] | None:
    if not isinstance(payload, dict):
        return None
    result: dict[str, object] = {}
    root = clean_item(payload)
    if root and root.get("id"):
        result["item"] = root
    children = payload.get("value")
    if isinstance(children, list):
        result["children"] = [
            item for child in children if (item := clean_item(child)) is not None
        ]
    if "@odata.nextLink" in payload:
        result["hasNextPage"] = True
    return result or None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--wait-ms", type=int, default=30_000)
    args = parser.parse_args()

    captures: list[dict[str, object]] = []
    with Camoufox(
        headless=True,
        humanize=True,
        exclude_addons=list(DefaultAddons),
    ) as browser:
        context = browser.new_context(
            locale="ru-RU",
            viewport={"width": 1440, "height": 1000},
        )
        page = context.new_page()

        def on_response(response) -> None:
            url = response.url
            if "microsoftpersonalcontent.com/_api/v2.0/" not in url:
                return
            if "application/json" not in response.headers.get("content-type", ""):
                return
            try:
                payload = clean_payload(response.json())
            except Exception:
                return
            if payload:
                captures.append(
                    {
                        "status": response.status,
                        "url": clean_url(url),
                        "payload": payload,
                    }
                )

        page.on("response", on_response)
        page.goto(args.url, wait_until="domcontentloaded", timeout=120_000)
        page.wait_for_timeout(args.wait_ms)

        result = {
            "requestedUrl": clean_url(args.url),
            "finalUrl": clean_url(page.url),
            "title": page.title(),
            "captures": captures,
            "securityBoundary": (
                "Anonymous public-share metadata only; no headers, request bodies, "
                "cookies, tokens, or signed download URLs retained."
            ),
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        context.close()


if __name__ == "__main__":
    main()
