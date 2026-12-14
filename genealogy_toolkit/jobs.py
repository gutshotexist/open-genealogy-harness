from __future__ import annotations

import hashlib
import os
import socket
import sqlite3
import time
from pathlib import Path
from typing import Any

from .browser import BrowserClient
from .capsolver import (
    CapSolverClient,
    CapSolverNeedsInput,
    solution_clicks,
)
from .db import add_document, record_ocr_page, upsert_source
from .downloader import download
from .ocr import ocr_path
from .queue import (
    Job,
    claim_next_job,
    complete_job,
    enqueue_job,
    fail_job,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE = ROOT / "artifacts" / "cache" / "ocr"
DEFAULT_DOWNLOADS = ROOT / "artifacts" / "downloads"
DEFAULT_BROWSER = ROOT / "artifacts" / "browser"


class JobNeedsInput(RuntimeError):
    pass


def _download_document_key(path: Path, digest: str) -> str:
    identity = hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:16]
    return f"download-{digest[:20]}-{identity}"


def _register_download(
    connection: sqlite3.Connection,
    *,
    path: Path,
    source_key: str,
    title: str,
    source_type: str,
    url: str | None,
    original_url: str | None,
    effective_url: str | None,
    fetched_at: str | None,
    media_type: str | None,
    sha256: str,
    size_bytes: int,
    queue_ocr: bool,
    ocr_preset: str,
) -> dict[str, Any]:
    upsert_source(
        connection,
        {
            "key": source_key,
            "title": title,
            "source_type": source_type,
            "url": url,
            "local_path": str(path),
            "sha256": sha256,
            "access_status": "downloaded",
            "scan_available": True,
        },
    )
    document_id = add_document(
        connection,
        external_key=_download_document_key(path, sha256),
        source_key=source_key,
        local_path=str(path),
        original_url=original_url,
        effective_url=effective_url,
        media_type=media_type,
        sha256=sha256,
        size_bytes=size_bytes,
        fetched_at=fetched_at,
    )
    queued_job_id = None
    if queue_ocr:
        queued_job_id, _ = enqueue_job(
            connection,
            "ocr",
            {
                "document_id": document_id,
                "path": str(path),
                "preset": ocr_preset,
                "language": "rus",
                "pages": None,
                "htr_engine": "local-trocr",
            },
            unique_key=f"ocr:download:{document_id}:{sha256[:20]}:{ocr_preset}",
        )
    return {
        "document_id": document_id,
        "path": str(path),
        "sha256": sha256,
        "ocr_job_id": queued_job_id,
    }


