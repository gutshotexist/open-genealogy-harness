from __future__ import annotations

import json
import mimetypes
import re
import sqlite3
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .db import connect, database_stats, initialize
from .queue import (
    list_jobs,
    queue_stats,
    retry_jobs,
    set_queue_paused,
)
from .review import (
    create_review_fact,
    get_review_document,
    list_review_documents,
    review_counts,
    save_review,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATIC_ROOT = ROOT / "review-ui" / "dist"


def _json_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")


class ReviewRequestHandler(SimpleHTTPRequestHandler):
    db_path: Path
    static_root: Path

    def _connection(self) -> sqlite3.Connection:
        return connect(self.db_path)

    def _send_json(self, value: Any, status: int = 200) -> None:
        body = _json_bytes(value)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length > 2_000_000:
            raise ValueError("Request body exceeds 2 MB")
        raw = self.rfile.read(length) if length else b"{}"
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("JSON body must be an object")
        return value

    def _send_file(self, document_id: int, *, head_only: bool = False) -> None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT local_path, media_type FROM documents WHERE id=?",
                (document_id,),
            ).fetchone()
        if row is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Unknown document")
            return
        path = Path(row["local_path"])
        if not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Document file is missing")
            return
        size = path.stat().st_size
        start = 0
        end = size - 1
        partial = False
        range_header = self.headers.get("Range")
        if range_header:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
            if match:
                if match.group(1):
                    start = int(match.group(1))
                if match.group(2):
                    end = min(end, int(match.group(2)))
                partial = start <= end < size
        content_length = max(0, end - start + 1)
        self.send_response(
            HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK
        )
        self.send_header(
            "Content-Type",
            row["media_type"]
            or mimetypes.guess_type(path.name)[0]
            or "application/octet-stream",
        )
        self.send_header("Content-Length", str(content_length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header(
            "Content-Disposition",
            f'inline; filename="{path.name.replace(chr(34), "")}"',
        )
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if head_only:
            return
        with path.open("rb") as handle:
            handle.seek(start)
            remaining = content_length
            while remaining > 0:
                block = handle.read(min(1024 * 1024, remaining))
                if not block:
                    break
                self.wfile.write(block)
                remaining -= len(block)

    def _api_get(self, path: str, query: dict[str, list[str]]) -> bool:
        with self._connection() as connection:
            if path == "/api/health":
                self._send_json({"ok": True})
                return True
            if path == "/api/stats":
                self._send_json(
                    {
                        "database": database_stats(connection),
                        "queue": queue_stats(connection),
                        "review": review_counts(connection),
                    }
                )
                return True
            if path == "/api/documents":
                status = query.get("status", ["all"])[0]
                search = query.get("q", [None])[0]
                limit = int(query.get("limit", ["100"])[0])
                offset = int(query.get("offset", ["0"])[0])
                self._send_json(
                    {
                        "items": list_review_documents(
                            connection,
                            status=status,
                            query=search,
                            limit=limit,
                            offset=offset,
                        ),
                        "counts": review_counts(connection),
                    }
                )
                return True
            match = re.fullmatch(r"/api/documents/(\d+)", path)
            if match:
                self._send_json(
                    get_review_document(connection, int(match.group(1)))
                )
                return True
            if path == "/api/jobs":
                self._send_json(
                    {
                        "items": list_jobs(
                            connection,
                            status=query.get("status", [None])[0],
                            kind=query.get("kind", [None])[0],
                            limit=int(query.get("limit", ["100"])[0]),
                        ),
                        "stats": queue_stats(connection),
                    }
                )
                return True
        match = re.fullmatch(r"/api/files/(\d+)", path)
        if match:
            self._send_file(int(match.group(1)))
            return True
        return False

    def _api_post(self, path: str, payload: dict[str, Any]) -> bool:
        with self._connection() as connection:
            if path in {"/api/queue/pause", "/api/queue/resume"}:
                paused = path.endswith("/pause")
                set_queue_paused(connection, paused)
                connection.commit()
                self._send_json({"paused": paused})
                return True
            if path == "/api/queue/retry":
                count = retry_jobs(
                    connection,
                    job_id=(
                        int(payload["job_id"])
                        if payload.get("job_id") is not None
                        else None
                    ),
                )
                connection.commit()
                self._send_json({"retried": count})
                return True
            match = re.fullmatch(r"/api/documents/(\d+)/review", path)
            if match:
                result = save_review(
                    connection,
                    int(match.group(1)),
                    ocr_page_id=int(payload["ocr_page_id"]),
                    status=str(payload.get("status", "pending")),
                    corrected_text=payload.get("corrected_text"),
                    notes=payload.get("notes"),
                )
                self._send_json(result)
                return True
            match = re.fullmatch(r"/api/documents/(\d+)/facts", path)
            if match:
                result = create_review_fact(
                    connection,
                    int(match.group(1)),
                    payload,
                )
                self._send_json(result, HTTPStatus.CREATED)
                return True
        return False

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def do_HEAD(self) -> None:
        parsed = urlparse(self.path)
        match = re.fullmatch(r"/api/files/(\d+)", parsed.path)
        if match:
            self._send_file(int(match.group(1)), head_only=True)
            return
        super().do_HEAD()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path.startswith("/api/"):
                if not self._api_get(parsed.path, parse_qs(parsed.query)):
                    self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
                return
            self._serve_frontend(parsed.path)
        except (ValueError, json.JSONDecodeError) as error:
            self._send_json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
        except Exception as error:
            self._send_json(
                {"error": f"{type(error).__name__}: {error}"},
                HTTPStatus.INTERNAL_SERVER_ERROR,
            )

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            payload = self._read_json()
            if not self._api_post(parsed.path, payload):
                self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
        except (ValueError, KeyError, json.JSONDecodeError) as error:
            self._send_json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
        except Exception as error:
            self._send_json(
                {"error": f"{type(error).__name__}: {error}"},
                HTTPStatus.INTERNAL_SERVER_ERROR,
            )

    def _serve_frontend(self, request_path: str) -> None:
        if not self.static_root.is_dir():
            self._send_json(
                {
                    "error": "Review UI is not built",
                    "hint": "Run: cd review-ui && npm install && npm run build",
                },
                HTTPStatus.SERVICE_UNAVAILABLE,
            )
            return
        relative = request_path.lstrip("/")
        candidate = (self.static_root / relative).resolve()
        if (
            relative
            and candidate.is_file()
            and candidate.is_relative_to(self.static_root.resolve())
        ):
            self.path = f"/{relative}"
            super().do_GET()
            return
        index = self.static_root / "index.html"
        body = index.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def translate_path(self, path: str) -> str:
        parsed = urlparse(path)
        return str((self.static_root / parsed.path.lstrip("/")).resolve())

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[review] {self.address_string()} {format % args}")


def serve(
    db_path: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    static_root: str | Path = DEFAULT_STATIC_ROOT,
) -> None:
    if host != "localhost":
        try:
            address = ip_address(host)
        except ValueError as error:
            raise ValueError("Review API host must be a loopback address") from error
        if not address.is_loopback:
            raise ValueError(
                "The legacy Review API is local-only; use the authenticated "
                "commercial API for external access"
            )
    database = Path(db_path).expanduser().resolve()
    with connect(database) as connection:
        initialize(connection)
    handler = type(
        "ConfiguredReviewRequestHandler",
        (ReviewRequestHandler,),
        {
            "db_path": database,
            "static_root": Path(static_root).expanduser().resolve(),
        },
    )
    server = ThreadingHTTPServer((host, port), handler)
    print(f"Review UI: http://{host}:{port}")
    print(f"Database: {database}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
