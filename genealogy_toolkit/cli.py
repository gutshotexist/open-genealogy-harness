from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import sys
from pathlib import Path
from typing import Any, Iterable

from . import __version__
from .browser import BrowserClient, safe_session_name
from .capsolver import CapSolverClient, solution_clicks
from .db import (
    CONFIDENCE_LEVELS,
    add_document,
    connect,
    database_stats,
    dump_json,
    import_seed,
    initialize,
    record_ocr_page,
    rows_as_dicts,
    search,
    upsert_claim,
    upsert_person,
    upsert_source,
)
from .downloader import DownloadError, download, hash_file, safe_filename
from .htr import DEFAULT_KRAKEN_BINARY, DEFAULT_KRAKEN_MODEL
from .imaging import create_vision_packet, label_region, ordered_clicks
from .inventory import inventory_archive
from .jobs import run_worker
from .ocr import SUPPORTED_EXTENSIONS, ocr_path
from .queue import (
    enqueue_job,
    list_jobs,
    queue_stats,
    retry_jobs,
    set_queue_paused,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "genealogy.sqlite3"
DEFAULT_CACHE = ROOT / "artifacts" / "cache" / "ocr"
DEFAULT_DOWNLOADS = ROOT / "artifacts" / "downloads"
DEFAULT_VISION = ROOT / "artifacts" / "vision"
DEFAULT_BROWSER = ROOT / "artifacts" / "browser"
DEFAULT_SEED = ROOT / "examples" / "demo_seed.json"
OCR_PRESETS = ["print", "handwriting", "table", "captcha"]


def _add_htr_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--htr-engine",
        choices=["local-trocr", "local-crnn", "kraken"],
        default="local-trocr",
        help=(
            "Handwriting engine: local-trocr (NAF cyrillic-large-handwritten, "
            "default), local-crnn (fast fallback) or kraken (Party end to end)"
        ),
    )
    command.add_argument(
        "--htr-threads",
        type=int,
        default=4,
        help="CPU threads for local HTR (default: 4)",
    )
    command.add_argument(
        "--htr-batch-size",
        type=int,
        default=1,
        help=argparse.SUPPRESS,
    )
    command.add_argument(
        "--kraken-model",
        type=Path,
        help=f"Kraken recognition model (default: {DEFAULT_KRAKEN_MODEL})",
    )
    command.add_argument(
        "--kraken-bin",
        type=Path,
        help=f"Kraken executable (default: {DEFAULT_KRAKEN_BINARY})",
    )
    command.add_argument(
        "--htr-layout",
        choices=["auto", "page", "line"],
        default="auto",
        help="Treat input as a page or a pre-cropped line (default: auto)",
    )
    command.set_defaults(
        local_htr_model=None,
        local_htr_python=None,
        transkribus_model_id=0,
        transkribus_max_wait=0,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="genealogy",
        description="Local genealogy evidence, download, OCR and vision toolkit.",
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init", help="Initialize or migrate the SQLite database.")

    seed = subparsers.add_parser(
        "import-seed", help="Idempotently import people, sources and claims from JSON."
    )
    seed.add_argument("path", nargs="?", type=Path, default=DEFAULT_SEED)

    subparsers.add_parser("stats", help="Show database row counts.")

    archive_scan = subparsers.add_parser(
        "archive-scan",
        help="Register every JPG/PDF in one or more archive roots.",
    )
    archive_scan.add_argument("paths", nargs="+", type=Path)
    archive_scan.add_argument(
        "--queue-ocr",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    archive_scan.add_argument("--max-attempts", type=int, default=3)

    subparsers.add_parser("queue-status", help="Show queue counts and pause state.")
    queue_list = subparsers.add_parser("queue-list", help="List queue jobs.")
    queue_list.add_argument("--status")
    queue_list.add_argument("--kind")
    queue_list.add_argument("--limit", type=int, default=100)
    subparsers.add_parser("queue-pause", help="Pause workers between jobs.")
    subparsers.add_parser("queue-resume", help="Resume queued work.")
    queue_retry = subparsers.add_parser(
        "queue-retry", help="Retry one job or every failed/needs-input job."
    )
    queue_retry.add_argument("job_id", nargs="?", type=int)
    queue_work = subparsers.add_parser(
        "queue-work", help="Run a persistent queue worker."
    )
    queue_work.add_argument("--worker-id")
    queue_work.add_argument("--limit", type=int)
    queue_work.add_argument("--poll-seconds", type=float, default=2.0)
    queue_work.add_argument("--once", action="store_true")
    queue_work.add_argument("--drain", action="store_true")
    queue_work.add_argument("--kind", action="append", dest="kinds")

    queue_download = subparsers.add_parser(
        "queue-download",
        help="Enqueue a direct or authenticated-browser download.",
    )
    queue_download.add_argument("url")
    queue_download.add_argument("--source-key", required=True)
    queue_download.add_argument("--title")
    queue_download.add_argument("--filename")
    queue_download.add_argument("--browser-session")
    queue_download.add_argument("--allowed-domains")
    queue_download.add_argument("--expected-sha256")
    queue_download.add_argument("--ocr-preset", default="print")
    queue_download.add_argument(
        "--queue-ocr",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    queue_download.add_argument("--priority", type=int, default=0)
    queue_download.add_argument("--max-attempts", type=int, default=5)

    queue_browser_download = subparsers.add_parser(
        "queue-browser-download",
        help="Enqueue a click download in an authenticated browser session.",
    )
    queue_browser_download.add_argument("session")
    queue_browser_download.add_argument("selector")
    queue_browser_download.add_argument("--source-key", required=True)
    queue_browser_download.add_argument("--filename", required=True)
    queue_browser_download.add_argument("--title")
    queue_browser_download.add_argument("--expected-sha256")
    queue_browser_download.add_argument("--allowed-domains")
    queue_browser_download.add_argument("--ocr-preset", default="print")
    queue_browser_download.add_argument("--priority", type=int, default=0)
    queue_browser_download.add_argument("--max-attempts", type=int, default=5)

    captcha = subparsers.add_parser(
        "captcha-solve",
        help="Solve or enqueue CapSolver token/image/VisionEngine tasks.",
    )
    captcha.add_argument(
        "--mode",
        choices=["recaptcha", "turnstile", "image_text", "vision"],
        required=True,
    )
    captcha.add_argument("--website-url")
    captcha.add_argument("--website-key")
    captcha.add_argument("--version", choices=["v2", "v3"], default="v2")
    captcha.add_argument("--page-action")
    captcha.add_argument("--min-score", type=float, default=0.7)
    captcha.add_argument("--enterprise", action="store_true")
    captcha.add_argument("--image", type=Path)
    captcha.add_argument("--background", type=Path)
    captcha.add_argument("--module")
    captcha.add_argument("--question")
    captcha.add_argument("--browser-session")
    captcha.add_argument("--apply-clicks", action="store_true")
    captcha.add_argument("--offset-x", type=float, default=0)
    captcha.add_argument("--offset-y", type=float, default=0)
    captcha.add_argument("--timeout", type=int, default=120)
    captcha.add_argument("--enqueue", action="store_true")
    captcha.add_argument("--priority", type=int, default=10)

    review_serve = subparsers.add_parser(
        "review-serve",
        help="Serve the local scan/OCR/fact review application.",
    )
    review_serve.add_argument("--host", default="127.0.0.1")
    review_serve.add_argument("--port", type=int, default=8765)

    people = subparsers.add_parser("people", help="List known people.")
    people.add_argument("--query")
    people.add_argument("--limit", type=int, default=100)

    person = subparsers.add_parser("person-add", help="Add or update one person.")
    person.add_argument("--key", required=True)
    person.add_argument("--name", required=True)
    person.add_argument("--surname")
    person.add_argument("--given-name")
    person.add_argument("--patronymic")
    person.add_argument("--birth-from")
    person.add_argument("--birth-to")
    person.add_argument("--death-from")
    person.add_argument("--death-to")
    person.add_argument("--alias", action="append", default=[])
    person.add_argument("--notes")

    show_person = subparsers.add_parser(
        "person-show", help="Show a person and all incoming/outgoing claims."
    )
    show_person.add_argument("key")

    source_list = subparsers.add_parser("sources", help="List registered sources.")
    source_list.add_argument("--query")
    source_list.add_argument("--limit", type=int, default=100)

    source = subparsers.add_parser("source-add", help="Add or update one source.")
    source.add_argument("--key", required=True)
    source.add_argument("--title", required=True)
    source.add_argument("--type", default="unknown")
    source.add_argument("--url")
    source.add_argument("--archive")
    source.add_argument("--fond")
    source.add_argument("--opis")
    source.add_argument("--delo")
    source.add_argument("--page")
    source.add_argument("--local-path")
    source.add_argument("--sha256")
    source.add_argument("--notes")

    claim = subparsers.add_parser("claim-add", help="Add or update one claim.")
    claim.add_argument("--key", required=True)
    claim.add_argument("--subject-kind", required=True)
    claim.add_argument("--subject-key", required=True)
    claim.add_argument("--predicate", required=True)
    claim.add_argument("--object-kind")
    claim.add_argument("--object-key")
    claim.add_argument("--value")
    claim.add_argument(
        "--confidence", choices=sorted(CONFIDENCE_LEVELS), required=True
    )
    claim.add_argument("--score", type=float)
    claim.add_argument("--rationale")
    claim.add_argument("--source", action="append", default=[])
    claim.add_argument("--locator")

    claims = subparsers.add_parser("claims", help="List claims.")
    claims.add_argument("--subject")
    claims.add_argument("--confidence", choices=sorted(CONFIDENCE_LEVELS))
    claims.add_argument("--limit", type=int, default=200)

    fetch = subparsers.add_parser(
        "fetch", help="Download a source, verify SHA-256 and register the document."
    )
    fetch.add_argument("url")
    fetch.add_argument("--source-key", required=True)
    fetch.add_argument("--title")
    fetch.add_argument("--source-type", default="web")
    fetch.add_argument("--output-dir", type=Path, default=DEFAULT_DOWNLOADS)
    fetch.add_argument("--expected-sha256")
    fetch.add_argument("--timeout", type=int, default=60)
    fetch.add_argument("--insecure", action="store_true")
    fetch.add_argument("--ocr", action="store_true")
    fetch.add_argument("--language", default="rus")
    fetch.add_argument("--preset", choices=OCR_PRESETS, default="print")
    fetch.add_argument("--pages")
    fetch.add_argument(
        "--ensemble", action=argparse.BooleanOptionalAction, default=None
    )
    _add_htr_options(fetch)

    ingest = subparsers.add_parser(
        "ingest", help="Register and optionally OCR local files."
    )
    ingest.add_argument("path", type=Path)
    ingest.add_argument("--source-key")
    ingest.add_argument("--title")
    ingest.add_argument("--recursive", action="store_true")
    ingest.add_argument("--ocr", action="store_true")
    ingest.add_argument("--language", default="rus")
    ingest.add_argument("--preset", choices=OCR_PRESETS, default="print")
    ingest.add_argument("--pages")
    ingest.add_argument("--force", action="store_true")
    ingest.add_argument("--psm", type=int)
    ingest.add_argument(
        "--ensemble", action=argparse.BooleanOptionalAction, default=None
    )
    ingest.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE)
    ingest.add_argument(
        "--extensions",
        help="Comma-separated extensions, for example: .md,.txt,.jpg",
    )
    ingest.add_argument("--max-files", type=int)
    _add_htr_options(ingest)

    analyze = subparsers.add_parser(
        "ocr-analyze",
        help="Run document layout analysis and multi-pass OCR without ingestion.",
    )
    analyze.add_argument("path", type=Path)
    analyze.add_argument("--language", default="rus")
    analyze.add_argument(
        "--preset", choices=["print", "handwriting", "table"], default="handwriting"
    )
    analyze.add_argument("--pages")
    analyze.add_argument("--force", action="store_true")
    analyze.add_argument("--psm", type=int)
    analyze.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE)
    analyze.add_argument(
        "--ensemble", action=argparse.BooleanOptionalAction, default=True
    )
    _add_htr_options(analyze)

    find = subparsers.add_parser("search", help="Full-text search all indexed entities.")
    find.add_argument("query", nargs="+")
    find.add_argument("--limit", type=int, default=25)

    vision = subparsers.add_parser(
        "vision-packet",
        help="Prepare image variants and a reproducible region manifest.",
    )
    vision.add_argument("image", type=Path)
    vision.add_argument(
        "--kind", choices=["print", "handwriting", "captcha"], required=True
    )
    vision.add_argument("--output-dir", type=Path)
    vision.add_argument(
        "--crop", help="Crop as x,y,width,height in source-image coordinates."
    )
    vision.add_argument("--rotate", type=float, default=0.0)
    vision.add_argument("--segment", action=argparse.BooleanOptionalAction, default=None)

    label = subparsers.add_parser(
        "vision-label", help="Attach a label/order to one detected region."
    )
    label.add_argument("manifest", type=Path)
    label.add_argument("region_id")
    label.add_argument("--label")
    label.add_argument("--order", type=int)
    label.add_argument("--confidence", type=float)

    clicks = subparsers.add_parser(
        "vision-clicks", help="Emit click centers sorted by assigned order."
    )
    clicks.add_argument("manifest", type=Path)

    browser_open = subparsers.add_parser(
        "browser-open",
        help="Open a URL in an isolated persistent browser profile.",
    )
    browser_open.add_argument("session")
    browser_open.add_argument("url")
    browser_open.add_argument("--headed", action="store_true")
    browser_open.add_argument("--state", type=Path)
    browser_open.add_argument("--allowed-domains")
    browser_open.add_argument("--no-snapshot", action="store_true")

    browser_snapshot = subparsers.add_parser(
        "browser-snapshot", help="Snapshot the current page of a browser session."
    )
    browser_snapshot.add_argument("session")

    browser_state = subparsers.add_parser(
        "browser-save-state",
        help="Save cookies and web storage with private file permissions.",
    )
    browser_state.add_argument("session")
    browser_state.add_argument("--output", type=Path)

    browser_cookies = subparsers.add_parser(
        "browser-import-cookies",
        help="Import a JSON, cURL or Cookie-header file into a browser session.",
    )
    browser_cookies.add_argument("session")
    browser_cookies.add_argument("file", type=Path)
    browser_cookies.add_argument("--domain")

    browser_download = subparsers.add_parser(
        "browser-download",
        help="Click a download element in the current authenticated browser page.",
    )
    browser_download.add_argument("session")
    browser_download.add_argument("selector")
    browser_download.add_argument("--source-key", required=True)
    browser_download.add_argument("--title")
    browser_download.add_argument("--source-type", default="browser_download")
    browser_download.add_argument("--filename")
    browser_download.add_argument("--expected-sha256")
    browser_download.add_argument(
        "--output-dir", type=Path, default=DEFAULT_BROWSER / "evidence"
    )

    browser_fetch = subparsers.add_parser(
        "browser-fetch",
        help="Download a URL using cookies from an authenticated browser session.",
    )
    browser_fetch.add_argument("session")
    browser_fetch.add_argument("url")
    browser_fetch.add_argument("--source-key", required=True)
    browser_fetch.add_argument("--title")
    browser_fetch.add_argument("--source-type", default="browser_authenticated")
    browser_fetch.add_argument("--filename")
    browser_fetch.add_argument("--expected-sha256")
    browser_fetch.add_argument("--timeout", type=int, default=120)
    browser_fetch.add_argument(
        "--output-dir", type=Path, default=DEFAULT_BROWSER / "evidence"
    )

    browser_close = subparsers.add_parser(
        "browser-close", help="Close one persistent browser session."
    )
    browser_close.add_argument("session")
    return parser


def _parse_crop(value: str | None) -> tuple[int, int, int, int] | None:
    if value is None:
        return None
    parts = [int(part.strip()) for part in value.split(",")]
    if len(parts) != 4 or any(part < 0 for part in parts):
        raise ValueError("--crop must be x,y,width,height with non-negative integers")
    if parts[2] == 0 or parts[3] == 0:
        raise ValueError("Crop width and height must be positive")
    return tuple(parts)  # type: ignore[return-value]


def _connect_and_init(path: Path):
    connection = connect(path)
    initialize(connection)
    return connection


def _print_rows(rows: Iterable[Any]) -> None:
    print(dump_json(rows_as_dicts(rows)))


def _source_key_for_file(path: Path, digest: str) -> str:
    clean_stem = "".join(
        character.lower() if character.isalnum() else "-"
        for character in path.stem
    ).strip("-")
    clean_stem = "-".join(part for part in clean_stem.split("-") if part)
    path_digest = hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:10]
    return f"local-{clean_stem[:40] or 'file'}-{digest[:10]}-{path_digest}"


