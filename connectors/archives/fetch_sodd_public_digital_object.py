#!/usr/bin/env python3
"""Download one digital object exposed by SODD's public catalogue.

The endpoint is the same anonymous download route used by the public object
page.  This script does not authenticate or attempt to retrieve objects that
are not listed in public catalogue metadata.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import urllib.request
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("uuid")
    parser.add_argument("output", type=Path)
    parser.add_argument("--expected-size", type=int)
    parser.add_argument("--expected-sha256")
    parser.add_argument(
        "--catalogue-hash",
        help=(
            "Opaque absolute_hash value published by SODD. It is recorded "
            "but not treated as a SHA-256 checksum."
        ),
    )
    args = parser.parse_args()

    url = f"https://sodd.by/api/v1/search/digital_object/{args.uuid}"
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "*/*",
            "User-Agent": "genealogy-evidence-research/1.0",
        },
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        raw = response.read()
        content_type = response.headers.get("Content-Type")
        content_disposition = response.headers.get("Content-Disposition")

    digest = hashlib.sha256(raw).hexdigest()
    expected_digest = (args.expected_sha256 or "").lower()
    if args.expected_size is not None and len(raw) != args.expected_size:
        raise RuntimeError(
            f"size mismatch: expected {args.expected_size}, received {len(raw)}"
        )
    if expected_digest and digest != expected_digest:
        raise RuntimeError(
            f"SHA-256 mismatch: expected {expected_digest}, received {digest}"
        )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(raw)
    manifest = {
        "access_date": datetime.date.today().isoformat(),
        "url": url,
        "uuid": args.uuid,
        "anonymous": True,
        "output": args.output.name,
        "size": len(raw),
        "sha256": digest,
        "catalogue_absolute_hash": args.catalogue_hash,
        "content_type": content_type,
        "content_disposition": content_disposition,
        "expected_size_verified": args.expected_size is not None,
        "expected_sha256_verified": bool(expected_digest),
        "boundary": (
            "Downloaded only because the object is listed and served by "
            "SODD's anonymous public catalogue endpoint."
        ),
    }
    manifest_path = args.output.with_suffix(args.output.suffix + ".manifest.json")
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=False))


if __name__ == "__main__":
    main()
