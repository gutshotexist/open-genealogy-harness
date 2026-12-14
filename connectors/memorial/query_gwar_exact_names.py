#!/usr/bin/env python3
"""Query the public Gwar hero index and retain exact name matches.

The portal intentionally returns fuzzy matches.  This helper saves the complete
server response but separately counts records whose surname, given name, and
patronymic literally match the requested values after case/ё normalization.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import ssl
import time
import urllib.request
from datetime import date
from pathlib import Path

ENDPOINT = "https://gwar.mil.ru/gt_data/?builder=Heroes"
ENTITIES = [
    "chelovek_donesenie",
    "chelovek_gospital",
    "chelovek_zahoronenie",
    "chelovek_plen",
    "chelovek_nagrazhdenie",
    "chelovek_predstavlenie",
    "chelovek_nagradnaya_kartochka",
    "commander",
    "person",
    "chelovek_posluzhnoi_spisok",
    "chelovek_uchetnaya_kartochka",
]


def norm(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "").replace("ё", "е").casefold()).strip()


def exact(source: dict[str, object], surname: str, given: str, patronymic: str) -> bool:
    return (
        norm(source.get("last_name")) == norm(surname)
        and norm(source.get("first_name")) == norm(given)
        and norm(source.get("middle_name")) == norm(patronymic)
    )


def parse_person(value: str) -> tuple[str, str, str]:
    parts = [part.strip() for part in value.split("|")]
    if len(parts) != 3 or not all(parts):
        raise argparse.ArgumentTypeError("use SURNAME|GIVEN|PATRONYMIC")
    return parts[0], parts[1], parts[2]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--person", action="append", type=parse_person, required=True)
    parser.add_argument("--delay", type=float, default=0.4)
    parser.add_argument("--size", type=int, default=100)
    parser.add_argument(
        "--insecure-tls",
        action="store_true",
        help="Read the public endpoint despite its currently incomplete TLS chain; recorded in the manifest.",
    )
    args = parser.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, object] = {
        "access_date": date.today().isoformat(),
        "endpoint": ENDPOINT,
        "matching_rule": "literal surname+given+patronymic after casefold and ё→е",
        "tls_verification": not args.insecure_tls,
        "queries": [],
    }

    for ordinal, (surname, given, patronymic) in enumerate(args.person, 1):
        query_fields = {
            "ids": "",
            "last_name": surname,
            "first_name": given,
            "middle_name": patronymic,
            "birth_place": "",
            "birth_place_gubernia": "",
            "birth_place_uezd": "",
            "birth_place_volost": "",
            "location": "",
            "birth_date": "",
            "rank": "",
            "data_vibitiya": "",
            "event_name": "",
            "event_id": "",
            "military_unit_name": "",
            "event_place": "",
            "lazaret_name": "",
            "camp_name": "",
            "date_death": "",
            "award_name": "",
            "nomer_dokumenta": "",
            "data_dokumenta": "",
            "data_i_mesto_priziva": "",
            "archive_short": "",
            "nomer_fonda": "",
            "nomer_opisi": "",
            "nomer_dela": "",
            "date_birth": "",
            "data_vibitiya_end": "",
        }
        payload = {
            "indices": ["gwar"],
            "entities": ENTITIES,
            "queryFields": query_fields,
            "filterFields": {},
            "from": 0,
            "size": args.size,
            "builderType": "Heroes",
        }
        body = json.dumps(payload, ensure_ascii=False).encode()
        request = urllib.request.Request(
            ENDPOINT,
            data=body,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 genealogy-research/1.0",
                "Referer": "https://gwar.mil.ru/heroes/",
            },
        )
        context = ssl._create_unverified_context() if args.insecure_tls else None
        with urllib.request.urlopen(request, timeout=60, context=context) as response:
            raw = response.read()
            status = response.status
        data = json.loads(raw)
        digest = hashlib.sha256("|".join((surname, given, patronymic)).encode()).hexdigest()[:12]
        filename = f"{ordinal:02d}-{digest}.json"
        (args.out / filename).write_bytes(raw)

        hits = data.get("hits", {}).get("hits", [])
        strict = [hit for hit in hits if exact(hit.get("_source", {}), surname, given, patronymic)]
        item = {
            "person": {"surname": surname, "given": given, "patronymic": patronymic},
            "file": filename,
            "http_status": status,
            "server_total": data.get("hits", {}).get("total"),
            "returned": len(hits),
            "strict_match_ids": [hit.get("_id") for hit in strict],
            "strict_matches": len(strict),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        manifest["queries"].append(item)
        print(
            f"{surname} {given} {patronymic}: server={item['server_total']} "
            f"returned={len(hits)} strict={len(strict)}"
        )
        for hit in strict:
            source = hit.get("_source", {})
            print(
                "  ",
                hit.get("_id"),
                source.get("birth_place_gubernia"),
                source.get("birth_place_uezd"),
                source.get("birth_place_volost"),
                source.get("birth_place"),
            )
        time.sleep(args.delay)

    manifest_raw = json.dumps(manifest, ensure_ascii=False, indent=2).encode()
    (args.out / "manifest.json").write_bytes(manifest_raw + b"\n")


if __name__ == "__main__":
    main()