def _document_key(digest: str, identity: str | None = None) -> str:
    if identity is None:
        return f"doc-{digest[:24]}"
    identity_digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
    return f"doc-{digest[:20]}-{identity_digest}"


def _captcha_payload(args: argparse.Namespace) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "mode": args.mode,
        "timeout": args.timeout,
        "browser_session": args.browser_session,
        "apply_clicks": args.apply_clicks,
        "offset_x": args.offset_x,
        "offset_y": args.offset_y,
    }
    if args.mode in {"recaptcha", "turnstile"}:
        if not args.website_url or not args.website_key:
            raise ValueError(
                f"{args.mode} requires --website-url and --website-key"
            )
        payload.update(
            {
                "website_url": args.website_url,
                "website_key": args.website_key,
            }
        )
    if args.mode == "recaptcha":
        payload.update(
            {
                "version": args.version,
                "page_action": args.page_action,
                "min_score": args.min_score,
                "enterprise": args.enterprise,
            }
        )
    elif args.mode == "image_text":
        if not args.image:
            raise ValueError("image_text requires --image")
        payload.update(
            {
                "image_path": str(args.image.resolve()),
                "module": args.module,
            }
        )
    elif args.mode == "vision":
        if not args.image or not args.module:
            raise ValueError("vision requires --image and --module")
        payload.update(
            {
                "image_path": str(args.image.resolve()),
                "background_path": (
                    str(args.background.resolve()) if args.background else None
                ),
                "module": args.module,
                "question": args.question,
                "website_url": args.website_url,
            }
        )
    return payload


