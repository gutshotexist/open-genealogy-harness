from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .downloader import hash_file
from .imaging import prepare_document_packet

DEFAULT_API_URL = "https://transkribus.eu/processing/v1"
DEFAULT_RUSSIAN_MODEL_ID = 45595
MAX_IMAGE_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class TranskribusResult:
    text: str
    text_path: Path
    image_path: Path
    metadata_path: Path
    page_xml_path: Path | None
    engine: str
    process_id: int


def _token(value: str | None = None) -> str:
    token = (value or os.environ.get("TRANSKRIBUS_TOKEN", "")).strip()
    if not token:
        raise RuntimeError(
            "Transkribus requires a bearer token in TRANSKRIBUS_TOKEN. "
            "The token is never written to OCR metadata."
        )
    return token


def _request(
    url: str,
    token: str,
    *,
    payload: dict[str, Any] | None = None,
    timeout: int = 60,
) -> bytes:
    data = None
    headers = {
        "Accept": "application/json, application/xml, text/xml",
        "Authorization": f"Bearer {token}",
        "User-Agent": "genealogy-evidence-toolkit/0.3",
    }
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        url,
        data=data,
        headers=headers,
        method="POST" if payload is not None else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")[:2000]
        raise RuntimeError(
            f"Transkribus API returned HTTP {error.code}: {details}"
        ) from error
    except urllib.error.URLError as error:
        raise RuntimeError(f"Transkribus API request failed: {error.reason}") from error


def _request_json(
    url: str,
    token: str,
    *,
    payload: dict[str, Any] | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    raw = _request(url, token, payload=payload, timeout=timeout)
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as error:
        raise RuntimeError(
            f"Transkribus returned invalid JSON: {raw[:500]!r}"
        ) from error
    if not isinstance(value, dict):
        raise RuntimeError("Transkribus returned a non-object JSON response")
    return value


def _response_text(response: dict[str, Any]) -> str:
    content = response.get("content") or {}
    if isinstance(content.get("text"), str) and content["text"].strip():
        return content["text"].strip() + "\n"
    lines: list[str] = []
    for region in content.get("regions") or []:
        for line in region.get("lines") or []:
            text = line.get("text")
            if isinstance(text, str) and text.strip():
                lines.append(text.strip())
    return "\n".join(lines) + ("\n" if lines else "")


def run_transkribus(
    image_path: str | Path,
    output_dir: str | Path,
    *,
    model_id: int = DEFAULT_RUSSIAN_MODEL_ID,
    token: str | None = None,
    api_url: str = DEFAULT_API_URL,
    poll_interval: float = 3.0,
    max_wait: int = 900,
    request_timeout: int = 60,
    force: bool = False,
) -> TranskribusResult:
    source = Path(image_path).resolve()
    destination = Path(output_dir).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    text_path = destination / "transkribus.txt"
    metadata_path = destination / "transkribus_manifest.json"
    response_path = destination / "transkribus_response.json"
    page_xml_path = destination / "transkribus_page.xml"

    if not force and text_path.is_file() and metadata_path.is_file():
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        return TranskribusResult(
            text=text_path.read_text(encoding="utf-8", errors="replace"),
            text_path=text_path,
            image_path=Path(metadata["normalized_image"]),
            metadata_path=metadata_path,
            page_xml_path=page_xml_path if page_xml_path.is_file() else None,
            engine=f"transkribus:{metadata['model_id']}",
            process_id=int(metadata["process_id"]),
        )

    bearer = _token(token)
    packet = prepare_document_packet(
        source,
        destination / "document",
        preset="handwriting",
        deskew=True,
        detect_tables=True,
    )
    normalized = Path(packet["variants"]["normalized"]).resolve()
    image_size = normalized.stat().st_size
    if image_size > MAX_IMAGE_BYTES:
        raise RuntimeError(
            f"Transkribus accepts at most 20 MiB per image; {normalized} is "
            f"{image_size} bytes"
        )

    encoded = base64.b64encode(normalized.read_bytes()).decode("ascii")
    payload = {
        "config": {
            "textRecognition": {
                "htrId": model_id,
                "languageModel": "built-in",
            }
        },
        "image": {"base64": encoded},
    }
    endpoint = api_url.rstrip("/")
    response = _request_json(
        f"{endpoint}/processes",
        bearer,
        payload=payload,
        timeout=request_timeout,
    )
    process_id = int(response["processId"])
    deadline = time.monotonic() + max_wait
    while response.get("status") not in {"FINISHED", "FAILED"}:
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"Transkribus process {process_id} did not finish in {max_wait}s"
            )
        time.sleep(poll_interval)
        response = _request_json(
            f"{endpoint}/processes/{process_id}",
            bearer,
            timeout=request_timeout,
        )
    if response.get("status") != "FINISHED":
        raise RuntimeError(
            f"Transkribus process {process_id} failed: "
            f"{json.dumps(response, ensure_ascii=False)[:2000]}"
        )

    text = _response_text(response)
    text_path.write_text(text, encoding="utf-8")
    response_path.write_text(
        json.dumps(response, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    xml_result: Path | None = None
    try:
        page_xml = _request(
            f"{endpoint}/processes/{process_id}/page",
            bearer,
            timeout=request_timeout,
        )
        page_xml_path.write_bytes(page_xml)
        xml_result = page_xml_path
    except RuntimeError:
        xml_result = None

    metadata = {
        "version": 1,
        "engine": "transkribus",
        "api_url": endpoint,
        "model_id": model_id,
        "model_name": (
            "Russian Generic Handwriting 2"
            if model_id == DEFAULT_RUSSIAN_MODEL_ID
            else None
        ),
        "model_url": "https://www.transkribus.org/model/russian-generic-handwriting",
        "process_id": process_id,
        "source_image": str(source),
        "normalized_image": str(normalized),
        "normalized_sha256": hash_file(normalized),
        "document_manifest": packet["manifest_path"],
        "response_path": str(response_path),
        "page_xml_path": str(xml_result) if xml_result else None,
        "credential_source": "TRANSKRIBUS_TOKEN",
        "credential_persisted": False,
    }
    metadata_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return TranskribusResult(
        text=text,
        text_path=text_path,
        image_path=normalized,
        metadata_path=metadata_path,
        page_xml_path=xml_result,
        engine=f"transkribus:{model_id}",
        process_id=process_id,
    )
