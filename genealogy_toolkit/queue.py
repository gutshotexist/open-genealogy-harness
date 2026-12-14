from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

ACTIVE_STATUSES = {"queued", "running", "retry_wait", "paused"}
FINAL_STATUSES = {"succeeded", "failed", "needs_input", "cancelled"}


@dataclass(frozen=True)
class Job:
    id: int
    kind: str
    status: str
    priority: int
    unique_key: str | None
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    locked_by: str | None


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _event(
    connection: sqlite3.Connection,
    job_id: int,
    event: str,
    message: str | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO job_events(job_id, event, message, data_json)
        VALUES (?, ?, ?, ?)
        """,
        (job_id, event, message, _json(data) if data is not None else None),
    )


def enqueue_job(
    connection: sqlite3.Connection,
    kind: str,
    payload: dict[str, Any],
    *,
    priority: int = 0,
    unique_key: str | None = None,
    max_attempts: int = 3,
) -> tuple[int, bool]:
    if max_attempts < 1:
        raise ValueError("max_attempts must be positive")
    if unique_key:
        existing = connection.execute(
            "SELECT id FROM jobs WHERE unique_key=?",
            (unique_key,),
        ).fetchone()
        if existing is not None:
            return int(existing["id"]), False
    cursor = connection.execute(
        """
        INSERT INTO jobs(
            kind, status, priority, unique_key, payload_json, max_attempts
        ) VALUES (?, 'queued', ?, ?, ?, ?)
        """,
        (kind, priority, unique_key, _json(payload), max_attempts),
    )
    job_id = int(cursor.lastrowid)
    _event(connection, job_id, "enqueued")
    return job_id, True


def is_queue_paused(connection: sqlite3.Connection) -> bool:
    row = connection.execute(
        "SELECT value FROM queue_control WHERE name='paused'"
    ).fetchone()
    return bool(row and str(row["value"]) == "1")


def set_queue_paused(connection: sqlite3.Connection, paused: bool) -> None:
    connection.execute(
        """
        INSERT INTO queue_control(name, value) VALUES('paused', ?)
        ON CONFLICT(name) DO UPDATE SET
            value=excluded.value,
            updated_at=CURRENT_TIMESTAMP
        """,
        ("1" if paused else "0",),
    )


def claim_next_job(
    connection: sqlite3.Connection,
    worker_id: str,
    *,
    kinds: list[str] | None = None,
    stale_after_seconds: int = 3600,
) -> Job | None:
    connection.execute("BEGIN IMMEDIATE")
    try:
        if is_queue_paused(connection):
            connection.commit()
            return None
        stale_modifier = f"-{max(60, stale_after_seconds)} seconds"
        stale = connection.execute(
            """
            SELECT id FROM jobs
            WHERE status='running'
              AND locked_at < datetime('now', ?)
            """,
            (stale_modifier,),
        ).fetchall()
        for row in stale:
            job_id = int(row["id"])
            connection.execute(
                """
                UPDATE jobs SET
                    status='retry_wait',
                    error='Worker lease expired',
                    locked_by=NULL,
                    locked_at=NULL,
                    available_at=CURRENT_TIMESTAMP,
                    updated_at=CURRENT_TIMESTAMP
                WHERE id=?
                """,
                (job_id,),
            )
            _event(connection, job_id, "lease_expired")

        clauses = [
            "status IN ('queued', 'retry_wait')",
            "available_at <= CURRENT_TIMESTAMP",
            "attempts < max_attempts",
        ]
        parameters: list[Any] = []
        if kinds:
            placeholders = ", ".join("?" for _ in kinds)
            clauses.append(f"kind IN ({placeholders})")
            parameters.extend(kinds)
        row = connection.execute(
            f"""
            SELECT * FROM jobs
            WHERE {' AND '.join(clauses)}
            ORDER BY priority DESC, id
            LIMIT 1
            """,
            parameters,
        ).fetchone()
        if row is None:
            connection.commit()
            return None
        job_id = int(row["id"])
        updated = connection.execute(
            """
            UPDATE jobs SET
                status='running',
                attempts=attempts + 1,
                locked_by=?,
                locked_at=CURRENT_TIMESTAMP,
                started_at=COALESCE(started_at, CURRENT_TIMESTAMP),
                updated_at=CURRENT_TIMESTAMP
            WHERE id=? AND status IN ('queued', 'retry_wait')
            """,
            (worker_id, job_id),
        )
        if updated.rowcount != 1:
            connection.rollback()
            return None
        _event(
            connection,
            job_id,
            "started",
            data={"worker_id": worker_id, "attempt": int(row["attempts"]) + 1},
        )
        connection.commit()
        return Job(
            id=job_id,
            kind=str(row["kind"]),
            status="running",
            priority=int(row["priority"]),
            unique_key=row["unique_key"],
            payload=json.loads(row["payload_json"]),
            attempts=int(row["attempts"]) + 1,
            max_attempts=int(row["max_attempts"]),
            locked_by=worker_id,
        )
    except Exception:
        connection.rollback()
        raise


def complete_job(
    connection: sqlite3.Connection,
    job_id: int,
    result: dict[str, Any] | None = None,
) -> None:
    connection.execute(
        """
        UPDATE jobs SET
            status='succeeded',
            result_json=?,
            error=NULL,
            locked_by=NULL,
            locked_at=NULL,
            finished_at=CURRENT_TIMESTAMP,
            updated_at=CURRENT_TIMESTAMP
        WHERE id=?
        """,
        (_json(result or {}), job_id),
    )
    _event(connection, job_id, "succeeded", data=result)


def fail_job(
    connection: sqlite3.Connection,
    job_id: int,
    error: str,
    *,
    needs_input: bool = False,
) -> str:
    row = connection.execute(
        "SELECT attempts, max_attempts FROM jobs WHERE id=?",
        (job_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Unknown job id: {job_id}")
    attempts = int(row["attempts"])
    max_attempts = int(row["max_attempts"])
    if needs_input:
        status = "needs_input"
        delay = 0
    elif attempts < max_attempts:
        status = "retry_wait"
        delay = min(3600, 15 * (2 ** max(0, attempts - 1)))
    else:
        status = "failed"
        delay = 0
    connection.execute(
        """
        UPDATE jobs SET
            status=?,
            error=?,
            locked_by=NULL,
            locked_at=NULL,
            available_at=datetime('now', ?),
            finished_at=CASE
                WHEN ? IN ('failed', 'needs_input') THEN CURRENT_TIMESTAMP
                ELSE NULL
            END,
            updated_at=CURRENT_TIMESTAMP
        WHERE id=?
        """,
        (status, error[:8000], f"+{delay} seconds", status, job_id),
    )
    _event(
        connection,
        job_id,
        status,
        message=error[:2000],
        data={"retry_delay_seconds": delay},
    )
    return status


def retry_jobs(
    connection: sqlite3.Connection,
    *,
    job_id: int | None = None,
    statuses: tuple[str, ...] = ("failed", "needs_input"),
) -> int:
    parameters: list[Any] = []
    if job_id is not None:
        where = "id=?"
        parameters.append(job_id)
    else:
        placeholders = ", ".join("?" for _ in statuses)
        where = f"status IN ({placeholders})"
        parameters.extend(statuses)
    rows = connection.execute(
        f"SELECT id FROM jobs WHERE {where}",
        parameters,
    ).fetchall()
    for row in rows:
        current_id = int(row["id"])
        connection.execute(
            """
            UPDATE jobs SET
                status='queued',
                attempts=0,
                error=NULL,
                result_json=NULL,
                available_at=CURRENT_TIMESTAMP,
                locked_by=NULL,
                locked_at=NULL,
                started_at=NULL,
                finished_at=NULL,
                updated_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (current_id,),
        )
        _event(connection, current_id, "retried_manually")
    return len(rows)


