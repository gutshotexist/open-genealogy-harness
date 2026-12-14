#!/usr/bin/env python3
"""Test whether an anonymous OneDrive share also exposes sibling folders.

The browser receives a short-lived, capability-scoped authorization value for
an already-public share.  This script uses it only in memory to request the
shared item's parent and the parent's children.  It never persists or prints
headers, cookies, tokens, signed URLs, or response bodies.  Output is restricted
to stable folder/file metadata and explicit HTTP status codes.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from camoufox import Camoufox, DefaultAddons


def clean_url(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def clean_item(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    item: dict[str, object] = {}
    for key in ("id", "name", "size", "createdDateTime", "lastModifiedDateTime"):
        if key in value:
            item[key] = value[key]
    folder = value.get("folder")
    if isinstance(folder, dict):
        item["folder"] = {
            key: folder[key] for key in ("childCount",) if key in folder
        }
    file_value = value.get("file")
    if isinstance(file_value, dict):
        item["file"] = {
            key: file_value[key] for key in ("mimeType",) if key in file_value
        }
    parent = value.get("parentReference")
    if isinstance(parent, dict):
        item["parentReference"] = {
            key: parent[key]
            for key in ("driveId", "driveType", "id", "name", "path")
            if key in parent
        }
    return item or None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--wait-ms", type=int, default=15_000)
    args = parser.parse_args()

    captured: dict[str, object] = {}
    captured_children_request: dict[str, object] = {}
    output: dict[str, object] = {
        "sourceUrl": clean_url(args.url),
        "securityBoundary": (
            "Anonymous public-share capability used only in memory; no headers, "
            "cookies, tokens, signed URLs, or raw response bodies retained."
        ),
    }

    with Camoufox(
        headless=True,
        humanize=True,
        exclude_addons=list(DefaultAddons),
    ) as browser:
        context = browser.new_context(
            locale="ru-RU", viewport={"width": 1440, "height": 1000}
        )
        page = context.new_page()

        def on_request(request) -> None:
            if captured_children_request:
                return
            parts = urlsplit(request.url)
            if "microsoftpersonalcontent.com" not in parts.netloc:
                return
            if request.method != "POST" or not parts.path.endswith("/children"):
                return
            if "/_api/v2.0/drives/" not in parts.path or "/items/" not in parts.path:
                return
            body = request.post_data_buffer
            if not body:
                return
            try:
                headers = request.all_headers()
            except Exception:
                headers = request.headers
            captured_children_request.update(
                {"url": request.url, "headers": headers, "body": body}
            )

        def on_response(response) -> None:
            if captured:
                return
            url = response.url
            if "microsoftpersonalcontent.com/_api/v2.0/shares/" not in url:
                return
            if not urlsplit(url).path.endswith("/driveitem"):
                return
            try:
                payload = response.json()
                request_headers = response.request.headers
            except Exception:
                return
            if not isinstance(payload, dict):
                return
            parent = payload.get("parentReference")
            if not isinstance(parent, dict):
                return
            drive_id = parent.get("driveId")
            parent_id = parent.get("id")
            auth = request_headers.get("authorization")
            if not all(isinstance(value, str) and value for value in (drive_id, parent_id, auth)):
                return
            captured.update(
                {
                    "host": urlsplit(url).netloc,
                    "drive_id": drive_id,
                    "parent_id": parent_id,
                    "authorization": auth,
                    "shared_item": clean_item(payload),
                }
            )

        page.on("request", on_request)
        page.on("response", on_response)
        page.goto(args.url, wait_until="domcontentloaded", timeout=120_000)
        page.wait_for_timeout(args.wait_ms)

        output["finalUrl"] = clean_url(page.url)
        output["title"] = page.title()
        output["sharedItem"] = captured.get("shared_item")

        if captured:
            base = (
                f"https://{captured['host']}/_api/v2.0/drives/"
                f"{captured['drive_id']}/items/{captured['parent_id']}"
            )
            headers = {"Authorization": str(captured["authorization"])}
            parent_response = context.request.get(base, headers=headers, timeout=60_000)
            output["parentStatus"] = parent_response.status
            if parent_response.ok:
                try:
                    output["parentItem"] = clean_item(parent_response.json())
                except Exception:
                    output["parentParse"] = "failed"

            children_response = context.request.get(
                base + "/children", headers=headers, timeout=60_000
            )
            output["siblingsStatus"] = children_response.status
            if children_response.ok:
                try:
                    payload = children_response.json()
                    values = payload.get("value") if isinstance(payload, dict) else None
                    if isinstance(values, list):
                        output["siblings"] = [
                            item
                            for value in values
                            if (item := clean_item(value)) is not None
                        ]
                        output["hasNextPage"] = "@odata.nextLink" in payload
                except Exception:
                    output["siblingsParse"] = "failed"

            # The OneDrive UI currently requests children with a multipart POST
            # rather than the documented GET.  Replay the same anonymous,
            # capability-scoped request in memory while changing only the item
            # id to the parent.  A 404/403 is a useful, bounded result: it means
            # the public capability does not cover sibling folders.
            if captured_children_request:
                original_url = str(captured_children_request["url"])
                original_parts = urlsplit(original_url)
                parent_path = re.sub(
                    r"(/items/)[^/]+(/children)$",
                    rf"\g<1>{captured['parent_id']}\g<2>",
                    original_parts.path,
                )
                parent_children_url = urlunsplit(
                    (
                        original_parts.scheme,
                        original_parts.netloc,
                        parent_path,
                        original_parts.query,
                        "",
                    )
                )
                replay_headers = {
                    key: value
                    for key, value in dict(
                        captured_children_request["headers"]
                    ).items()
                    if key.lower()
                    not in {"content-length", "host", ":authority", ":method", ":path"}
                }
                replay_response = context.request.fetch(
                    parent_children_url,
                    method="POST",
                    headers=replay_headers,
                    data=captured_children_request["body"],
                    timeout=60_000,
                )
                output["parentChildrenPostStatus"] = replay_response.status
                if replay_response.ok:
                    try:
                        payload = replay_response.json()
                        values = payload.get("value") if isinstance(payload, dict) else None
                        if isinstance(values, list):
                            output["parentChildrenPost"] = [
                                item
                                for value in values
                                if (item := clean_item(value)) is not None
                            ]
                            output["parentChildrenPostHasNextPage"] = (
                                "@odata.nextLink" in payload
                            )
                    except Exception:
                        output["parentChildrenPostParse"] = "failed"

            # Some anonymous OneDrive links carry their item-scoped capability
            # in the normal UI URL.  Replacing only the item id is a second,
            # public-share-boundary test: a parent that is not covered by the
            # capability should remain unavailable.  The raw candidate URL is
            # deliberately never written to disk.
            final_parts = urlsplit(page.url)
            query = parse_qsl(final_parts.query, keep_blank_values=True)
            if query:
                replaced = []
                for key, value in query:
                    if key.lower() in {"id", "resid"}:
                        value = str(captured["parent_id"])
                    replaced.append((key, value))
                parent_ui_url = urlunsplit(
                    (
                        final_parts.scheme,
                        final_parts.netloc,
                        final_parts.path,
                        urlencode(replaced),
                        "",
                    )
                )
                parent_captures: list[dict[str, object]] = []
                parent_page = context.new_page()

                def on_parent_response(response) -> None:
                    url = response.url
                    if "microsoftpersonalcontent.com/_api/v2.0/" not in url:
                        return
                    if "application/json" not in response.headers.get("content-type", ""):
                        return
                    try:
                        payload = response.json()
                    except Exception:
                        return
                    if not isinstance(payload, dict):
                        return
                    safe: dict[str, object] = {"status": response.status}
                    item = clean_item(payload)
                    if item:
                        safe["item"] = item
                    values = payload.get("value")
                    if isinstance(values, list):
                        safe["children"] = [
                            item
                            for value in values
                            if (item := clean_item(value)) is not None
                        ]
                        safe["hasNextPage"] = "@odata.nextLink" in payload
                    if len(safe) > 1:
                        parent_captures.append(safe)

                parent_page.on("response", on_parent_response)
                try:
                    response = parent_page.goto(
                        parent_ui_url, wait_until="domcontentloaded", timeout=120_000
                    )
                    parent_page.wait_for_timeout(args.wait_ms)
                    output["parentUiStatus"] = response.status if response else None
                    output["parentUiFinalUrl"] = clean_url(parent_page.url)
                    output["parentUiTitle"] = parent_page.title()
                    output["parentUiCaptures"] = parent_captures
                except Exception as error:
                    output["parentUiError"] = type(error).__name__
                finally:
                    parent_page.close()
        else:
            output["captureStatus"] = "no capability-scoped request observed"

        context.close()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
