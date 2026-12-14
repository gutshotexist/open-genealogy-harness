#!/usr/bin/env python3
"""Check catalog URLs with curl and update JSON/CSV link metadata."""

from __future__ import annotations

import csv
import json
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
JSON_PATH = ROOT / "data" / "sources.json"
CSV_PATH = ROOT / "data" / "sources.csv"
CHECKED_AT = date.today().isoformat()


def classify(code: int, return_code: int, override: str | None) -> str:
    if override:
        return override
    if return_code != 0 or code == 0:
        return "unreachable"
    if code in {401, 403, 429}:
        return "restricted"
    if code in {404, 410}:
        return "not_found"
    if 200 <= code < 400:
        return "active"
    if code >= 500:
        return "server_error"
    return "unexpected"


def check(source: dict[str, Any]) -> dict[str, Any]:
    url = source.get("current_url")
    override = source.get("state_override")
    if not url:
        source["link_state"] = classify(0, 0, override)
        source["http_code"] = None
        source["checked_at"] = CHECKED_AT
        return source

    command = [
        "curl",
        "-k",
        "-L",
        "-A",
        "Mozilla/5.0",
        "--connect-timeout",
        "7",
        "--max-time",
        "20",
        "-sS",
        "-o",
        "/dev/null",
        "-w",
        "%{http_code}\t%{url_effective}",
        str(url),
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    code_text, _, effective_url = result.stdout.strip().partition("\t")
    code = int(code_text) if code_text.isdigit() else 0

    source["link_state"] = classify(code, result.returncode, override)
    source["http_code"] = code or None
    source["checked_at"] = CHECKED_AT
    source["effective_url"] = effective_url or str(url)
    if result.returncode != 0:
        source["check_error"] = result.stderr.strip()
    else:
        source.pop("check_error", None)
    return source


def write_csv(sources: list[dict[str, Any]]) -> None:
    fields = [
        "id",
        "name",
        "category",
        "description",
        "origin",
        "connector",
        "original_url",
        "current_url",
        "effective_url",
        "link_state",
        "http_code",
        "checked_at",
        "replacement_note",
        "check_error",
    ]
    with CSV_PATH.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(sources)


def main() -> None:
    payload = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    sources = payload["sources"]
    with ThreadPoolExecutor(max_workers=12) as executor:
        checked = list(executor.map(check, sources))

    payload["sources"] = checked
    payload["checked_at"] = CHECKED_AT
    payload["link_state_counts"] = dict(
        sorted(Counter(item["link_state"] for item in checked).items())
    )
    JSON_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_csv(checked)

    print(json.dumps(payload["link_state_counts"], ensure_ascii=False))


if __name__ == "__main__":
    main()