def _solve_captcha_payload(payload: dict[str, Any]) -> dict[str, Any]:
    client = CapSolverClient(timeout=int(payload.get("timeout", 120)))
    mode = payload["mode"]
    if mode == "recaptcha":
        result = client.solve_recaptcha(
            payload["website_url"],
            payload["website_key"],
            version=payload.get("version", "v2"),
            page_action=payload.get("page_action"),
            min_score=float(payload.get("min_score", 0.7)),
            enterprise=bool(payload.get("enterprise", False)),
        )
    elif mode == "turnstile":
        result = client.solve_turnstile(
            payload["website_url"],
            payload["website_key"],
        )
    elif mode == "image_text":
        result = client.solve_image_text(
            payload["image_path"],
            module=payload.get("module"),
        )
    else:
        result = client.solve_vision(
            payload["image_path"],
            module=payload["module"],
            website_url=payload.get("website_url"),
            background_path=payload.get("background_path"),
            question=payload.get("question"),
        )
    solution = result.get("solution") or {}
    clicks = solution_clicks(result)
    applied = None
    if payload.get("browser_session"):
        browser = BrowserClient(payload["browser_session"], DEFAULT_BROWSER)
        token = solution.get("gRecaptchaResponse") or solution.get("token")
        if token:
            applied = {
                "elements_filled": browser.inject_captcha_token(str(token))
            }
        elif clicks and payload.get("apply_clicks"):
            applied = {
                "clicks_applied": browser.click_points(
                    clicks,
                    offset_x=float(payload.get("offset_x", 0)),
                    offset_y=float(payload.get("offset_y", 0)),
                )
            }
    return {
        "task_id": result.get("taskId"),
        "solution": solution,
        "clicks": clicks,
        "applied": applied,
    }


