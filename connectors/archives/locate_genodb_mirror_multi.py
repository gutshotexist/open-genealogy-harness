#!/usr/bin/env python3
"""Locate FamilySearch-frame mirrors for Chernihiv and Belarus indexes.

The mirror is a discovery/provenance route, not evidence of record content.
Every hit still requires visual verification, archival call number and checksum.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from typing import Any, Iterable

COMMIT = "3b45288b13592e4333a6f28e92b70813523d06bf"
CONFIGS = {
    "chernigov": {
        "index_url": f"https://raw.githubusercontent.com/Kudinov1982/fsviewer/{COMMIT}/genodb_structure_chernigov_optimized.json.gz",
        "storage_url": "https://geno-dbase.ru/storage/Russian_Empire_2/Chernigov/",
        "tree_prefix": "Украина, Черниговский архив/",
    },
    "belarus": {
        "index_url": f"https://raw.githubusercontent.com/Kudinov1982/fsviewer/{COMMIT}/genodb_structure_belarus_optimized.json.gz",
        "storage_url": "https://geno-dbase.ru/storage/Russian_Empire_2/Belarus/",
        "tree_prefix": "",
    },
}
JPEG_COMMENT_RE = re.compile(rb"film\s+([0-9]+)\s*,\s*frame\s+([0-9]+)", re.I)


@dataclass(frozen=True)
class Candidate:
    path: str
    file_count: int
    first_file: str | None
    last_file: str | None


@dataclass(frozen=True)
class Probe:
    path: str
    requested_frame: str
    file_name: str
    url: str
    available: bool
    content_type: str | None
    jpeg_magic: bool | None
    comment_film: str | None
    comment_frame: str | None
    expected_dgs: str | None
    dgs_matches: bool | None
    frame_matches: bool | None
    error: str | None


def padded_call_number(fond: int, opis: int, delo: int) -> tuple[str, str]:
    prefix = f"Ф. {fond:04d}, о. {opis:04d}"
    return prefix, f"{prefix}, д. {delo:04d}"


def load_tree(
    index: str = "chernigov", url: str | None = None, timeout: float = 30
) -> dict[str, Any]:
    config = CONFIGS[index]
    request = urllib.request.Request(
        url or config["index_url"],
        headers={"User-Agent": "genealogy-evidence-research/1.0"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read()
    document = json.loads(gzip.decompress(payload))
    tree = document.get("tree")
    if not isinstance(tree, dict):
        raise ValueError("mirror index does not contain an object named 'tree'")
    return tree


def _has_call_number(path: str, fond: int, opis: int, delo: int) -> bool:
    prefix, token = padded_call_number(fond, opis, delo)
    return (
        f"/Ф. {fond:04d}/" in f"/{path}/"
        and f"/{prefix}/" in f"/{path}/"
        and token in path
    )


def find_candidates(
    tree: dict[str, Any], *, fond: int, opis: int, delo: int, index: str = "chernigov"
) -> list[Candidate]:
    """Find image-bearing nodes whose path names the requested archival case."""
    candidates: list[Candidate] = []
    for path, node in tree.items():
        if (
            not isinstance(node, dict)
            or not isinstance(node.get("files"), list)
            or not node["files"]
        ):
            continue
        if _has_call_number(path, fond, opis, delo):
            files = node["files"]
            candidates.append(
                Candidate(path, len(files), str(files[0]), str(files[-1]))
            )
    return sorted(candidates, key=lambda item: item.path)


def _case_component_matches(component: str, fond: int, opis: int, delo: int) -> bool:
    """Return whether a case-folder component contains the requested delo."""
    prefix = f"Ф. {fond:04d}, о. {opis:04d}, д. "
    if prefix not in component:
        return False
    numbers = [int(value) for value in re.findall(r"д\.\s*(\d{1,4})", component)]
    if not numbers:
        return False
    if len(numbers) == 1:
        return numbers[0] == delo
    return min(numbers) <= delo <= max(numbers)


def find_belarus_candidates(
    tree: dict[str, Any], *, fond: int, opis: int, delo: int
) -> list[Candidate]:
    """Handle Belarus range folders and image leaves below them.

    Belarus nodes are flat: a case-range folder has ``folders`` and its image
    leaves are separate numeric path entries. Therefore the case range is
    matched against any ancestor component of each image-bearing path.
    """
    matches: list[Candidate] = []
    for path, node in tree.items():
        if (
            not isinstance(node, dict)
            or not isinstance(node.get("files"), list)
            or not node["files"]
        ):
            continue
        components = path.strip("/").split("/")
        if f"Ф. {fond:04d}" not in path or f"о. {opis:04d}" not in path:
            continue
        if not any(
            _case_component_matches(component, fond, opis, delo)
            for component in components
        ):
            continue
        files = node["files"]
        matches.append(Candidate(path, len(files), str(files[0]), str(files[-1])))
    return sorted(matches, key=lambda item: item.path)


def mirror_url(path: str, file_name: str, index: str = "chernigov") -> str:
    relative = path.strip("/")
    if index == "belarus" and relative.startswith("Belarus/"):
        relative = relative[len("Belarus/") :]
    relative += "/" + file_name
    return CONFIGS[index]["storage_url"] + urllib.parse.quote(relative, safe="/")


def normalize_frame(value: str | int) -> str:
    text = str(value).strip()
    if not text.isdigit():
        raise ValueError(f"frame must contain only digits: {value!r}")
    return f"{int(text):04d}"


def normalize_dgs(value: str | int | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text.isdigit():
        raise ValueError(f"DGS must contain only digits: {value!r}")
    return str(int(text))


def parse_jpeg_comment(data: bytes) -> tuple[str | None, str | None]:
    match = JPEG_COMMENT_RE.search(data)
    if match is None:
        return None, None
    return match.group(1).decode("ascii"), match.group(2).decode("ascii")


def read_prefix(
    url: str, *, timeout: float = 30, limit: int = 131072
) -> tuple[bytes, str | None]:
    request = urllib.request.Request(
        url,
        headers={
            "Range": f"bytes=0-{limit - 1}",
            "User-Agent": "genealogy-evidence-research/1.0",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(limit), response.headers.get("Content-Type")


def probe_candidate(
    candidate: Candidate,
    *,
    frame: str,
    expected_dgs: str | None,
    index: str,
    timeout: float = 30,
) -> Probe:
    requested = normalize_frame(frame)
    file_name = f"{requested}.jpg"
    url = mirror_url(candidate.path, file_name, index)
    expected = normalize_dgs(expected_dgs)
    try:
        data, content_type = read_prefix(url, timeout=timeout)
        comment_film, comment_frame = parse_jpeg_comment(data)
        return Probe(
            candidate.path,
            requested,
            file_name,
            url,
            True,
            content_type,
            data[:2] == b"\xff\xd8",
            comment_film,
            comment_frame,
            expected,
            None
            if expected is None or comment_film is None
            else normalize_dgs(comment_film) == expected,
            None
            if comment_frame is None
            else normalize_frame(comment_frame) == requested,
            None,
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return Probe(
            candidate.path,
            requested,
            file_name,
            url,
            False,
            None,
            None,
            None,
            None,
            expected,
            None,
            None,
            str(exc),
        )


def parse_frames(values: Iterable[str]) -> list[str]:
    return [
        normalize_frame(part)
        for value in values
        for part in value.split(",")
        if part.strip()
    ]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Search geno-dbase mirrors for Chernihiv or Belarus cases."
    )
    parser.add_argument("--index", choices=sorted(CONFIGS), required=True)
    parser.add_argument("--fond", type=int, required=True)
    parser.add_argument("--opis", type=int, required=True)
    parser.add_argument("--delo", type=int, required=True)
    parser.add_argument("--frame", action="append", default=[])
    parser.add_argument("--expected-dgs")
    parser.add_argument("--index-url")
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--json", action="store_true", dest="as_json")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        tree = load_tree(args.index, args.index_url, args.timeout)
        candidates = (
            find_belarus_candidates(
                tree, fond=args.fond, opis=args.opis, delo=args.delo
            )
            if args.index == "belarus"
            else find_candidates(
                tree, fond=args.fond, opis=args.opis, delo=args.delo, index=args.index
            )
        )
        frames = parse_frames(args.frame)
        probes = [
            probe_candidate(
                c,
                frame=f,
                expected_dgs=args.expected_dgs,
                index=args.index,
                timeout=args.timeout,
            )
            for c in candidates
            for f in frames
        ]
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    payload = {
        "query": vars(args),
        "candidates": [asdict(c) for c in candidates],
        "probes": [asdict(p) for p in probes],
    }
    if args.as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"Candidates for {args.index} f.{args.fond} o.{args.opis} d.{args.delo}: {len(candidates)}"
        )
        for c in candidates:
            print(f"{c.path} files={c.file_count} range={c.first_file}..{c.last_file}")
        for p in probes:
            print(json.dumps(asdict(p), ensure_ascii=False))
    if not candidates:
        return 1
    if probes and not any(p.available and p.jpeg_magic for p in probes):
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