def queue_stats(connection: sqlite3.Connection) -> dict[str, Any]:
    counts = {
        str(row["status"]): int(row["count"])
        for row in connection.execute(
            "SELECT status, COUNT(*) AS count FROM jobs GROUP BY status"
        )
    }
    kinds = {
        str(row["kind"]): {
            "total": int(row["total"]),
            "pending": int(row["pending"]),
            "failed": int(row["failed"]),
        }
        for row in connection.execute(
            """
            SELECT
                kind,
                COUNT(*) AS total,
                SUM(status IN ('queued', 'running', 'retry_wait')) AS pending,
                SUM(status IN ('failed', 'needs_input')) AS failed
            FROM jobs
            GROUP BY kind
            ORDER BY kind
            """
        )
    }
    return {
        "paused": is_queue_paused(connection),
        "counts": counts,
        "kinds": kinds,
    }


def list_jobs(
    connection: sqlite3.Connection,
    *,
    status: str | None = None,
    kind: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    parameters: list[Any] = []
    if status:
        clauses.append("status=?")
        parameters.append(status)
    if kind:
        clauses.append("kind=?")
        parameters.append(kind)
    sql = "SELECT * FROM jobs"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id DESC LIMIT ?"
    parameters.append(max(1, min(limit, 1000)))
    result: list[dict[str, Any]] = []
    for row in connection.execute(sql, parameters):
        item = dict(row)
        item["payload"] = json.loads(item.pop("payload_json") or "{}")
        result_json = item.pop("result_json")
        item["result"] = (
            json.loads(result_json) if result_json else None
        )
        result.append(item)
    return result
