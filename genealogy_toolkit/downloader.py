from __future__ import annotations

import hashlib
import mimetypes
import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "Chrome/126.0 Safari/537.36 GenealogyEvidenceBot/0.1"
)


@dataclass(frozen=True)
class DownloadResult:
    path: Path
    original_url: str
    effective_url: str
    media_type: str | None
    sha256: str
    size_bytes: int
    fetched_at: str
    resumed: bool


class DownloadError(RuntimeError):
    pass


def hash_file(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def safe_filename(url: str, source_key: str, media_type: str | None = None) -> str:
    parsed = urllib.parse.urlparse(url)
    query = urllib.parse.parse_qs(parsed.query)
    path_hint = query.get("path", [""])[0]
    candidate = Path(path_hint or parsed.path).name
    candidate = urllib.parse.unquote(candidate)
    candidate = re.sub(r"[^0-9A-Za-zА-Яа-яЁё._-]+", "_", candidate).strip("._")
    if not candidate:
        candidate = source_key
    if "." not in candidate and media_type:
        extension = mimetypes.guess_extension(media_type.split(";", 1)[0].strip())
        if extension:
            candidate += extension
    return candidate[:220]


def download(
    url: str,
    output_dir: str | Path,
    source_key: str,
    *,
    timeout: int = 60,
    insecure: bool = False,
    expected_sha256: str | None = None,
    request_headers: dict[str, str] | None = None,
    filename: str | None = None,
) -> DownloadResult:
    safe_source_key = re.sub(r"[^0-9A-Za-zА-Яа-яЁё._-]+", "_", source_key)
    safe_source_key = safe_source_key.strip("._")
    if not safe_source_key:
        raise ValueError("source_key must contain at least one safe character")
    destination_dir = Path(output_dir) / safe_source_key
    destination_dir.mkdir(parents=True, exist_ok=True)
    provisional_name = (
        safe_filename(f"https://local.invalid/{filename}", source_key)
        if filename
        else safe_filename(url, source_key)
    )
    provisional_path = destination_dir / provisional_name
    part_path = provisional_path.with_suffix(provisional_path.suffix + ".part")
    existing = part_path.stat().st_size if part_path.exists() else 0
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "*/*",
    }
    if request_headers:
        headers.update(request_headers)
    if existing:
        headers["Range"] = f"bytes={existing}-"
    request = urllib.request.Request(url, headers=headers)
    context = ssl._create_unverified_context() if insecure else ssl.create_default_context()

    try:
        response = urllib.request.urlopen(request, timeout=timeout, context=context)
    except urllib.error.HTTPError as error:
        raise DownloadError(f"HTTP {error.code} for {url}") from error
    except urllib.error.URLError as error:
        raise DownloadError(f"Cannot download {url}: {error.reason}") from error

    effective_url = response.geturl()
    media_type = response.headers.get_content_type()
    final_path = provisional_path

    response_status = getattr(response, "status", 200)
    resumed = bool(existing and response_status == 206)
    mode = "ab" if resumed else "wb"
    try:
        with part_path.open(mode) as handle:
            while chunk := response.read(1024 * 1024):
                handle.write(chunk)
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        response.close()

    os.replace(part_path, final_path)
    sha256 = hash_file(final_path)
    if expected_sha256 and sha256.lower() != expected_sha256.lower():
        quarantine = final_path.with_suffix(final_path.suffix + ".sha256-mismatch")
        os.replace(final_path, quarantine)
        raise DownloadError(
            f"SHA-256 mismatch for {url}: expected {expected_sha256}, got {sha256}; "
            f"saved as {quarantine}"
        )
    return DownloadResult(
        path=final_path.resolve(),
        original_url=url,
        effective_url=effective_url,
        media_type=media_type,
        sha256=sha256,
        size_bytes=final_path.stat().st_size,
        fetched_at=datetime.now(timezone.utc).isoformat(),
        resumed=resumed,
    )
