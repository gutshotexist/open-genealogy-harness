from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from typing import Any

from .db import record_ocr_page, upsert_claim

REVIEW_STATUSES = {"pending", "corrected", "confirmed", "rejected"}


def list_review_documents(
    connection: sqlite3.Connection,
    *,
    status: str = "all",
    query: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    parameters: list[Any] = []
    if query:
        clauses.append(
            "(lower(d.local_path) LIKE ? OR lower(COALESCE(o.text, '')) LIKE ?)"
        )
        needle = f"%{query.lower()}%"
        parameters.extend([needle, needle])
    derived_status = """
        CASE
            WHEN o.id IS NULL THEN
                CASE WHEN j.status IN ('failed', 'needs_input')
                     THEN 'error' ELSE 'awaiting_ocr' END
            WHEN COALESCE(r.status, 'pending') IN ('confirmed', 'corrected')
                THEN 'done'
            ELSE 'review'
        END
    """
    if status != "all":
        clauses.append(f"({derived_status})=?")
        parameters.append(status)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    sql = f"""
        WITH latest_jobs AS (
            SELECT
                CAST(json_extract(payload_json, '$.document_id') AS INTEGER)
                    AS document_id,
                MAX(id) AS job_id
            FROM jobs
            WHERE kind='ocr'
            GROUP BY document_id
        )
        SELECT
            d.id,
            d.external_key,
            d.local_path,
            d.media_type,
            d.sha256,
            d.size_bytes,
            s.title AS source_title,
            af.ocr_preset,
            af.missing,
            o.id AS ocr_page_id,
            o.page_number,
            o.engine,
            o.mean_confidence,
            substr(o.text, 1, 320) AS text_preview,
            COALESCE(r.status, 'pending') AS review_status,
            j.status AS job_status,
            j.error AS job_error,
            {derived_status} AS workflow_status
        FROM documents d
        LEFT JOIN sources s ON s.id=d.source_id
        LEFT JOIN archive_files af ON af.document_id=d.id
        LEFT JOIN ocr_pages o ON o.id=(
            SELECT base.id
            FROM ocr_pages base
            WHERE base.document_id=d.id
              AND base.engine!='human-reviewed'
            ORDER BY base.updated_at DESC, base.id DESC
            LIMIT 1
        )
        LEFT JOIN review_items r
            ON r.document_id=d.id AND r.ocr_page_id=o.id
        LEFT JOIN latest_jobs lj ON lj.document_id=d.id
        LEFT JOIN jobs j ON j.id=lj.job_id
        {where}
        ORDER BY
            CASE {derived_status}
                WHEN 'error' THEN 0
                WHEN 'review' THEN 1
                WHEN 'awaiting_ocr' THEN 2
                ELSE 3
            END,
            CASE WHEN af.id IS NOT NULL THEN 0 ELSE 1 END,
            d.id
        LIMIT ? OFFSET ?
    """
    parameters.extend([max(1, min(limit, 500)), max(0, offset)])
    return [dict(row) for row in connection.execute(sql, parameters)]


def review_counts(connection: sqlite3.Connection) -> dict[str, int]:
    rows = connection.execute(
        """
        WITH latest_jobs AS (
            SELECT
                CAST(json_extract(payload_json, '$.document_id') AS INTEGER)
                    AS document_id,
                MAX(id) AS job_id
            FROM jobs
            WHERE kind='ocr'
            GROUP BY document_id
        ),
        workflow AS (
            SELECT
                d.id,
                CASE
                    WHEN o.id IS NULL THEN
                        CASE WHEN j.status IN ('failed', 'needs_input')
                             THEN 'error' ELSE 'awaiting_ocr' END
                    WHEN COALESCE(r.status, 'pending')
                         IN ('confirmed', 'corrected') THEN 'done'
                    ELSE 'review'
                END AS status
            FROM documents d
            LEFT JOIN ocr_pages o ON o.id=(
                SELECT base.id
                FROM ocr_pages base
                WHERE base.document_id=d.id
                  AND base.engine!='human-reviewed'
                ORDER BY base.updated_at DESC, base.id DESC
                LIMIT 1
            )
            LEFT JOIN review_items r
                ON r.document_id=d.id AND r.ocr_page_id=o.id
            LEFT JOIN latest_jobs lj ON lj.document_id=d.id
            LEFT JOIN jobs j ON j.id=lj.job_id
        )
        SELECT status, COUNT(*) AS count
        FROM workflow
        GROUP BY status
        """
    ).fetchall()
    counts = {"all": 0, "awaiting_ocr": 0, "error": 0, "review": 0, "done": 0}
    for row in rows:
        counts[str(row["status"])] = int(row["count"])
        counts["all"] += int(row["count"])
    return counts


def _latest_base_ocr(
    connection: sqlite3.Connection,
    document_id: int,
) -> sqlite3.Row | None:
    return connection.execute(
        """
        SELECT * FROM ocr_pages
        WHERE document_id=? AND engine!='human-reviewed'
        ORDER BY updated_at DESC, id DESC
        LIMIT 1
        """,
        (document_id,),
    ).fetchone()


def _suggestions(
    connection: sqlite3.Connection,
    text: str,
) -> dict[str, list[dict[str, Any]]]:
    lowered = text.casefold()
    people: list[dict[str, Any]] = []
    seen_people: set[str] = set()
    rows = connection.execute(
        """
        SELECT p.external_key, p.canonical_name, a.alias
        FROM people p
        LEFT JOIN person_aliases a ON a.person_id=p.id
        ORDER BY p.canonical_name
        """
    ).fetchall()
    for row in rows:
        key = str(row["external_key"])
        names = [str(row["canonical_name"])]
        if row["alias"]:
            names.append(str(row["alias"]))
        matched = next(
            (name for name in names if len(name) >= 4 and name.casefold() in lowered),
            None,
        )
        if matched and key not in seen_people:
            people.append(
                {
                    "kind": "person",
                    "key": key,
                    "label": row["canonical_name"],
                    "matched": matched,
                }
            )
            seen_people.add(key)

    places: list[dict[str, Any]] = []
    for row in connection.execute(
        "SELECT external_key, canonical_name, modern_name FROM places"
    ):
        names = [str(row["canonical_name"])]
        if row["modern_name"]:
            names.append(str(row["modern_name"]))
        matched = next(
            (name for name in names if len(name) >= 4 and name.casefold() in lowered),
            None,
        )
        if matched:
            places.append(
                {
                    "kind": "place",
                    "key": row["external_key"],
                    "label": row["canonical_name"],
                    "matched": matched,
                }
            )

    date_pattern = re.compile(
        r"\b(?:\d{1,2}\s+)?(?:января|февраля|марта|апреля|мая|июня|"
        r"июля|августа|сентября|октября|ноября|декабря)\s+\d{4}\b"
        r"|\b(?:17|18|19|20)\d{2}\s*(?:года|г\.?)?",
        flags=re.IGNORECASE,
    )
    dates = [
        {"kind": "date", "value": value, "label": value}
        for value in dict.fromkeys(match.group(0) for match in date_pattern.finditer(text))
    ][:30]

    relationship_pattern = re.compile(
        r"[^.\n]{0,80}\b(?:сын|дочь|жена|муж|отец|мать|родител[ья])\b"
        r"[^.\n]{0,100}",
        flags=re.IGNORECASE,
    )
    relationships = [
        {
            "kind": "relationship_text",
            "value": " ".join(match.group(0).split()),
            "label": " ".join(match.group(0).split()),
        }
        for match in relationship_pattern.finditer(text)
    ][:20]
    return {
        "people": people,
        "places": places,
        "dates": dates,
        "relationships": relationships,
    }


def get_review_document(
    connection: sqlite3.Connection,
    document_id: int,
) -> dict[str, Any]:
    document = connection.execute(
        """
        SELECT d.*, s.external_key AS source_key, s.title AS source_title,
               af.ocr_preset, af.missing
        FROM documents d
        LEFT JOIN sources s ON s.id=d.source_id
        LEFT JOIN archive_files af ON af.document_id=d.id
        WHERE d.id=?
        """,
        (document_id,),
    ).fetchone()
    if document is None:
        raise ValueError(f"Unknown document id: {document_id}")
    ocr = _latest_base_ocr(connection, document_id)
    review = None
    text = ""
    if ocr is not None:
        review = connection.execute(
            """
            SELECT * FROM review_items
            WHERE document_id=? AND ocr_page_id=?
            """,
            (document_id, int(ocr["id"])),
        ).fetchone()
        text = (
            str(review["corrected_text"])
            if review is not None and review["corrected_text"] is not None
            else str(ocr["text"])
        )
    people = [
        dict(row)
        for row in connection.execute(
            """
            SELECT external_key, canonical_name
            FROM people ORDER BY canonical_name
            """
        )
    ]
    return {
        "document": dict(document),
        "ocr": dict(ocr) if ocr is not None else None,
        "review": dict(review) if review is not None else None,
        "display_text": text,
        "suggestions": _suggestions(connection, text) if text else {
            "people": [],
            "places": [],
            "dates": [],
            "relationships": [],
        },
        "people": people,
        "file_url": f"/api/files/{document_id}",
    }


def save_review(
    connection: sqlite3.Connection,
    document_id: int,
    *,
    ocr_page_id: int,
    status: str,
    corrected_text: str | None,
    notes: str | None,
) -> dict[str, Any]:
    if status not in REVIEW_STATUSES:
        raise ValueError(f"Unknown review status: {status}")
    ocr = connection.execute(
        "SELECT * FROM ocr_pages WHERE id=? AND document_id=?",
        (ocr_page_id, document_id),
    ).fetchone()
    if ocr is None:
        raise ValueError("OCR page does not belong to the document")
    connection.execute(
        """
        INSERT INTO review_items(
            document_id, ocr_page_id, status, corrected_text,
            reviewer_notes, reviewed_at
        ) VALUES (?, ?, ?, ?, ?,
            CASE WHEN ? IN ('confirmed', 'corrected') THEN CURRENT_TIMESTAMP END
        )
        ON CONFLICT(document_id, ocr_page_id) DO UPDATE SET
            status=excluded.status,
            corrected_text=excluded.corrected_text,
            reviewer_notes=excluded.reviewer_notes,
            reviewed_at=excluded.reviewed_at,
            updated_at=CURRENT_TIMESTAMP
        """,
        (
            document_id,
            ocr_page_id,
            status,
            corrected_text,
            notes,
            status,
        ),
    )
    human_ocr_id = None
    if status in {"confirmed", "corrected"}:
        final_text = corrected_text if corrected_text is not None else str(ocr["text"])
        human_ocr_id = record_ocr_page(
            connection,
            document_id=document_id,
            page_number=int(ocr["page_number"]),
            engine="human-reviewed",
            language=ocr["language"],
            preset="human-reviewed",
            text=final_text,
            mean_confidence=100.0,
            text_path=ocr["text_path"],
            image_path=ocr["image_path"],
            metadata_path=ocr["metadata_path"],
        )
    connection.commit()
    return {
        "document_id": document_id,
        "ocr_page_id": ocr_page_id,
        "human_ocr_id": human_ocr_id,
        "status": status,
    }


def create_review_fact(
    connection: sqlite3.Connection,
    document_id: int,
    payload: dict[str, Any],
) -> dict[str, Any]:
    document = connection.execute(
        """
        SELECT d.external_key, s.external_key AS source_key
        FROM documents d
        LEFT JOIN sources s ON s.id=d.source_id
        WHERE d.id=?
        """,
        (document_id,),
    ).fetchone()
    if document is None:
        raise ValueError(f"Unknown document id: {document_id}")
    subject_kind = payload.get("subject_kind") or "document"
    subject_key = payload.get("subject_key") or document["external_key"]
    normalized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    key = payload.get("key") or (
        f"review-{document['external_key']}-"
        f"{hashlib.sha256(normalized.encode()).hexdigest()[:16]}"
    )
    sources = []
    if document["source_key"]:
        sources.append(
            {
                "key": document["source_key"],
                "locator": payload.get("locator") or "",
                "note": "Created from the review interface",
            }
        )
    claim_id = upsert_claim(
        connection,
        {
            "key": key,
            "subject_kind": subject_kind,
            "subject_key": subject_key,
            "predicate": payload["predicate"],
            "object_kind": payload.get("object_kind"),
            "object_key": payload.get("object_key"),
            "value": payload.get("value"),
            "confidence": payload.get("confidence", "documented"),
            "confidence_score": payload.get("confidence_score"),
            "rationale": payload.get("rationale")
            or "Created during scan/OCR review",
            "sources": sources,
        },
    )
    connection.commit()
    return {"claim_id": claim_id, "key": key}
