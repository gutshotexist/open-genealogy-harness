from __future__ import annotations

import hashlib
import mimetypes
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .db import add_document, upsert_source
from .downloader import hash_file
from .queue import enqueue_job

BINARY_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".tif",
    ".tiff",
    ".bmp",
    ".webp",
    ".pdf",
}


@dataclass(frozen=True)
class InventoryResult:
    roots: list[str]
    discovered: int
    added: int
    updated: int
    unchanged: int
    missing: int
    queued: int
    queue_existing: int
    bytes_total: int


def guess_ocr_preset(path: Path) -> str:
    lowered_parts = [part.lower() for part in path.parts]
    name = path.stem.lower()
    # Folder or file names that usually hold manuscripts. Extend for your
    # archive layout; anything else falls back to the print preset.
    handwriting_markers = {
        "metric",
        "metrika",
        "метрик",
        "revision",
        "reviz",
        "ревиз",
        "ispoved",
        "исповед",
        "confession",
        "posemein",
        "посемей",
        "handwrit",
        "рукоп",
    }
    if any(
        marker in part
        for marker in handwriting_markers
        for part in lowered_parts
    ):
        return "handwriting"
    if name.isdigit() and path.suffix.lower() != ".pdf":
        return "handwriting"
    return "print"


def _path_key(path: Path) -> str:
    return hashlib.sha256(str(path).encode("utf-8")).hexdigest()


def _candidate_files(roots: Iterable[Path]) -> list[Path]:
    found: set[Path] = set()
    for root in roots:
        if root.is_file():
            if root.suffix.lower() in BINARY_EXTENSIONS:
                found.add(root.resolve())
            continue
        if not root.is_dir():
            raise FileNotFoundError(root)
        for candidate in root.rglob("*"):
            if (
                candidate.is_file()
                and candidate.suffix.lower() in BINARY_EXTENSIONS
                and "artifacts" not in candidate.parts
                and not any(part.startswith(".venv") for part in candidate.parts)
            ):
                found.add(candidate.resolve())
    return sorted(found)


def inventory_archive(
    connection: sqlite3.Connection,
    roots: Iterable[str | Path],
    *,
    queue_ocr: bool = True,
    max_attempts: int = 3,
) -> InventoryResult:
    resolved_roots = [Path(root).expanduser().resolve() for root in roots]
    candidates = _candidate_files(resolved_roots)
    seen: set[str] = set()
    added = updated = unchanged = queued = queue_existing = 0
    bytes_total = 0

    for index, path in enumerate(candidates, start=1):
        path_text = str(path)
        seen.add(path_text)
        stat = path.stat()
        bytes_total += stat.st_size
        existing = connection.execute(
            "SELECT * FROM archive_files WHERE path=?",
            (path_text,),
        ).fetchone()
        unchanged_file = bool(
            existing
            and int(existing["size_bytes"]) == stat.st_size
            and int(existing["mtime_ns"]) == stat.st_mtime_ns
            and str(existing["sha256"])
        )
        digest = str(existing["sha256"]) if unchanged_file else hash_file(path)
        media_type = (
            mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        )
        preset = guess_ocr_preset(path)
        identity = _path_key(path)
        source_key = f"archive-file-{identity[:24]}"
        document_key = f"archive-document-{identity[:24]}"
        registered_document = connection.execute(
            """
            SELECT id FROM documents
            WHERE local_path=?
            ORDER BY id
            LIMIT 1
            """,
            (path_text,),
        ).fetchone()
        if registered_document is not None:
            document_id = int(registered_document["id"])
            connection.execute(
                """
                UPDATE documents SET
                    media_type=?,
                    sha256=?,
                    size_bytes=?,
                    updated_at=CURRENT_TIMESTAMP
                WHERE id=?
                """,
                (media_type, digest, stat.st_size, document_id),
            )
        else:
            upsert_source(
                connection,
                {
                    "key": source_key,
                    "title": path.name,
                    "source_type": "local_archive",
                    "local_path": path_text,
                    "sha256": digest,
                    "access_status": "available",
                    "scan_available": True,
                    "notes": f"Automatically inventoried from {path.parent}",
                },
            )
            document_id = add_document(
                connection,
                external_key=document_key,
                source_key=source_key,
                local_path=path_text,
                media_type=media_type,
                sha256=digest,
                size_bytes=stat.st_size,
                notes="Registered by archive inventory",
            )
        if existing is None:
            cursor = connection.execute(
                """
                INSERT INTO archive_files(
                    path, file_name, extension, media_type, size_bytes,
                    mtime_ns, sha256, document_id, ocr_preset, missing
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    path_text,
                    path.name,
                    path.suffix.lower(),
                    media_type,
                    stat.st_size,
                    stat.st_mtime_ns,
                    digest,
                    document_id,
                    preset,
                ),
            )
            archive_file_id = int(cursor.lastrowid)
            added += 1
        else:
            archive_file_id = int(existing["id"])
            connection.execute(
                """
                UPDATE archive_files SET
                    file_name=?,
                    extension=?,
                    media_type=?,
                    size_bytes=?,
                    mtime_ns=?,
                    sha256=?,
                    document_id=?,
                    ocr_preset=?,
                    missing=0,
                    last_seen_at=CURRENT_TIMESTAMP,
                    updated_at=CURRENT_TIMESTAMP
                WHERE id=?
                """,
                (
                    path.name,
                    path.suffix.lower(),
                    media_type,
                    stat.st_size,
                    stat.st_mtime_ns,
                    digest,
                    document_id,
                    preset,
                    archive_file_id,
                ),
            )
            if unchanged_file and int(existing["document_id"] or 0) == document_id:
                unchanged += 1
            else:
                updated += 1

        has_ocr = connection.execute(
            "SELECT 1 FROM ocr_pages WHERE document_id=? LIMIT 1",
            (document_id,),
        ).fetchone()
        if queue_ocr and has_ocr is None:
            job_id, created = enqueue_job(
                connection,
                "ocr",
                {
                    "archive_file_id": archive_file_id,
                    "document_id": document_id,
                    "path": path_text,
                    "preset": preset,
                    "language": "rus",
                    "pages": None,
                    "htr_engine": "local-trocr",
                },
                priority=0,
                unique_key=(
                    f"ocr:archive:{archive_file_id}:{digest[:20]}:{preset}"
                ),
                max_attempts=max_attempts,
            )
            del job_id
            if created:
                queued += 1
            else:
                queue_existing += 1

        if index % 100 == 0:
            connection.commit()

    missing = 0
    for root in resolved_roots:
        prefix = str(root)
        rows = connection.execute(
            """
            SELECT id, path FROM archive_files
            WHERE path=? OR path LIKE ?
            """,
            (prefix, f"{prefix.rstrip('/')}/%"),
        ).fetchall()
        for row in rows:
            if str(row["path"]) not in seen:
                connection.execute(
                    """
                    UPDATE archive_files SET
                        missing=1,
                        updated_at=CURRENT_TIMESTAMP
                    WHERE id=?
                    """,
                    (int(row["id"]),),
                )
                missing += 1
    connection.commit()
    return InventoryResult(
        roots=[str(root) for root in resolved_roots],
        discovered=len(candidates),
        added=added,
        updated=updated,
        unchanged=unchanged,
        missing=missing,
        queued=queued,
        queue_existing=queue_existing,
        bytes_total=bytes_total,
    )
