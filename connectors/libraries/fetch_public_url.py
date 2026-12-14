#!/usr/bin/env python3
"""Save a public web resource with minimal provenance metadata."""

from __future__ import annotations

import argparse
import hashlib
import json
import urllib.request
from datetime import date
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("output", type=Path)
    parser.add_argument("--access-date", default=date.today().isoformat())
    args = parser.parse_args()

    request = urllib.request.Request(
        args.url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
            ),
            "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.7",
        },
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        raw = response.read()
        final_url = response.geturl()
        content_type = response.headers.get("Content-Type")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(raw)
    metadata = {
        "access_date": args.access_date,
        "requested_url": args.url,
        "final_url": final_url,
        "content_type": content_type,
        "byte_length": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "boundary": "Anonymous public web capture; content authority must be assessed separately.",
    }
    metadata_path = args.output.with_name(args.output.name + ".metadata.json")
    metadata_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(metadata, ensure_ascii=False))


if __name__ == "__main__":
    main()
