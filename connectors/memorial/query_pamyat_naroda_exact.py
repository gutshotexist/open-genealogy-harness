#!/usr/bin/env python3
"""Download a public Pamyat Naroda search and retain exact-name matches.

The portal deliberately returns fuzzy matches.  This helper opens the public
results page with Camoufox, replays its own JSON request in the same ephemeral
browser context, saves every result page, and then applies a literal normalized
name filter.  Cookies and request headers are neither printed nor retained.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlencode

from camoufox import DefaultAddons
from camoufox.sync_api import Camoufox

API_PATH = "/entrypoint/api/"


def normalized(value: object) -> str:
    return re.sub(r"[^а-яё]", "", str(value).lower().replace("ѣ", "е"))


def values(value: object) -> list[object]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def exact_in(value: object, expected: set[str]) -> bool:
    return any(normalized(item) in expected for item in values(value))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--surname", required=True)
    parser.add_argument("--first", required=True)
    parser.add_argument("--patronymic", required=True)
    parser.add_argument("--expected-first", action="append", default=[])
    parser.add_argument("--expected-patronymic", action="append", default=[])
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--page-size", type=int, default=100)
    args = parser.parse_args()

    expected_surname = {normalized(args.surname)}
    expected_first = {
        normalized(item) for item in (args.expected_first or [args.first])
    }
    expected_patronymic = {
        normalized(item)
        for item in (args.expected_patronymic or [args.patronymic])
    }

    args.output.mkdir(parents=True, exist_ok=True)
    pages_dir = args.output / "pages"
    pages_dir.mkdir(exist_ok=True)
    public_query = {
        "last_name": args.surname,
        "first_name": args.first,
        "middle_name": args.patronymic,
    }
    url = "https://pamyat-naroda.ru/heroes/?" + urlencode(public_query)

    with Camoufox(
        headless=True,
        humanize=False,
        exclude_addons=list(DefaultAddons),
    ) as browser:
        context = browser.new_context(
            locale="ru-RU", viewport={"width": 1280, "height": 900}
        )
        page = context.new_page()
        page.set_default_timeout(120_000)
        with page.expect_response(
            lambda response: API_PATH in response.url
            and response.request.method == "POST",
            timeout=120_000,
        ) as response_info:
            page.goto(url, wait_until="domcontentloaded", timeout=120_000)

        initial = response_info.value
        request_headers = initial.request.all_headers()
        csrf = request_headers.get("x-csrf-token")
        if not csrf:
            raise RuntimeError("The public search request did not contain a CSRF token")
        payload = json.loads(initial.request.post_data or "{}")
        payload["parameters"]["size"] = args.page_size

        all_records: list[dict[str, object]] = []
        metadata: dict[str, object] | None = None
        page_number = 1
        while True:
            payload["parameters"]["page"] = page_number
            result = page.evaluate(
                """async ({payload, csrf}) => {
                    const response = await fetch('/entrypoint/api/', {
                        method: 'POST',
                        credentials: 'same-origin',
                        headers: {
                            'accept': 'application/json',
                            'content-type': 'application/json',
                            'x-csrf-token': csrf
                        },
                        body: JSON.stringify(payload)
                    });
                    return {status: response.status, text: await response.text()};
                }""",
                {"payload": payload, "csrf": csrf},
            )
            if result["status"] != 200:
                raise RuntimeError(
                    f"Pamyat Naroda page {page_number} returned {result['status']}"
                )
            body = json.loads(result["text"])
            if body.get("status") != "success":
                raise RuntimeError(f"Unexpected API response on page {page_number}")
            (pages_dir / f"page-{page_number:03d}.json").write_text(
                json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            metadata = body.get("metadata") or {}
            records = body.get("data") or []
            all_records.extend(records)
            max_page = int(metadata.get("max_page") or 1)
            print(
                f"page {page_number}/{max_page}: {len(records)} records",
                flush=True,
            )
            if page_number >= max_page:
                break
            page_number += 1
        context.close()

    matches = []
    for record in all_records:
        source = record.get("_source") or {}
        if not isinstance(source, dict):
            continue
        if (
            exact_in(source.get("last_name"), expected_surname)
            and exact_in(source.get("first_name"), expected_first)
            and exact_in(source.get("middle_name"), expected_patronymic)
        ):
            matches.append(record)

    exact_ids = [str(record.get("_id")) for record in matches]
    summary = {
        "source": "https://pamyat-naroda.ru/heroes/",
        "public_query": public_query,
        "reported_total": (metadata or {}).get("total"),
        "downloaded_records": len(all_records),
        "exact_filter": {
            "surname": sorted(expected_surname),
            "first": sorted(expected_first),
            "patronymic": sorted(expected_patronymic),
        },
        "exact_match_count": len(matches),
        "exact_match_ids": exact_ids,
    }
    (args.output / "exact-matches.json").write_text(
        json.dumps(matches, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
