#!/usr/bin/env python3
"""Capture the public, anonymous HRYC search snippets reproducibly.

The site intentionally withholds archive locators from anonymous users.  This
tool records only the HTML and snippets that the public search page returns; it
does not log in, submit credentials, or call private endpoints.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import html
import json
import math
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

TOTAL_RE = re.compile(
    r"Total:</span>&nbsp;<span style=\"font-weight:bold\">(\d+)</span>"
)
RESULT_RE = re.compile(
    r'<div style="margin: 1em">\s*<div>(.*?)</div>\s*'
    r'<span>Для получения остальной информации необходимо',
    re.DOTALL,
)
TAG_RE = re.compile(r"<[^>]+>")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_snippet(fragment: str) -> str:
    text = fragment.replace("<br/>", "\n").replace("<br />", "\n")
    text = TAG_RE.sub("", text)
    text = html.unescape(text).replace("\u2591", "░")
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def fetch(url: str) -> bytes:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "genealogy-evidence-research/1.0"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def build_url(
    query: str,
    page: int,
    source: str,
    *,
    no_fuzziness: bool,
    no_stemming: bool,
) -> str:
    params_dict = {
        "R.Q": query,
        "R.Page": str(page),
        "R.Sources": source,
    }
    if no_fuzziness:
        params_dict["R.NoFuzziness"] = "true"
    if no_stemming:
        params_dict["R.NoStemming"] = "true"
    params = urllib.parse.urlencode(params_dict)
    return f"https://hryc.by/search?{params}"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("query")
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--source", default="hsid1_niab/metrics")
    parser.add_argument("--delay", type=float, default=1.25)
    parser.add_argument(
        "--allow-fuzziness",
        action="store_true",
        help="Let HRYC include fuzzy OCR matches (disabled by default).",
    )
    parser.add_argument(
        "--allow-stemming",
        action="store_true",
        help="Let HRYC stem query terms (disabled by default).",
    )
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    pages: list[dict[str, object]] = []
    snippets: list[dict[str, object]] = []

    no_fuzziness = not args.allow_fuzziness
    no_stemming = not args.allow_stemming
    first_url = build_url(
        args.query,
        1,
        args.source,
        no_fuzziness=no_fuzziness,
        no_stemming=no_stemming,
    )
    first_raw = fetch(first_url)
    first_text = first_raw.decode("utf-8")
    total_match = TOTAL_RE.search(first_text)
    if not total_match:
        raise RuntimeError("HRYC response has no public total")
    total = int(total_match.group(1))
    page_count = max(1, math.ceil(total / 20))

    for page in range(1, page_count + 1):
        url = build_url(
            args.query,
            page,
            args.source,
            no_fuzziness=no_fuzziness,
            no_stemming=no_stemming,
        )
        raw = first_raw if page == 1 else fetch(url)
        text = raw.decode("utf-8")
        filename = f"page-{page:03d}.html"
        (args.output_dir / filename).write_bytes(raw)
        blocks = RESULT_RE.findall(text)
        pages.append(
            {
                "page": page,
                "url": url,
                "filename": filename,
                "sha256": sha256(raw),
                "public_snippet_count": len(blocks),
            }
        )
        for index, block in enumerate(blocks, start=1):
            snippets.append(
                {
                    "ordinal": (page - 1) * 20 + index,
                    "page": page,
                    "snippet": normalize_snippet(block),
                }
            )
        if page < page_count:
            time.sleep(args.delay)

    manifest = {
        "access_date": datetime.date.today().isoformat(),
        "query": args.query,
        "source": args.source,
        "no_fuzziness": no_fuzziness,
        "no_stemming": no_stemming,
        "anonymous": True,
        "reported_total": total,
        "captured_public_snippets": len(snippets),
        "pages": pages,
        "boundary": (
            "HRYC hides archive call number, year, parish, and image link from "
            "anonymous users; snippets are OCR leads, not source readings."
        ),
        "snippets": snippets,
    }
    manifest_raw = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
    (args.output_dir / "manifest.json").write_bytes(manifest_raw)
    with (args.output_dir / "snippets.tsv").open("w", encoding="utf-8") as stream:
        stream.write("ordinal\tpage\tsnippet\n")
        for row in snippets:
            snippet = str(row["snippet"]).replace("\t", " ").replace("\n", " | ")
            stream.write(f'{row["ordinal"]}\t{row["page"]}\t{snippet}\n')

    print(
        f"query={args.query!r} total={total} pages={page_count} "
        f"snippets={len(snippets)}"
    )


if __name__ == "__main__":
    main()