def _execute_ocr(
    connection: sqlite3.Connection,
    payload: dict[str, Any],
) -> dict[str, Any]:
    document_id = int(payload["document_id"])
    path = Path(payload["path"]).expanduser().resolve()
    if not path.is_file():
        raise JobNeedsInput(f"OCR source file is missing: {path}")
    results = ocr_path(
        path,
        payload.get("cache_dir") or DEFAULT_CACHE,
        language=payload.get("language", "rus"),
        preset=payload.get("preset", "print"),
        pages=payload.get("pages"),
        force=bool(payload.get("force", False)),
        ensemble=payload.get("ensemble"),
        htr_engine=payload.get("htr_engine", "local-trocr"),
        htr_layout=payload.get("htr_layout", "auto"),
        htr_threads=int(payload.get("htr_threads", 4)),
        htr_batch_size=int(payload.get("htr_batch_size", 1)),
    )
    ocr_ids: list[int] = []
    for result in results:
        ocr_id = record_ocr_page(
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
        connection.execute(
            """
            INSERT INTO review_items(document_id, ocr_page_id, status)
            VALUES (?, ?, 'pending')
            ON CONFLICT(document_id, ocr_page_id) DO NOTHING
            """,
            (document_id, ocr_id),
        )
        ocr_ids.append(ocr_id)
    return {
        "document_id": document_id,
        "ocr_pages": len(results),
        "ocr_ids": ocr_ids,
        "engines": sorted({result.engine for result in results}),
    }


def _execute_download(
    connection: sqlite3.Connection,
    payload: dict[str, Any],
) -> dict[str, Any]:
    source_key = str(payload["source_key"])
    result = download(
        str(payload["url"]),
        payload.get("output_dir") or DEFAULT_DOWNLOADS,
        source_key,
        timeout=int(payload.get("timeout", 120)),
        insecure=bool(payload.get("insecure", False)),
        expected_sha256=payload.get("expected_sha256"),
        filename=payload.get("filename"),
    )
    return _register_download(
        connection,
        path=result.path,
        source_key=source_key,
        title=payload.get("title") or source_key,
        source_type=payload.get("source_type", "web"),
        url=str(payload["url"]),
        original_url=result.original_url,
        effective_url=result.effective_url,
        fetched_at=result.fetched_at,
        media_type=result.media_type,
        sha256=result.sha256,
        size_bytes=result.size_bytes,
        queue_ocr=bool(payload.get("queue_ocr", True)),
        ocr_preset=payload.get("ocr_preset", "print"),
    )


def _execute_browser_fetch(
    connection: sqlite3.Connection,
    payload: dict[str, Any],
) -> dict[str, Any]:
    session = str(payload["session"])
    source_key = str(payload["source_key"])
    client = BrowserClient(
        session,
        DEFAULT_BROWSER,
        allowed_domains=payload.get("allowed_domains"),
    )
    result = client.fetch(
        str(payload["url"]),
        payload.get("output_dir") or DEFAULT_BROWSER / "evidence",
        source_key,
        filename=payload.get("filename"),
        expected_sha256=payload.get("expected_sha256"),
        timeout=int(payload.get("timeout", 120)),
    )
    return _register_download(
        connection,
        path=result.path,
        source_key=source_key,
        title=payload.get("title") or source_key,
        source_type=payload.get("source_type", "browser_authenticated"),
        url=str(payload["url"]),
        original_url=str(payload["url"]),
        effective_url=str(payload["url"]),
        fetched_at=result.fetched_at,
        media_type=result.media_type,
        sha256=result.sha256,
        size_bytes=result.size_bytes,
        queue_ocr=bool(payload.get("queue_ocr", True)),
        ocr_preset=payload.get("ocr_preset", "print"),
    )


def _execute_browser_download(
    connection: sqlite3.Connection,
    payload: dict[str, Any],
) -> dict[str, Any]:
    session = str(payload["session"])
    source_key = str(payload["source_key"])
    filename = payload.get("filename")
    if not filename:
        raise JobNeedsInput("browser_download requires a filename")
    destination = (
        Path(payload.get("output_dir") or DEFAULT_BROWSER / "evidence")
        / filename
    )
    client = BrowserClient(
        session,
        DEFAULT_BROWSER,
        allowed_domains=payload.get("allowed_domains"),
    )
    result = client.download(
        str(payload["selector"]),
        destination,
        expected_sha256=payload.get("expected_sha256"),
    )
    return _register_download(
        connection,
        path=result.path,
        source_key=source_key,
        title=payload.get("title") or source_key,
        source_type=payload.get("source_type", "browser_download"),
        url=result.page_url,
        original_url=result.page_url,
        effective_url=result.page_url,
        fetched_at=result.fetched_at,
        media_type=result.media_type,
        sha256=result.sha256,
        size_bytes=result.size_bytes,
        queue_ocr=bool(payload.get("queue_ocr", True)),
        ocr_preset=payload.get("ocr_preset", "print"),
    )


def _execute_captcha(payload: dict[str, Any]) -> dict[str, Any]:
    client = CapSolverClient(timeout=int(payload.get("timeout", 120)))
    mode = payload.get("mode")
    if mode == "recaptcha":
        result = client.solve_recaptcha(
            str(payload["website_url"]),
            str(payload["website_key"]),
            version=payload.get("version", "v2"),
            page_action=payload.get("page_action"),
            min_score=float(payload.get("min_score", 0.7)),
            enterprise=bool(payload.get("enterprise", False)),
        )
    elif mode == "turnstile":
        result = client.solve_turnstile(
            str(payload["website_url"]),
            str(payload["website_key"]),
            action=payload.get("action"),
            cdata=payload.get("cdata"),
        )
    elif mode == "image_text":
        result = client.solve_image_text(
            str(payload["image_path"]),
            module=payload.get("module"),
            case_sensitive=payload.get("case_sensitive"),
        )
    elif mode == "vision":
        result = client.solve_vision(
            str(payload["image_path"]),
            module=str(payload["module"]),
            website_url=payload.get("website_url"),
            background_path=payload.get("background_path"),
            question=payload.get("question"),
        )
    elif mode == "raw":
        result = client.solve_task(dict(payload["task"]))
    else:
        raise JobNeedsInput(f"Unknown captcha mode: {mode!r}")

    solution = result.get("solution") or {}
    clicks = solution_clicks(result)
    applied: dict[str, Any] | None = None
    browser_session = payload.get("browser_session")
    if browser_session:
        browser = BrowserClient(str(browser_session), DEFAULT_BROWSER)
        token = solution.get("gRecaptchaResponse") or solution.get("token")
        if token:
            applied = {
                "kind": "token",
                "elements_filled": browser.inject_captcha_token(str(token)),
            }
        elif clicks and bool(payload.get("apply_clicks", False)):
            applied = {
                "kind": "clicks",
                "clicks_applied": browser.click_points(
                    clicks,
                    offset_x=float(payload.get("offset_x", 0)),
                    offset_y=float(payload.get("offset_y", 0)),
                ),
            }
    return {
        "task_id": result.get("taskId"),
        "solution": solution,
        "clicks": clicks,
        "applied": applied,
    }


def execute_job(
    connection: sqlite3.Connection,
    job: Job,
) -> dict[str, Any]:
    if job.kind == "ocr":
        return _execute_ocr(connection, job.payload)
    if job.kind == "download":
        return _execute_download(connection, job.payload)
    if job.kind == "browser_fetch":
        return _execute_browser_fetch(connection, job.payload)
    if job.kind == "browser_download":
        return _execute_browser_download(connection, job.payload)
    if job.kind == "captcha":
        return _execute_captcha(job.payload)
    raise JobNeedsInput(f"No executor for job kind: {job.kind}")


def run_worker(
    connection: sqlite3.Connection,
    *,
    worker_id: str | None = None,
    limit: int | None = None,
    poll_seconds: float = 2.0,
    stop_when_empty: bool = False,
    kinds: list[str] | None = None,
) -> dict[str, int]:
    identity = worker_id or (
        f"{socket.gethostname()}:{os.getpid()}"
    )
    counts = {"succeeded": 0, "failed": 0, "needs_input": 0}
    processed = 0
    while limit is None or processed < limit:
        job = claim_next_job(connection, identity, kinds=kinds)
        if job is None:
            if stop_when_empty:
                break
            time.sleep(max(0.25, poll_seconds))
            continue
        try:
            result = execute_job(connection, job)
            complete_job(connection, job.id, result)
            connection.commit()
            counts["succeeded"] += 1
        except (JobNeedsInput, CapSolverNeedsInput) as error:
            fail_job(connection, job.id, str(error), needs_input=True)
            connection.commit()
            counts["needs_input"] += 1
        except Exception as error:
            status = fail_job(connection, job.id, str(error))
            connection.commit()
            if status == "failed":
                counts["failed"] += 1
        processed += 1
    return counts