def _candidate_files(
    path: Path,
    recursive: bool,
    extensions: set[str] | None,
    max_files: int | None,
) -> list[Path]:
    if path.is_file():
        candidates = [path]
    elif path.is_dir():
        iterator = path.rglob("*") if recursive else path.glob("*")
        candidates = [candidate for candidate in iterator if candidate.is_file()]
    else:
        raise FileNotFoundError(path)
    allowed = extensions or SUPPORTED_EXTENSIONS
    candidates = [
        candidate
        for candidate in candidates
        if candidate.suffix.lower() in allowed
        and "artifacts/cache/ocr" not in candidate.as_posix()
    ]
    candidates.sort()
    return candidates[:max_files] if max_files else candidates


def _record_ocr(
    connection,
    document_id: int,
    path: Path,
    *,
    cache_dir: Path,
    language: str,
    preset: str,
    pages: str | None,
    force: bool,
    psm: int | None,
    ensemble: bool | None,
    kraken_model: Path | None,
    kraken_binary: Path | None,
    htr_layout: str,
    htr_engine: str,
    local_htr_model: Path | None,
    local_htr_python: Path | None,
    htr_threads: int,
    htr_batch_size: int,
    transkribus_model_id: int,
    transkribus_max_wait: int,
) -> int:
    count = 0
    for result in ocr_path(
        path,
        cache_dir,
        language=language,
        preset=preset,
        pages=pages,
        force=force,
        psm=psm,
        ensemble=ensemble,
        kraken_model=kraken_model,
        kraken_binary=kraken_binary,
        htr_layout=htr_layout,
        htr_engine=htr_engine,
        local_htr_model=local_htr_model,
        local_htr_python=local_htr_python,
        htr_threads=htr_threads,
        htr_batch_size=htr_batch_size,
        transkribus_model_id=transkribus_model_id,
        transkribus_max_wait=transkribus_max_wait,
    ):
        record_ocr_page(
            connection,
            document_id=document_id,
            page_number=result.page_number,
            engine=result.engine,
            language=result.language,
            preset=result.preset,
            text=result.text,
            mean_confidence=result.mean_confidence,
            text_path=str(result.text_path),
            image_path=str(result.image_path) if result.image_path else None,
            metadata_path=(
                str(result.metadata_path) if result.metadata_path else None
            ),
        )
        count += 1
    connection.commit()
    return count


