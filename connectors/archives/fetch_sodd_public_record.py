#!/usr/bin/env python3
"""Capture one public SODD catalogue record reproducibly.

Only the anonymous ``/api/v1/search`` detail endpoints used by SODD's public
record pages are called.  The script does not authenticate, order copies, or
attempt to retrieve digital objects that the catalogue does not expose.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import urllib.request
from pathlib import Path

ENDPOINTS = {
    "fund": "funds",
    "inventory": "inventories",
    "file": "archive_files",
    "document": "documents",
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("level", choices=ENDPOINTS)
    parser.add_argument("uuid")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    endpoint = ENDPOINTS[args.level]
    url = f"https://sodd.by/api/v1/search/{endpoint}/{args.uuid}"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "genealogy-evidence-research/1.0"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        raw = response.read()

    parsed = json.loads(raw)
    if parsed.get("uuid") != args.uuid:
        raise RuntimeError("SODD returned a different UUID")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    print(
        json.dumps(
            {
                "url": url,
                "output": str(args.output),
                "sha256": digest,
                "level": parsed.get("level"),
                "cipher": parsed.get("cipher"),
                "dates": parsed.get("dates"),
                "quantity": parsed.get("quantity"),
                "has_children": parsed.get("has_children"),
                "digital_objects": len(parsed.get("digital_objects") or []),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
