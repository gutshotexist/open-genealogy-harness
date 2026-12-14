#!/usr/bin/env python3
"""Capture one exact public RGIA catalogue record reproducibly.

The current RGIA catalogue renders search results through an anonymous AJAX
tree.  This helper follows only the public form and public object-card routes;
it does not authenticate, order copies, or access paid scans.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import html
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://fgurgia.ru"
USER_AGENT = "genealogy-evidence-research/1.0"


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=90) as response:
        return response.read()


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def strip_markup(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value)
    return " ".join(html.unescape(value).split())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("fund")
    parser.add_argument("inventory")
    parser.add_argument("file")
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()

    params = [
        ("type", "custom"),
        ("searchObjectType", "DOCUMENTS"),
        ("customSearchUniqueId", ""),
        ("p0.v", args.fund),
        ("p0.t", ""),
        ("p0.d", ""),
        ("p0.c", "3413"),
        ("p0.a", "1590"),
        ("p1.v", args.inventory),
        ("p1.t", ""),
        ("p1.d", ""),
        ("p1.c", "3413"),
        ("p1.a", "201891708"),
        # The public form initially labels this parameter p3 because p2 is an
        # optional inventory-section field.  RGIA normalizes it to p2 in the
        # returned form when the optional field is omitted.
        ("p3.v", args.file),
        ("p3.t", ""),
        ("p3.d", ""),
        ("p3.c", "12"),
        ("p3.a", "1594"),
    ]
    search_url = f"{BASE}/search?{urllib.parse.urlencode(params)}"
    search_raw = fetch(search_url)
    search_text = search_raw.decode("utf-8", errors="replace")

    index_match = re.search(
        r"Найдено по запросу:\s*Дела.*?data-search-index=\"(\d+)\"",
        search_text,
        flags=re.S,
    )
    if not index_match:
        raise RuntimeError("RGIA search index was not found in the response")
    search_index = index_match.group(1)

    tree_params = {
        "page": "1",
        "nPage": "1",
        "size": "50",
        "id": "0",
        "parentId": "",
        "objectType": "",
        "orderNumber": "0",
        "showPageList": "true",
        "count": "0",
        "alphabet": "",
        "tabId": "0",
        "completeWorkId": "-1",
    }
    tree_url = (
        f"{BASE}/ajax/tree/{search_index}?"
        f"{urllib.parse.urlencode(tree_params)}"
    )
    tree_raw = fetch(tree_url)
    nodes = json.loads(tree_raw)

    expected_cipher = f"Ф. {args.fund} Оп. {args.inventory} Д. {args.file}"
    # A substring check also matched case numbers such as 5000--5009 when the
    # requested case was 500.  The public tree renders each node as
    # ``Шифр <cipher> Заголовок ...``; use both labels as exact boundaries.
    exact_marker = f"Шифр {expected_cipher} Заголовок"
    exact_nodes = [
        node for node in nodes if exact_marker in strip_markup(node["text"])
    ]
    if len(exact_nodes) != 1:
        raise RuntimeError(
            f"expected one exact RGIA node for {expected_cipher}, got {len(exact_nodes)}"
        )
    object_id = str(exact_nodes[0]["id"])
    card_url = f"{BASE}/info/{object_id}"
    card_raw = fetch(card_url)

    child_params = dict(tree_params)
    child_params["id"] = object_id
    children_url = (
        f"{BASE}/ajax/tree/{search_index}?"
        f"{urllib.parse.urlencode(child_params)}"
    )
    children_raw = fetch(children_url)
    children = json.loads(children_raw)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    outputs = {
        "search.html": search_raw,
        "tree.json": tree_raw,
        "card.html": card_raw,
        "children.json": children_raw,
    }
    for name, raw in outputs.items():
        (args.output_dir / name).write_bytes(raw)

    summary = strip_markup(exact_nodes[0]["text"])
    manifest = {
        "access_date": datetime.date.today().isoformat(),
        "anonymous": True,
        "expected_cipher": expected_cipher,
        "object_id": object_id,
        "summary": summary,
        "search_url": search_url,
        "tree_url": tree_url,
        "card_url": card_url,
        "children_url": children_url,
        "public_child_count": len(children),
        "files": {
            name: {"size": len(raw), "sha256": digest(raw)}
            for name, raw in outputs.items()
        },
        "boundary": (
            "Captured only the anonymous RGIA search, AJAX tree, and public "
            "catalogue card. An empty children response is evidence that the "
            "public card exposes no child records in this tree, not proof that "
            "the archival file or all possible copies are absent."
        ),
    }
    (args.output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(manifest, ensure_ascii=False))


if __name__ == "__main__":
    main()
