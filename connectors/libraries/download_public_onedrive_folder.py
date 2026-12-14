#!/usr/bin/env python3
"""Download every file exposed by an anonymous public OneDrive folder.

The OneDrive web client receives short-lived URLs for files in a public share.
This script uses those URLs only in memory.  It never retains request headers,
cookies, tokens, request bodies, signed URLs, or other browser-session data.
The saved manifest contains only stable public-source metadata and checksums.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen

from camoufox import Camoufox, DefaultAddons


def clean_url(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--expected", type=int, default=0)
    parser.add_argument("--scroll-iterations", type=int, default=30)
    parser.add_argument("--wait-ms", type=int, default=15_000)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    items: dict[str, dict[str, object]] = {}
    expected = {"count": args.expected}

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
            if "application/json" not in response.headers.get("content-type", ""):
                return
            try:
                payload = response.json()
            except Exception:
                return
            if not isinstance(payload, dict):
                return
            folder = payload.get("folder")
            if isinstance(folder, dict) and isinstance(folder.get("childCount"), int):
                expected["count"] = max(expected["count"], folder["childCount"])
            values = payload.get("value")
            if not isinstance(values, list):
                return
            for value in values:
                if not isinstance(value, dict) or not value.get("id") or not value.get("name"):
                    continue
                # The normal URL is a short-lived, capability-scoped link for
                # this already-public item.  The misleading NoAuth variant is
                # currently rejected by OneDrive with HTTP 401.
                download_url = value.get("@content.downloadUrl")
                if not isinstance(download_url, str):
                    continue
                hashes = value.get("file", {}).get("hashes", {})
                items[str(value["id"])] = {
                    "id": str(value["id"]),
                    "name": str(value["name"]),
                    "size": value.get("size"),
                    "sourceSha256": hashes.get("sha256Hash"),
                    "downloadUrl": download_url,
                }

        page.on("response", on_response)
        page.goto(args.url, wait_until="domcontentloaded", timeout=120_000)
        page.wait_for_timeout(args.wait_ms)
        grid = page.locator("[role=grid]")
        if grid.count():
            grid.first.click(position={"x": 900, "y": 700})

        for iteration in range(args.scroll_iterations):
            if expected["count"] and len(items) >= expected["count"]:
                break
            page.keyboard.press("End")
            page.mouse.wheel(0, 50_000)
            page.wait_for_timeout(3_000)
            current = len(items)
            print(
                f"enumerate {iteration + 1}: {current}/{expected['count'] or '?'}",
                flush=True,
            )
        context.close()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    ordered = sorted(items.values(), key=lambda item: str(item["name"]))

    def download_one(item: dict[str, object]) -> dict[str, object]:
        name = str(item["name"])
        target = args.output_dir / name
        source_hash = str(item.get("sourceSha256") or "").lower()
        if not target.exists() or (source_hash and digest(target) != source_hash):
            request = Request(
                str(item["downloadUrl"]),
                headers={"User-Agent": "Mozilla/5.0"},
            )
            with urlopen(request, timeout=180) as response, target.open("wb") as handle:
                while block := response.read(1024 * 1024):
                    handle.write(block)
        local_hash = digest(target)
        if source_hash and local_hash != source_hash:
            raise ValueError("downloaded SHA-256 does not match public metadata")
        return {
            "id": item["id"],
            "name": name,
            "size": target.stat().st_size,
            "sha256": local_hash,
        }

    downloaded: list[dict[str, object]] = []
    failures: list[dict[str, str]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(download_one, item): item for item in ordered}
        for position, future in enumerate(as_completed(futures), start=1):
            item = futures[future]
            name = str(item["name"])
            try:
                downloaded.append(future.result())
                print(f"download {position}/{len(ordered)}: {name}", flush=True)
            except Exception as error:
                (args.output_dir / name).unlink(missing_ok=True)
                failures.append({"name": name, "error": type(error).__name__})
                print(
                    f"failed {position}/{len(ordered)}: {name} ({type(error).__name__})",
                    flush=True,
                )
            time.sleep(0.02)

    downloaded.sort(key=lambda item: str(item["name"]))
    failures.sort(key=lambda item: item["name"])

    manifest = {
        "sourceUrl": clean_url(args.url),
        "capturedAt": datetime.now(timezone.utc).isoformat(),
        "expectedChildCount": expected["count"],
        "enumeratedCount": len(items),
        "downloadedCount": len(downloaded),
        "failureCount": len(failures),
        "files": downloaded,
        "failures": failures,
        "securityBoundary": (
            "Anonymous public-share files only; no headers, cookies, tokens, request "
            "bodies, or signed download URLs retained."
        ),
    }
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    args.manifest.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
