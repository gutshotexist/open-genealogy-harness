#!/usr/bin/env python3
"""Download every page exposed by the authorized Bryansk archive viewer.

The script deliberately does not persist credentials or the opaque source URLs
returned by the API. Existing completed files are skipped, so an interrupted
download can be resumed by running the same command again.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import getpass
import json
import os
import random
import re
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

DEFAULT_BASE_URL = "https://el.archive-bryansk.ru"
TOKEN_ENV = "BRYANSK_TOKEN"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36"
)


class DownloadError(RuntimeError):
    """A user-facing download failure."""


@dataclass(frozen=True)
class ViewerRequest:
    object_id: int
    attribute_id: int
    serial: int = 1
    extension: str = ".jpg"
    text: str = ""

    def as_payload(self) -> dict[str, Any]:
        return {
            "objectIds": [self.object_id],
            "attributes": [self.attribute_id],
            "ext": self.extension,
            "serialNum": self.serial,
            "text": self.text,
        }


@dataclass(frozen=True)
class PageResult:
    page: int
    filename: str
    status: str
    size: int
    note: str | None = None
    error: str | None = None


def normalize_token(value: str) -> str:
    token = value.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token:
        raise DownloadError("Пустой Bearer-токен")
    if not re.fullmatch(r"[A-Za-z0-9._~-]+", token):
        raise DownloadError("Bearer-токен содержит неожиданные символы")
    return token


def resolve_token(cli_token: str | None) -> str:
    if cli_token:
        return normalize_token(cli_token)
    if os.environ.get(TOKEN_ENV):
        return normalize_token(os.environ[TOKEN_ENV])
    if not sys.stdin.isatty():
        raise DownloadError(
            f"Нет токена. Задайте {TOKEN_ENV} или запустите команду в терминале "
            "для скрытого интерактивного ввода."
        )
    return normalize_token(getpass.getpass("Bearer-токен (ввод скрыт): "))


class ArchiveDownloader:
    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        output_dir: Path,
        workers: int = 2,
        delay: float = 0.35,
        timeout: float = 60.0,
        retries: int = 5,
        include_notes: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = normalize_token(token)
        self.output_dir = output_dir
        self.workers = workers
        self.delay = delay
        self.timeout = timeout
        self.retries = retries
        self.include_notes = include_notes
        self._print_lock = threading.Lock()

    def _headers(
        self, *, content_type: str | None = None, referer: str | None = None
    ) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Authorization": f"Bearer {self.token}",
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "User-Agent": USER_AGENT,
            "Cookie": (
                "auth.strategy=local; "
                f"auth._token.local=Bearer%20{self.token}"
            ),
        }
        if content_type:
            headers["Content-Type"] = content_type
        if referer:
            headers["Referer"] = referer
        return headers

    def _open(self, request_factory: Any) -> BinaryIO:
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                return urlopen(request_factory(), timeout=self.timeout)
            except HTTPError as error:
                if error.code in (401, 403):
                    raise DownloadError(
                        f"Сервер вернул HTTP {error.code}: токен истёк, "
                        "подписка неактивна или файл недоступен."
                    ) from error
                retryable = error.code == 429 or 500 <= error.code <= 599
                if not retryable or attempt == self.retries:
                    detail = _read_error_detail(error)
                    suffix = f": {detail}" if detail else ""
                    raise DownloadError(f"HTTP {error.code}{suffix}") from error
                retry_after = error.headers.get("Retry-After")
                wait = _retry_wait(attempt, retry_after)
                last_error = error
            except (URLError, TimeoutError, ConnectionError, OSError) as error:
                if attempt == self.retries:
                    raise DownloadError(f"Ошибка сети: {error}") from error
                wait = _retry_wait(attempt, None)
                last_error = error
            time.sleep(wait)
        raise DownloadError(f"Не удалось выполнить запрос: {last_error}")

    def discover(self, viewer: ViewerRequest) -> list[str]:
        endpoint = f"{self.base_url}/private_api/get-viewer-file-data"
        payload = json.dumps(
            viewer.as_payload(), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        referer = (
            f"{self.base_url}/archives/gabo/documents/{viewer.object_id}"
        )

        def request_factory() -> Request:
            return Request(
                endpoint,
                data=payload,
                headers=self._headers(
                    content_type="application/json", referer=referer
                ),
                method="POST",
            )

        with self._open(request_factory) as response:
            raw = response.read(10 * 1024 * 1024)
        try:
            result = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise DownloadError("API вернул не JSON") from error

        value = result.get("value") if isinstance(result, dict) else None
        if not result.get("success") or not isinstance(value, dict):
            raise DownloadError(
                f"API не подтвердил доступ: {_safe_api_message(result)}"
            )
        redirect = value.get("redirect")
        if redirect:
            raise DownloadError(
                "Сервер вместо страниц вернул перенаправление: "
                f"{redirect}. Проверьте подписку и свежесть токена."
            )
        urls = value.get("urls")
        if not isinstance(urls, list) or not urls:
            raise DownloadError("API вернул пустой список страниц")
        if not all(isinstance(item, str) and item for item in urls):
            raise DownloadError("API вернул некорректный список страниц")
        return [item.strip("\"'") for item in urls]

    def image_url(self, opaque_url: str) -> str:
        query = urlencode({"url": opaque_url}, quote_via=quote)
        return f"{self.base_url}/site/private/imageViewer/image?{query}"

    def note_url(self, opaque_url: str) -> str:
        query = urlencode({"url": opaque_url}, quote_via=quote)
        return f"{self.base_url}/private_api/image-note?{query}"

    def download_all(
        self,
        urls: list[str],
        *,
        extension: str,
        first_page: int = 1,
        last_page: int | None = None,
    ) -> list[PageResult]:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        last_page = last_page or len(urls)
        selected = [
            (page, urls[page - 1])
            for page in range(first_page, last_page + 1)
        ]
        width = max(4, len(str(len(urls))))
        results: list[PageResult] = []

        with concurrent.futures.ThreadPoolExecutor(
            max_workers=self.workers
        ) as executor:
            futures = {
                executor.submit(
                    self._download_page,
                    page,
                    opaque_url,
                    extension,
                    width,
                    len(urls),
                ): page
                for page, opaque_url in selected
            }
            for future in concurrent.futures.as_completed(futures):
                page = futures[future]
                try:
                    result = future.result()
                except Exception as error:  # keep resumable batch going
                    result = PageResult(
                        page=page,
                        filename=_page_filename(page, width, extension),
                        status="error",
                        size=0,
                        error=str(error),
                    )
                    self._progress(
                        f"[{page:>{width}}/{len(urls)}] ОШИБКА: {error}"
                    )
                results.append(result)
        return sorted(results, key=lambda item: item.page)

    def _download_page(
        self,
        page: int,
        opaque_url: str,
        extension: str,
        width: int,
        total: int,
    ) -> PageResult:
        filename = _page_filename(page, width, extension)
        destination = self.output_dir / filename
        if destination.is_file() and destination.stat().st_size > 0:
            size = destination.stat().st_size
            self._progress(
                f"[{page:>{width}}/{total}] уже есть ({_human_size(size)})"
            )
            return PageResult(page, filename, "skipped", size)

        if self.delay:
            time.sleep(self.delay * ((page - 1) % max(1, self.workers)))

        part = destination.with_suffix(destination.suffix + ".part")
        note: str | None = None
        try:
            size = self._download_to_file(opaque_url, part)
            os.replace(part, destination)
            if self.include_notes:
                note = self._fetch_note(opaque_url)
            self._progress(
                f"[{page:>{width}}/{total}] готово ({_human_size(size)})"
            )
            return PageResult(page, filename, "downloaded", size, note=note)
        finally:
            if part.exists():
                part.unlink()

    def _download_to_file(self, opaque_url: str, destination: Path) -> int:
        image_url = self.image_url(opaque_url)

        def request_factory() -> Request:
            return Request(
                image_url,
                headers=self._headers(referer=f"{self.base_url}/"),
                method="GET",
            )

        with self._open(request_factory) as response:
            content_type = response.headers.get("Content-Type", "").lower()
            expected_size = _content_length(response.headers.get("Content-Length"))
            first = response.read(1024)
            if _looks_like_error(first, content_type):
                detail = first.decode("utf-8", errors="replace")[:300]
                raise DownloadError(
                    f"вместо изображения получен {content_type or 'текст'}: "
                    f"{detail}"
                )
            with destination.open("wb") as output:
                output.write(first)
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    output.write(chunk)
        size = destination.stat().st_size
        if size == 0:
            raise DownloadError("сервер вернул пустой файл")
        if expected_size is not None and size != expected_size:
            raise DownloadError(
                f"неполный файл: ожидалось {expected_size}, получено {size} байт"
            )
        return size

    def _fetch_note(self, opaque_url: str) -> str | None:
        endpoint = self.note_url(opaque_url)

        def request_factory() -> Request:
            return Request(endpoint, headers=self._headers(), method="GET")

        try:
            with self._open(request_factory) as response:
                result = json.loads(response.read(1024 * 1024))
            value = result.get("value") if isinstance(result, dict) else None
            return str(value) if value else None
        except (DownloadError, UnicodeDecodeError, json.JSONDecodeError):
            return None

    def _progress(self, message: str) -> None:
        with self._print_lock:
            print(message, flush=True)


def _retry_wait(attempt: int, retry_after: str | None) -> float:
    if retry_after:
        try:
            return min(120.0, max(0.0, float(retry_after)))
        except ValueError:
            pass
    return min(30.0, (2**attempt) + random.random())


def _read_error_detail(error: HTTPError) -> str:
    try:
        body = error.read(2048)
        result = json.loads(body)
        return _safe_api_message(result)
    except Exception:
        return ""


def _safe_api_message(result: Any) -> str:
    if not isinstance(result, dict):
        return "неожиданный ответ"
    for key in ("message", "error", "description"):
        value = result.get(key)
        if isinstance(value, str) and value:
            return value[:300]
    return "неожиданный ответ"


def _page_filename(page: int, width: int, extension: str) -> str:
    extension = extension if extension.startswith(".") else f".{extension}"
    safe_extension = re.sub(r"[^A-Za-z0-9.]", "", extension) or ".jpg"
    return f"page_{page:0{width}d}{safe_extension.lower()}"


def _content_length(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _looks_like_error(first: bytes, content_type: str) -> bool:
    if "json" in content_type or "text/html" in content_type:
        return True
    stripped = first.lstrip().lower()
    return stripped.startswith((b"{", b"<!doctype html", b"<html"))


def _human_size(size: int) -> str:
    value = float(size)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if value < 1024 or unit == "ГБ":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} Б"


def write_manifest(
    path: Path,
    viewer: ViewerRequest,
    total_pages: int,
    results: Iterable[PageResult],
) -> None:
    items = list(results)
    manifest = {
        "objectId": viewer.object_id,
        "attributeId": viewer.attribute_id,
        "serialNum": viewer.serial,
        "extension": viewer.extension,
        "totalPages": total_pages,
        "completedPages": sum(
            item.status in ("downloaded", "skipped") for item in items
        ),
        "failedPages": sum(item.status == "error" for item in items),
        "pages": [
            {
                key: value
                for key, value in {
                    "page": item.page,
                    "filename": item.filename,
                    "status": item.status,
                    "size": item.size,
                    "note": item.note,
                    "error": item.error,
                }.items()
                if value is not None
            }
            for item in items
        ],
    }
    path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Скачать страницы документа из доступного вашему аккаунту "
            "просмотрщика el.archive-bryansk.ru"
        )
    )
    parser.add_argument("--object-id", type=int, required=True)
    parser.add_argument("--attribute-id", type=int, required=True)
    parser.add_argument("--serial", type=int, default=1)
    parser.add_argument("--ext", default=".jpg")
    parser.add_argument("--text", default="")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--token",
        help=(
            f"Bearer-токен; безопаснее не указывать и ввести скрыто "
            f"либо задать {TOKEN_ENV}"
        ),
    )
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--delay", type=float, default=0.35)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--retries", type=int, default=5)
    parser.add_argument("--expect-count", type=int)
    parser.add_argument("--first-page", type=int, default=1)
    parser.add_argument("--last-page", type=int)
    parser.add_argument("--notes", action="store_true")
    parser.add_argument("--metadata-only", action="store_true")
    return parser


def validate_args(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    if args.object_id <= 0 or args.attribute_id <= 0:
        parser.error("object-id и attribute-id должны быть положительными")
    if args.serial <= 0:
        parser.error("serial должен быть положительным")
    if not 1 <= args.workers <= 8:
        parser.error("workers должен быть от 1 до 8")
    if args.delay < 0 or args.timeout <= 0 or args.retries < 0:
        parser.error("delay, timeout и retries имеют некорректные значения")
    if args.first_page <= 0:
        parser.error("first-page должен быть положительным")
    if args.last_page is not None and args.last_page < args.first_page:
        parser.error("last-page не может быть меньше first-page")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    validate_args(args, parser)
    try:
        token = resolve_token(args.token)
        output_dir = args.output or Path(
            f"archive_bryansk_{args.object_id}"
        )
        viewer = ViewerRequest(
            object_id=args.object_id,
            attribute_id=args.attribute_id,
            serial=args.serial,
            extension=args.ext,
            text=args.text,
        )
        downloader = ArchiveDownloader(
            base_url=args.base_url,
            token=token,
            output_dir=output_dir,
            workers=args.workers,
            delay=args.delay,
            timeout=args.timeout,
            retries=args.retries,
            include_notes=args.notes,
        )
        urls = downloader.discover(viewer)
        print(f"API вернул страниц: {len(urls)}")
        if args.expect_count is not None and len(urls) != args.expect_count:
            raise DownloadError(
                f"ожидалось {args.expect_count} страниц, API вернул {len(urls)}"
            )
        if args.metadata_only:
            return 0

        last_page = args.last_page or len(urls)
        if args.first_page > len(urls) or last_page > len(urls):
            raise DownloadError(
                f"диапазон страниц выходит за пределы 1–{len(urls)}"
            )
        results = downloader.download_all(
            urls,
            extension=args.ext,
            first_page=args.first_page,
            last_page=last_page,
        )
        manifest_path = output_dir / "manifest.json"
        write_manifest(manifest_path, viewer, len(urls), results)
        failed = [item for item in results if item.status == "error"]
        completed = len(results) - len(failed)
        print(
            f"Завершено: {completed}/{len(results)}; "
            f"manifest: {manifest_path}"
        )
        if failed:
            print(
                "Есть ошибки. Повторите ту же команду: готовые страницы "
                "будут пропущены.",
                file=sys.stderr,
            )
            return 1
        return 0
    except DownloadError as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nОстановлено. Повторный запуск продолжит выгрузку.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
