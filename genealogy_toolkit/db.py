from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterable

CONFIDENCE_LEVELS = {
    "ground_truth",
    "documented",
    "high_probability",
    "working_hypothesis",
    "negative",
    "unknown",
}

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY,
    external_key TEXT NOT NULL UNIQUE,
    canonical_name TEXT NOT NULL,
    surname TEXT,
    given_name TEXT,
    patronymic TEXT,
    birth_from TEXT,
    birth_to TEXT,
    death_from TEXT,
    death_to TEXT,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS person_aliases (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    alias TEXT NOT NULL,
    alias_type TEXT NOT NULL DEFAULT 'variant',
    language TEXT,
    UNIQUE(person_id, alias)
);

CREATE TABLE IF NOT EXISTS places (
    id INTEGER PRIMARY KEY,
    external_key TEXT NOT NULL UNIQUE,
    canonical_name TEXT NOT NULL,
    place_type TEXT,
    parent_key TEXT,
    modern_name TEXT,
    latitude REAL,
    longitude REAL,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    external_key TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'unknown',
    url TEXT,
    archive TEXT,
    fond TEXT,
    opis TEXT,
    delo TEXT,
    page_locator TEXT,
    local_path TEXT,
    sha256 TEXT,
    access_status TEXT,
    scan_available INTEGER,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS claims (
    id INTEGER PRIMARY KEY,
    external_key TEXT NOT NULL UNIQUE,
    subject_kind TEXT NOT NULL,
    subject_key TEXT NOT NULL,
    predicate TEXT NOT NULL,
    object_kind TEXT,
    object_key TEXT,
    value TEXT,
    confidence TEXT NOT NULL,
    confidence_score REAL,
    rationale TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK(confidence IN (
        'ground_truth', 'documented', 'high_probability',
        'working_hypothesis', 'negative', 'unknown'
    )),
    CHECK(confidence_score IS NULL OR
          (confidence_score >= 0.0 AND confidence_score <= 1.0))
);

CREATE TABLE IF NOT EXISTS claim_sources (
    claim_id INTEGER NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    support_type TEXT NOT NULL DEFAULT 'supports',
    locator TEXT,
    note TEXT,
    PRIMARY KEY(claim_id, source_id, support_type, locator)
);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    external_key TEXT NOT NULL UNIQUE,
    source_id INTEGER REFERENCES sources(id) ON DELETE SET NULL,
    original_url TEXT,
    effective_url TEXT,
    local_path TEXT NOT NULL,
    media_type TEXT,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    fetched_at TEXT,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_documents_sha256 ON documents(sha256);
CREATE INDEX IF NOT EXISTS idx_claims_subject ON claims(subject_kind, subject_key);
CREATE INDEX IF NOT EXISTS idx_claims_object ON claims(object_kind, object_key);
CREATE INDEX IF NOT EXISTS idx_claims_confidence ON claims(confidence);

CREATE TABLE IF NOT EXISTS archive_files (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    file_name TEXT NOT NULL,
    extension TEXT NOT NULL,
    media_type TEXT,
    size_bytes INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL,
    ocr_preset TEXT NOT NULL DEFAULT 'auto',
    missing INTEGER NOT NULL DEFAULT 0,
    discovered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_archive_files_sha256
    ON archive_files(sha256);
CREATE INDEX IF NOT EXISTS idx_archive_files_document
    ON archive_files(document_id);
CREATE INDEX IF NOT EXISTS idx_archive_files_missing
    ON archive_files(missing);

CREATE TABLE IF NOT EXISTS ocr_pages (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL DEFAULT 0,
    engine TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT '',
    preset TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    mean_confidence REAL,
    text_path TEXT,
    image_path TEXT,
    metadata_path TEXT,
    legacy_engine INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(document_id, page_number, engine, language, preset)
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    priority INTEGER NOT NULL DEFAULT 0,
    unique_key TEXT UNIQUE,
    payload_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT,
    error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    available_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    locked_by TEXT,
    locked_at TEXT,
    started_at TEXT,
    finished_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK(status IN (
        'queued', 'running', 'retry_wait', 'paused', 'succeeded',
        'failed', 'needs_input', 'cancelled'
    ))
);

CREATE INDEX IF NOT EXISTS idx_jobs_claim
    ON jobs(status, available_at, priority DESC, id);
CREATE INDEX IF NOT EXISTS idx_jobs_kind_status
    ON jobs(kind, status);

CREATE TABLE IF NOT EXISTS job_events (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    event TEXT NOT NULL,
    message TEXT,
    data_json TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_job_events_job
    ON job_events(job_id, id);

CREATE TABLE IF NOT EXISTS queue_control (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS review_items (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ocr_page_id INTEGER REFERENCES ocr_pages(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    corrected_text TEXT,
    reviewer_notes TEXT,
    reviewed_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(document_id, ocr_page_id),
    CHECK(status IN ('pending', 'corrected', 'confirmed', 'rejected'))
);

CREATE INDEX IF NOT EXISTS idx_review_items_status
    ON review_items(status, updated_at);

CREATE VIRTUAL TABLE IF NOT EXISTS text_index USING fts5(
    entity_type UNINDEXED,
    entity_key UNINDEXED,
    title,
    body,
    path UNINDEXED,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


def initialize(connection: sqlite3.Connection) -> None:
    connection.executescript(SCHEMA)
    connection.execute(
        """
        INSERT INTO queue_control(name, value) VALUES('paused', '0')
        ON CONFLICT(name) DO NOTHING
        """
    )
    ocr_columns = {
        str(row["name"]) for row in connection.execute("PRAGMA table_info(ocr_pages)")
    }
    if "metadata_path" not in ocr_columns:
        connection.execute("ALTER TABLE ocr_pages ADD COLUMN metadata_path TEXT")
    if "legacy_engine" not in ocr_columns:
        connection.execute(
            "ALTER TABLE ocr_pages ADD COLUMN legacy_engine INTEGER NOT NULL DEFAULT 0"
        )
    connection.execute(
        """
        UPDATE ocr_pages
        SET legacy_engine = CASE
            WHEN engine LIKE 'kraken%' THEN 0
            WHEN engine IN ('text', 'pdftotext', 'human-reviewed') THEN 0
            ELSE 1
        END
        """
    )
    connection.execute(
        """
        DELETE FROM ocr_pages
        WHERE id NOT IN (
            SELECT MIN(id)
            FROM ocr_pages
            GROUP BY
                document_id,
                page_number,
                engine,
                COALESCE(language, ''),
                COALESCE(preset, '')
        )
        """
    )
    connection.execute("UPDATE ocr_pages SET language='' WHERE language IS NULL")
    connection.execute("UPDATE ocr_pages SET preset='' WHERE preset IS NULL")
    connection.execute(
        """
        INSERT INTO metadata(key, value) VALUES('schema_version', '5')
        ON CONFLICT(key) DO UPDATE SET value=excluded.value
        """
    )
    connection.commit()


def _upsert(
    connection: sqlite3.Connection,
    table: str,
    external_key: str,
    values: dict[str, Any],
) -> int:
    cleaned = {key: value for key, value in values.items() if value is not None}
    columns = ["external_key", *cleaned]
    placeholders = ", ".join("?" for _ in columns)
    updates = ", ".join(
        f"{column}=excluded.{column}" for column in cleaned if column != "created_at"
    )
    if updates:
        updates += ", updated_at=CURRENT_TIMESTAMP"
    sql = (
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders}) "
        f"ON CONFLICT(external_key) DO UPDATE SET {updates}"
    )
    connection.execute(sql, [external_key, *cleaned.values()])
    row = connection.execute(
        f"SELECT id FROM {table} WHERE external_key=?", (external_key,)
    ).fetchone()
    if row is None:
        raise RuntimeError(f"Failed to upsert {table}:{external_key}")
    return int(row["id"])


def _replace_index(
    connection: sqlite3.Connection,
    entity_type: str,
    entity_key: str,
    title: str,
    body: str,
    path: str | None = None,
) -> None:
    connection.execute(
        "DELETE FROM text_index WHERE entity_type=? AND entity_key=?",
        (entity_type, entity_key),
    )
    connection.execute(
        """
        INSERT INTO text_index(entity_type, entity_key, title, body, path)
        VALUES (?, ?, ?, ?, ?)
        """,
        (entity_type, entity_key, title, body, path),
    )


def upsert_person(connection: sqlite3.Connection, item: dict[str, Any]) -> int:
    external_key = str(item["key"])
    person_id = _upsert(
        connection,
        "people",
        external_key,
        {
            "canonical_name": item["canonical_name"],
            "surname": item.get("surname"),
            "given_name": item.get("given_name"),
            "patronymic": item.get("patronymic"),
            "birth_from": item.get("birth_from"),
            "birth_to": item.get("birth_to"),
            "death_from": item.get("death_from"),
            "death_to": item.get("death_to"),
            "notes": item.get("notes"),
        },
    )
    for alias in item.get("aliases", []):
        if isinstance(alias, str):
            alias = {"value": alias}
        connection.execute(
            """
            INSERT INTO person_aliases(person_id, alias, alias_type, language)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(person_id, alias) DO UPDATE SET
                alias_type=excluded.alias_type,
                language=excluded.language
            """,
            (
                person_id,
                alias["value"],
                alias.get("type", "variant"),
                alias.get("language"),
            ),
        )
    aliases = connection.execute(
        "SELECT alias FROM person_aliases WHERE person_id=? ORDER BY alias",
        (person_id,),
    ).fetchall()
    body = " ".join(
        filter(
            None,
            [
                item.get("surname"),
                item.get("given_name"),
                item.get("patronymic"),
                item.get("birth_from"),
                item.get("death_to"),
                item.get("notes"),
                " ".join(row["alias"] for row in aliases),
            ],
        )
    )
    _replace_index(
        connection, "person", external_key, str(item["canonical_name"]), body
    )
    return person_id


def upsert_place(connection: sqlite3.Connection, item: dict[str, Any]) -> int:
    external_key = str(item["key"])
    place_id = _upsert(
        connection,
        "places",
        external_key,
        {
            "canonical_name": item["canonical_name"],
            "place_type": item.get("place_type"),
            "parent_key": item.get("parent_key"),
            "modern_name": item.get("modern_name"),
            "latitude": item.get("latitude"),
            "longitude": item.get("longitude"),
            "notes": item.get("notes"),
        },
    )
    body = " ".join(
        filter(
            None,
            [
                item.get("place_type"),
                item.get("parent_key"),
                item.get("modern_name"),
                item.get("notes"),
            ],
        )
    )
    _replace_index(
        connection, "place", external_key, str(item["canonical_name"]), body
    )
    return place_id


def upsert_source(connection: sqlite3.Connection, item: dict[str, Any]) -> int:
    external_key = str(item["key"])
    source_id = _upsert(
        connection,
        "sources",
        external_key,
        {
            "title": item["title"],
            "source_type": item.get("source_type", "unknown"),
            "url": item.get("url"),
            "archive": item.get("archive"),
            "fond": item.get("fond"),
            "opis": item.get("opis"),
            "delo": item.get("delo"),
            "page_locator": item.get("page_locator"),
            "local_path": item.get("local_path"),
            "sha256": item.get("sha256"),
            "access_status": item.get("access_status"),
            "scan_available": _optional_bool(item.get("scan_available")),
            "notes": item.get("notes"),
        },
    )
    body = " ".join(
        filter(
            None,
            [
                item.get("source_type"),
                item.get("archive"),
                item.get("fond"),
                item.get("opis"),
                item.get("delo"),
                item.get("page_locator"),
                item.get("url"),
                item.get("notes"),
            ],
        )
    )
    _replace_index(
        connection,
        "source",
        external_key,
        str(item["title"]),
        body,
        item.get("local_path"),
    )
    return source_id


def _optional_bool(value: Any) -> int | None:
    if value is None:
        return None
    return 1 if bool(value) else 0


def _validate_entity_reference(
    connection: sqlite3.Connection, kind: str | None, key: str | None
) -> None:
    if kind is None or key is None or kind == "literal":
        return
    table = {
        "person": "people",
        "place": "places",
        "source": "sources",
    }.get(kind)
    if table is None:
        return
    found = connection.execute(
        f"SELECT 1 FROM {table} WHERE external_key=?", (key,)
    ).fetchone()
    if found is None:
        raise ValueError(f"Unknown {kind} key: {key}")


def _entity_label(
    connection: sqlite3.Connection, kind: str | None, key: str | None
) -> str | None:
    if key is None:
        return None
    table_and_column = {
        "person": ("people", "canonical_name"),
        "place": ("places", "canonical_name"),
        "source": ("sources", "title"),
    }.get(kind or "")
    if table_and_column is None:
        return key
    table, column = table_and_column
    row = connection.execute(
        f"SELECT {column} AS label FROM {table} WHERE external_key=?", (key,)
    ).fetchone()
    return str(row["label"]) if row else key


def upsert_claim(connection: sqlite3.Connection, item: dict[str, Any]) -> int:
    confidence = str(item.get("confidence", "unknown"))
    if confidence not in CONFIDENCE_LEVELS:
        raise ValueError(f"Unknown confidence level: {confidence}")
    subject_kind = str(item["subject_kind"])
    subject_key = str(item["subject_key"])
    object_kind = item.get("object_kind")
    object_key = item.get("object_key")
    _validate_entity_reference(connection, subject_kind, subject_key)
    _validate_entity_reference(connection, object_kind, object_key)
    external_key = str(item["key"])
    claim_id = _upsert(
        connection,
        "claims",
        external_key,
        {
            "subject_kind": subject_kind,
            "subject_key": subject_key,
            "predicate": item["predicate"],
            "object_kind": object_kind,
            "object_key": object_key,
            "value": item.get("value"),
            "confidence": confidence,
            "confidence_score": item.get("confidence_score"),
            "rationale": item.get("rationale"),
            "status": item.get("status", "active"),
        },
    )
    for link in item.get("sources", []):
        if isinstance(link, str):
            link = {"key": link}
        source = connection.execute(
            "SELECT id FROM sources WHERE external_key=?", (link["key"],)
        ).fetchone()
        if source is None:
            raise ValueError(f"Unknown source key in claim {external_key}: {link['key']}")
        locator = link.get("locator") or ""
        connection.execute(
            """
            INSERT INTO claim_sources(
                claim_id, source_id, support_type, locator, note
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(claim_id, source_id, support_type, locator)
            DO UPDATE SET note=excluded.note
            """,
            (
                claim_id,
                int(source["id"]),
                link.get("support_type", "supports"),
                locator,
                link.get("note"),
            ),
        )
    subject_label = _entity_label(connection, subject_kind, subject_key)
    object_label = _entity_label(connection, object_kind, object_key)
    title = f"{subject_label}: {item['predicate']}"
    body = " ".join(
        filter(
            None,
            [
                item.get("value"),
                subject_label,
                object_label,
                subject_key,
                object_key,
                confidence,
                item.get("rationale"),
            ],
        )
    )
    _replace_index(connection, "claim", external_key, title, body)
    return claim_id


def import_seed(connection: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, int]:
    counts = {"people": 0, "places": 0, "sources": 0, "claims": 0}
    with connection:
        for item in payload.get("people", []):
            upsert_person(connection, item)
            counts["people"] += 1
        for item in payload.get("places", []):
            upsert_place(connection, item)
            counts["places"] += 1
        for item in payload.get("sources", []):
            upsert_source(connection, item)
            counts["sources"] += 1
        for item in payload.get("claims", []):
            upsert_claim(connection, item)
            counts["claims"] += 1
    return counts


def add_document(
    connection: sqlite3.Connection,
    *,
    external_key: str,
    local_path: str,
    sha256: str,
    size_bytes: int,
    source_key: str | None = None,
    original_url: str | None = None,
    effective_url: str | None = None,
    media_type: str | None = None,
    fetched_at: str | None = None,
    notes: str | None = None,
) -> int:
    source_id = None
    if source_key:
        source = connection.execute(
            "SELECT id FROM sources WHERE external_key=?", (source_key,)
        ).fetchone()
        if source is None:
            raise ValueError(f"Unknown source key: {source_key}")
        source_id = int(source["id"])
    document_id = _upsert(
        connection,
        "documents",
        external_key,
        {
            "source_id": source_id,
            "original_url": original_url,
            "effective_url": effective_url,
            "local_path": local_path,
            "media_type": media_type,
            "sha256": sha256,
            "size_bytes": size_bytes,
            "fetched_at": fetched_at,
            "notes": notes,
        },
    )
    return document_id


def record_ocr_page(
    connection: sqlite3.Connection,
    *,
    document_id: int,
    page_number: int,
    engine: str,
    language: str | None,
    preset: str | None,
    text: str,
    mean_confidence: float | None,
    text_path: str | None,
    image_path: str | None,
    metadata_path: str | None = None,
) -> int:
    stored_language = language or ""
    stored_preset = preset or ""
    legacy_engine = int(
        not engine.startswith(("kraken", "local-", "tesseract"))
        and engine not in {"text", "pdftotext", "human-reviewed"}
    )
    connection.execute(
        """
        INSERT INTO ocr_pages(
            document_id, page_number, engine, language, preset, text,
            mean_confidence, text_path, image_path, metadata_path, legacy_engine
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(document_id, page_number, engine, language, preset)
        DO UPDATE SET
            text=excluded.text,
            mean_confidence=excluded.mean_confidence,
            text_path=excluded.text_path,
            image_path=excluded.image_path,
            metadata_path=excluded.metadata_path,
            legacy_engine=excluded.legacy_engine,
            updated_at=CURRENT_TIMESTAMP
        """,
        (
            document_id,
            page_number,
            engine,
            stored_language,
            stored_preset,
            text,
            mean_confidence,
            text_path,
            image_path,
            metadata_path,
            legacy_engine,
        ),
    )
    row = connection.execute(
        """
        SELECT id FROM ocr_pages
        WHERE document_id=? AND page_number=? AND engine=?
          AND language IS ? AND preset IS ?
        """,
        (document_id, page_number, engine, stored_language, stored_preset),
    ).fetchone()
    if row is None:
        raise RuntimeError("Failed to record OCR page")
    ocr_id = int(row["id"])
    document = connection.execute(
        "SELECT external_key, local_path FROM documents WHERE id=?", (document_id,)
    ).fetchone()
    if document is None:
        raise ValueError(f"Unknown document id: {document_id}")
    entity_key = f"{document['external_key']}:{page_number}:{engine}:{stored_preset}"
    _replace_index(
        connection,
        "ocr",
        entity_key,
        f"{Path(document['local_path']).name}, page {page_number}",
        text,
        image_path or document["local_path"],
    )
    return ocr_id


def _fts_query(query: str) -> str:
    tokens = re.findall(r"[\wА-Яа-яЁё-]+", query, flags=re.UNICODE)
    if not tokens:
        raise ValueError("Search query has no searchable characters")
    return " ".join(f'"{token.replace(chr(34), "")}"*' for token in tokens)


def search(
    connection: sqlite3.Connection, query: str, limit: int = 25
) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT
            entity_type,
            entity_key,
            title,
            snippet(text_index, 3, '[', ']', ' … ', 18) AS snippet,
            path,
            bm25(text_index, 3.0, 1.0) AS rank
        FROM text_index
        WHERE text_index MATCH ?
        ORDER BY rank
        LIMIT ?
        """,
        (_fts_query(query), limit),
    ).fetchall()
    return [dict(row) for row in rows]


def rows_as_dicts(rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]


def database_stats(connection: sqlite3.Connection) -> dict[str, int]:
    result: dict[str, int] = {}
    for table in [
        "people",
        "person_aliases",
        "places",
        "sources",
        "claims",
        "claim_sources",
        "documents",
        "archive_files",
        "ocr_pages",
        "jobs",
        "job_events",
        "review_items",
        "text_index",
    ]:
        row = connection.execute(f"SELECT COUNT(*) AS count FROM {table}").fetchone()
        result[table] = int(row["count"]) if row else 0
    return result


def dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)