def _ingest_one(
    connection,
    path: Path,
    *,
    source_key: str | None,
    title: str | None,
    run_ocr: bool,
    language: str,
    preset: str,
    pages: str | None,
    force: bool,
    psm: int | None,
    ensemble: bool | None,
    cache_dir: Path,
    kraken_model: Path | None,
    kraken_binary: Path | None,
    htr_layout: str,
    htr_engine: str,
    local_htr_model: Path | None,
    local_htr_python: Path | None,
    htr_threads: int,
    htr_batch_size: int,
    transkribus_model_id: int,
    transkribus_max_wait: int,
) -> dict[str, Any]:
    resolved = path.resolve()
    digest = hash_file(resolved)
    key = source_key or _source_key_for_file(resolved, digest)
    media_type = mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"
    upsert_source(
        connection,
        {
            "key": key,
            "title": title or resolved.name,
            "source_type": "local_file",
            "local_path": str(resolved),
            "sha256": digest,
            "scan_available": True,
        },
    )
    document_id = add_document(
        connection,
        external_key=_document_key(digest, str(resolved)),
        source_key=key,
        local_path=str(resolved),
        media_type=media_type,
        sha256=digest,
        size_bytes=resolved.stat().st_size,
    )
    should_index_native = resolved.suffix.lower() in {
        ".txt",
        ".md",
        ".csv",
        ".json",
        ".xml",
        ".html",
        ".htm",
    }
    ocr_count = 0
    if run_ocr or should_index_native:
        ocr_count = _record_ocr(
            connection,
            document_id,
            resolved,
            cache_dir=cache_dir,
            language=language,
            preset=preset,
            pages=pages,
            force=force,
            psm=psm,
            ensemble=ensemble,
            kraken_model=kraken_model,
            kraken_binary=kraken_binary,
            htr_layout=htr_layout,
            htr_engine=htr_engine,
            local_htr_model=local_htr_model,
            local_htr_python=local_htr_python,
            htr_threads=htr_threads,
            htr_batch_size=htr_batch_size,
            transkribus_model_id=transkribus_model_id,
            transkribus_max_wait=transkribus_max_wait,
        )
    connection.commit()
    return {
        "path": str(resolved),
        "source_key": key,
        "document_id": document_id,
        "sha256": digest,
        "ocr_pages": ocr_count,
    }


