#!/usr/bin/env python3
"""Capture one public ICRC WWI card-index marker and its front images.

The script calls only anonymous endpoints used by the ICRC public search UI.
It records the marker JSON, downloads the publicly served card fronts, and
creates a checksum manifest.  It does not authenticate or bypass controls.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import time
import urllib.request
from pathlib import Path

API_TEMPLATE = (
    "https://grandeguerre.icrc.org/api/FileApi/"
    "GetFilestacksForFileMarker/en/{marker_id}/"
)
IMAGE_ROOT = "https://media.grandeguerre.icrc.org"
RESOLUTION = "small-resolution/C/G1"


def fetch(url: str, timeout: int = 90) -> bytes:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "genealogy-evidence-research/1.0"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("marker_id", type=int)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--delay", type=float, default=0.05)
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    api_url = API_TEMPLATE.format(marker_id=args.marker_id)
    raw_json = fetch(api_url)
    stacks = json.loads(raw_json)
    (args.output_dir / "marker.json").write_bytes(raw_json)

    files: list[dict[str, object]] = []
    for stack in stacks:
        for card in stack.get("files") or []:
            filename = f"{card['fileName']}_0.JPG"
            url = (
                f"{IMAGE_ROOT}/{RESOLUTION}/{card['filePath']}/"
                f"{filename}"
            )
            raw = fetch(url)
            (args.output_dir / filename).write_bytes(raw)
            files.append(
                {
                    "file_stack_id": stack.get("fileStackId"),
                    "file_id": card.get("fileId"),
                    "filename": filename,
                    "url": url,
                    "size": len(raw),
                    "sha256": digest(raw),
                }
            )
            time.sleep(args.delay)

    manifest = {
        "access_date": datetime.date.today().isoformat(),
        "source": "ICRC historical archives: Prisoners of the First World War",
        "api_url": api_url,
        "marker_id": args.marker_id,
        "anonymous": True,
        "resolution": RESOLUTION,
        "stack_count": len(stacks),
        "downloaded_fronts": len(files),
        "marker_json_sha256": digest(raw_json),
        "files": files,
        "boundary": (
            "Index cards are arranged alphabetically but are not exhaustive, "
            "especially for Russian prisoners. OCR hits require visual review."
        ),
    }
    (args.output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"marker={args.marker_id} stacks={len(stacks)} "
        f"fronts={len(files)} output={args.output_dir}"
    )


if __name__ == "__main__":
    main()