def _main(args: argparse.Namespace) -> int:
    if args.command == "init":
        connection = _connect_and_init(args.db)
        print(dump_json({"database": str(args.db.resolve()), **database_stats(connection)}))
        return 0

    connection = _connect_and_init(args.db)

    if args.command == "import-seed":
        payload = json.loads(args.path.read_text(encoding="utf-8"))
        counts = import_seed(connection, payload)
        print(dump_json({"seed": str(args.path.resolve()), **counts}))
        return 0

    if args.command == "stats":
        print(dump_json({"database": str(args.db.resolve()), **database_stats(connection)}))
        return 0

    if args.command == "archive-scan":
        result = inventory_archive(
            connection,
            args.paths,
            queue_ocr=args.queue_ocr,
            max_attempts=args.max_attempts,
        )
        print(dump_json(result.__dict__))
        return 0

    if args.command == "queue-status":
        print(dump_json(queue_stats(connection)))
        return 0

    if args.command == "queue-list":
        print(
            dump_json(
                list_jobs(
                    connection,
                    status=args.status,
                    kind=args.kind,
                    limit=args.limit,
                )
            )
        )
        return 0

    if args.command in {"queue-pause", "queue-resume"}:
        paused = args.command == "queue-pause"
        set_queue_paused(connection, paused)
        connection.commit()
        print(dump_json({"paused": paused}))
        return 0

    if args.command == "queue-retry":
        count = retry_jobs(connection, job_id=args.job_id)
        connection.commit()
        print(dump_json({"retried": count, "job_id": args.job_id}))
        return 0

    if args.command == "queue-work":
        limit = 1 if args.once else args.limit
        result = run_worker(
            connection,
            worker_id=args.worker_id,
            limit=limit,
            poll_seconds=args.poll_seconds,
            stop_when_empty=args.once or args.drain,
            kinds=args.kinds,
        )
        print(dump_json(result))
        return 0

    if args.command == "queue-download":
        job_kind = "browser_fetch" if args.browser_session else "download"
        payload = {
            "url": args.url,
            "source_key": args.source_key,
            "title": args.title,
            "filename": args.filename,
            "expected_sha256": args.expected_sha256,
            "ocr_preset": args.ocr_preset,
            "queue_ocr": args.queue_ocr,
            "allowed_domains": args.allowed_domains,
        }
        if args.browser_session:
            payload["session"] = args.browser_session
        job_id, created = enqueue_job(
            connection,
            job_kind,
            payload,
            priority=args.priority,
            unique_key=(
                f"{job_kind}:{args.source_key}:"
                f"{hashlib.sha256(args.url.encode()).hexdigest()[:20]}"
            ),
            max_attempts=args.max_attempts,
        )
        connection.commit()
        print(dump_json({"job_id": job_id, "created": created}))
        return 0

    if args.command == "queue-browser-download":
        payload = {
            "session": args.session,
            "selector": args.selector,
            "source_key": args.source_key,
            "filename": args.filename,
            "title": args.title,
            "expected_sha256": args.expected_sha256,
            "ocr_preset": args.ocr_preset,
            "queue_ocr": True,
            "allowed_domains": args.allowed_domains,
        }
        job_id, created = enqueue_job(
            connection,
            "browser_download",
            payload,
            priority=args.priority,
            unique_key=(
                f"browser-download:{args.session}:{args.source_key}:"
                f"{hashlib.sha256(args.selector.encode()).hexdigest()[:16]}"
            ),
            max_attempts=args.max_attempts,
        )
        connection.commit()
        print(dump_json({"job_id": job_id, "created": created}))
        return 0

    if args.command == "captcha-solve":
        payload = _captcha_payload(args)
        if args.enqueue:
            job_id, created = enqueue_job(
                connection,
                "captcha",
                payload,
                priority=args.priority,
                max_attempts=3,
            )
            connection.commit()
            print(dump_json({"job_id": job_id, "created": created}))
        else:
            print(dump_json(_solve_captcha_payload(payload)))
        return 0

    if args.command == "review-serve":
        from .server import serve

        serve(args.db, host=args.host, port=args.port)
        return 0

    if args.command == "people":
        sql = "SELECT * FROM people"
        parameters: list[Any] = []
        if args.query:
            sql += " WHERE canonical_name LIKE ?"
            parameters.append(f"%{args.query}%")
        sql += " ORDER BY canonical_name LIMIT ?"
        parameters.append(args.limit)
        _print_rows(connection.execute(sql, parameters))
        return 0

    if args.command == "person-add":
        person_id = upsert_person(
            connection,
            {
                "key": args.key,
                "canonical_name": args.name,
                "surname": args.surname,
                "given_name": args.given_name,
                "patronymic": args.patronymic,
                "birth_from": args.birth_from,
                "birth_to": args.birth_to,
                "death_from": args.death_from,
                "death_to": args.death_to,
                "aliases": args.alias,
                "notes": args.notes,
            },
        )
        connection.commit()
        print(dump_json({"id": person_id, "key": args.key}))
        return 0

    if args.command == "person-show":
        person = connection.execute(
            "SELECT * FROM people WHERE external_key=?", (args.key,)
        ).fetchone()
        if person is None:
            raise ValueError(f"Unknown person key: {args.key}")
        aliases = rows_as_dicts(
            connection.execute(
                """
                SELECT alias, alias_type, language FROM person_aliases
                WHERE person_id=? ORDER BY alias
                """,
                (person["id"],),
            )
        )
        claims = rows_as_dicts(
            connection.execute(
                """
                SELECT * FROM claims
                WHERE (subject_kind='person' AND subject_key=?)
                   OR (object_kind='person' AND object_key=?)
                ORDER BY confidence_score DESC, external_key
                """,
                (args.key, args.key),
            )
        )
        print(dump_json({"person": dict(person), "aliases": aliases, "claims": claims}))
        return 0

    if args.command == "sources":
        sql = "SELECT * FROM sources"
        parameters = []
        if args.query:
            sql += " WHERE title LIKE ? OR archive LIKE ?"
            parameters.extend([f"%{args.query}%", f"%{args.query}%"])
        sql += " ORDER BY title LIMIT ?"
        parameters.append(args.limit)
        _print_rows(connection.execute(sql, parameters))
        return 0

    if args.command == "source-add":
        source_id = upsert_source(
            connection,
            {
                "key": args.key,
                "title": args.title,
                "source_type": args.type,
                "url": args.url,
                "archive": args.archive,
                "fond": args.fond,
                "opis": args.opis,
                "delo": args.delo,
                "page_locator": args.page,
                "local_path": args.local_path,
                "sha256": args.sha256,
                "notes": args.notes,
            },
        )
        connection.commit()
        print(dump_json({"id": source_id, "key": args.key}))
        return 0

    if args.command == "claim-add":
        links = [
            {"key": key, "locator": args.locator or ""} for key in args.source
        ]
        claim_id = upsert_claim(
            connection,
            {
                "key": args.key,
                "subject_kind": args.subject_kind,
                "subject_key": args.subject_key,
                "predicate": args.predicate,
                "object_kind": args.object_kind,
                "object_key": args.object_key,
                "value": args.value,
                "confidence": args.confidence,
                "confidence_score": args.score,
                "rationale": args.rationale,
                "sources": links,
            },
        )
        connection.commit()
        print(dump_json({"id": claim_id, "key": args.key}))
        return 0

    if args.command == "claims":
        clauses = []
        parameters = []
        if args.subject:
            clauses.append("subject_key=?")
            parameters.append(args.subject)
        if args.confidence:
            clauses.append("confidence=?")
            parameters.append(args.confidence)
        sql = "SELECT * FROM claims"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY confidence_score DESC, external_key LIMIT ?"
        parameters.append(args.limit)
        _print_rows(connection.execute(sql, parameters))
        return 0

    if args.command == "fetch":
        upsert_source(
            connection,
            {
                "key": args.source_key,
                "title": args.title or args.source_key,
                "source_type": args.source_type,
                "url": args.url,
                "access_status": "pending",
            },
        )
        connection.commit()
        result = download(
            args.url,
            args.output_dir,
            args.source_key,
            timeout=args.timeout,
            insecure=args.insecure,
            expected_sha256=args.expected_sha256,
        )
        upsert_source(
            connection,
            {
                "key": args.source_key,
                "title": args.title or args.source_key,
                "source_type": args.source_type,
                "url": args.url,
                "local_path": str(result.path),
                "sha256": result.sha256,
                "access_status": "downloaded",
                "scan_available": True,
            },
        )
        document_id = add_document(
            connection,
            external_key=_document_key(result.sha256),
            source_key=args.source_key,
            local_path=str(result.path),
            original_url=result.original_url,
            effective_url=result.effective_url,
            media_type=result.media_type,
            sha256=result.sha256,
            size_bytes=result.size_bytes,
            fetched_at=result.fetched_at,
        )
        connection.commit()
        ocr_count = 0
        if args.ocr:
            ocr_count = _record_ocr(
                connection,
                document_id,
                result.path,
                cache_dir=DEFAULT_CACHE,
                language=args.language,
                preset=args.preset,
                pages=args.pages,
                force=False,
                psm=None,
                ensemble=args.ensemble,
                kraken_model=args.kraken_model,
                kraken_binary=args.kraken_bin,
                htr_layout=args.htr_layout,
                htr_engine=args.htr_engine,
                local_htr_model=args.local_htr_model,
                local_htr_python=args.local_htr_python,
                htr_threads=args.htr_threads,
                htr_batch_size=args.htr_batch_size,
                transkribus_model_id=args.transkribus_model_id,
                transkribus_max_wait=args.transkribus_max_wait,
            )
        print(
            dump_json(
                {
                    **result.__dict__,
                    "path": str(result.path),
                    "document_id": document_id,
                    "ocr_pages": ocr_count,
                }
            )
        )
        return 0

    if args.command == "ingest":
        extensions = None
        if args.extensions:
            extensions = {
                extension.strip().lower()
                if extension.strip().startswith(".")
                else f".{extension.strip().lower()}"
                for extension in args.extensions.split(",")
                if extension.strip()
            }
        candidates = _candidate_files(
            args.path, args.recursive, extensions, args.max_files
        )
        if args.source_key and len(candidates) != 1:
            raise ValueError("--source-key can only be used when ingesting one file")
        results = []
        failures = []
        for candidate in candidates:
            try:
                results.append(
                    _ingest_one(
                        connection,
                        candidate,
                        source_key=args.source_key,
                        title=args.title,
                        run_ocr=args.ocr,
                        language=args.language,
                        preset=args.preset,
                        pages=args.pages,
                        force=args.force,
                        psm=args.psm,
                        ensemble=args.ensemble,
                        cache_dir=args.cache_dir,
                        kraken_model=args.kraken_model,
                        kraken_binary=args.kraken_bin,
                        htr_layout=args.htr_layout,
                        htr_engine=args.htr_engine,
                        local_htr_model=args.local_htr_model,
                        local_htr_python=args.local_htr_python,
                        htr_threads=args.htr_threads,
                        htr_batch_size=args.htr_batch_size,
                        transkribus_model_id=args.transkribus_model_id,
                        transkribus_max_wait=args.transkribus_max_wait,
                    )
                )
            except Exception as error:  # continue bulk ingestion and report every failure
                failures.append({"path": str(candidate), "error": str(error)})
        print(
            dump_json(
                {
                    "candidate_count": len(candidates),
                    "ingested_count": len(results),
                    "failure_count": len(failures),
                    "results": results,
                    "failures": failures,
                }
            )
        )
        return 1 if failures else 0

    if args.command == "ocr-analyze":
        results = ocr_path(
            args.path,
            args.cache_dir,
            language=args.language,
            preset=args.preset,
            pages=args.pages,
            force=args.force,
            psm=args.psm,
            ensemble=args.ensemble,
            kraken_model=args.kraken_model,
            kraken_binary=args.kraken_bin,
            htr_layout=args.htr_layout,
            htr_engine=args.htr_engine,
            local_htr_model=args.local_htr_model,
            local_htr_python=args.local_htr_python,
            htr_threads=args.htr_threads,
            htr_batch_size=args.htr_batch_size,
            transkribus_model_id=args.transkribus_model_id,
            transkribus_max_wait=args.transkribus_max_wait,
        )
        print(
            dump_json(
                [
                    {
                        "page_number": result.page_number,
                        "engine": result.engine,
                        "language": result.language,
                        "preset": result.preset,
                        "mean_confidence": result.mean_confidence,
                        "text_path": str(result.text_path),
                        "image_path": (
                            str(result.image_path) if result.image_path else None
                        ),
                        "metadata_path": (
                            str(result.metadata_path)
                            if result.metadata_path
                            else None
                        ),
                        "text_preview": result.text[:1000],
                    }
                    for result in results
                ]
            )
        )
        return 0

    if args.command == "search":
        print(dump_json(search(connection, " ".join(args.query), args.limit)))
        return 0

    if args.command == "vision-packet":
        output = args.output_dir or DEFAULT_VISION / args.image.stem
        manifest = create_vision_packet(
            args.image,
            output,
            kind=args.kind,
            crop=_parse_crop(args.crop),
            rotate=args.rotate,
            segment=args.segment,
        )
        print(dump_json({"manifest": str(manifest)}))
        return 0

    if args.command == "vision-label":
        if args.label is None and args.order is None and args.confidence is None:
            raise ValueError("Provide --label, --order or --confidence")
        region = label_region(
            args.manifest,
            args.region_id,
            label=args.label,
            order=args.order,
            confidence=args.confidence,
        )
        print(dump_json(region))
        return 0

    if args.command == "vision-clicks":
        print(dump_json(ordered_clicks(args.manifest)))
        return 0

    if args.command == "browser-open":
        client = BrowserClient(
            args.session,
            DEFAULT_BROWSER,
            allowed_domains=args.allowed_domains,
        )
        page = client.open(
            args.url,
            headed=args.headed,
            state_path=args.state,
            snapshot=not args.no_snapshot,
        )
        print(
            dump_json(
                {
                    "session": page.session,
                    "profile_path": str(page.profile_path),
                    "url": page.url,
                    "snapshot": page.snapshot,
                }
            )
        )
        return 0

    if args.command == "browser-snapshot":
        client = BrowserClient(args.session, DEFAULT_BROWSER)
        print(
            dump_json(
                {
                    "session": client.session,
                    "url": client.current_url(),
                    "snapshot": client.snapshot(),
                }
            )
        )
        return 0

    if args.command == "browser-save-state":
        client = BrowserClient(args.session, DEFAULT_BROWSER)
        state_path = client.save_state(args.output)
        print(
            dump_json(
                {
                    "session": client.session,
                    "state_path": str(state_path),
                    "mode": oct(state_path.stat().st_mode & 0o777),
                }
            )
        )
        return 0

    if args.command == "browser-import-cookies":
        client = BrowserClient(args.session, DEFAULT_BROWSER)
        client.import_cookies(args.file, domain=args.domain)
        print(
            dump_json(
                {
                    "session": client.session,
                    "cookie_file": str(args.file.resolve()),
                    "imported": True,
                }
            )
        )
        return 0

    if args.command == "browser-download":
        client = BrowserClient(args.session, DEFAULT_BROWSER)
        filename = safe_filename(
            f"https://local.invalid/{args.filename or f'{args.source_key}.bin'}",
            args.source_key,
        )
        destination = args.output_dir / safe_session_name(args.source_key) / filename
        result = client.download(
            args.selector,
            destination,
            expected_sha256=args.expected_sha256,
        )
        upsert_source(
            connection,
            {
                "key": args.source_key,
                "title": args.title or args.source_key,
                "source_type": args.source_type,
                "url": result.page_url,
                "local_path": str(result.path),
                "sha256": result.sha256,
                "access_status": "browser_downloaded",
                "scan_available": True,
            },
        )
        document_id = add_document(
            connection,
            external_key=_document_key(
                result.sha256, f"browser:{args.source_key}:{result.path}"
            ),
            source_key=args.source_key,
            original_url=result.page_url,
            effective_url=result.page_url,
            local_path=str(result.path),
            media_type=result.media_type,
            sha256=result.sha256,
            size_bytes=result.size_bytes,
            fetched_at=result.fetched_at,
        )
        connection.commit()
        print(
            dump_json(
                {
                    "session": result.session,
                    "path": str(result.path),
                    "page_url": result.page_url,
                    "media_type": result.media_type,
                    "sha256": result.sha256,
                    "size_bytes": result.size_bytes,
                    "fetched_at": result.fetched_at,
                    "document_id": document_id,
                }
            )
        )
        return 0

    if args.command == "browser-fetch":
        client = BrowserClient(args.session, DEFAULT_BROWSER)
        result = client.fetch(
            args.url,
            args.output_dir,
            args.source_key,
            filename=args.filename,
            expected_sha256=args.expected_sha256,
            timeout=args.timeout,
        )
        upsert_source(
            connection,
            {
                "key": args.source_key,
                "title": args.title or args.source_key,
                "source_type": args.source_type,
                "url": args.url,
                "local_path": str(result.path),
                "sha256": result.sha256,
                "access_status": "browser_authenticated_downloaded",
                "scan_available": True,
            },
        )
        document_id = add_document(
            connection,
            external_key=_document_key(
                result.sha256, f"browser-fetch:{args.source_key}:{result.path}"
            ),
            source_key=args.source_key,
            original_url=args.url,
            effective_url=args.url,
            local_path=str(result.path),
            media_type=result.media_type,
            sha256=result.sha256,
            size_bytes=result.size_bytes,
            fetched_at=result.fetched_at,
        )
        connection.commit()
        print(
            dump_json(
                {
                    "session": result.session,
                    "path": str(result.path),
                    "page_url": result.page_url,
                    "resource_url": args.url,
                    "media_type": result.media_type,
                    "sha256": result.sha256,
                    "size_bytes": result.size_bytes,
                    "fetched_at": result.fetched_at,
                    "document_id": document_id,
                }
            )
        )
        return 0

    if args.command == "browser-close":
        client = BrowserClient(args.session, DEFAULT_BROWSER)
        client.close()
        print(dump_json({"session": client.session, "closed": True}))
        return 0

    raise RuntimeError(f"Unhandled command: {args.command}")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        return _main(args)
    except (ValueError, FileNotFoundError, DownloadError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
