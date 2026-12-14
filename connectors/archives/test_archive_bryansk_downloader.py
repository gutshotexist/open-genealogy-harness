from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from archive_bryansk_downloader import (
    ArchiveDownloader,
    ViewerRequest,
    normalize_token,
    write_manifest,
)

JPEG = b"\xff\xd8mock-jpeg-data\xff\xd9"
OPAQUE_URLS = ["alpha beta/1=", "second+page/2=", "third/page/3="]


class MockArchiveHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path != "/private_api/get-viewer-file-data":
            self.send_error(404)
            return
        content_length = int(self.headers["Content-Length"])
        payload = json.loads(self.rfile.read(content_length))
        expected = {
            "objectIds": [100000001],
            "attributes": [3596],
            "ext": ".jpg",
            "serialNum": 1,
            "text": "",
        }
        if payload != expected or self.headers.get("Authorization") != "Bearer test.token":
            self.send_error(400)
            return
        self._json(
            {"success": True, "value": {"urls": OPAQUE_URLS}},
            status=202,
        )

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        opaque_url = query.get("url", [None])[0]
        if self.headers.get("Authorization") != "Bearer test.token":
            self.send_error(401)
            return
        if parsed.path == "/site/private/imageViewer/image":
            if opaque_url not in OPAQUE_URLS:
                self.send_error(404)
                return
            body = JPEG + opaque_url.encode()
            self.send_response(202)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/private_api/image-note":
            self._json(
                {"success": True, "value": f"Лист {OPAQUE_URLS.index(opaque_url) + 1}"},
                status=202,
            )
            return
        self.send_error(404)

    def _json(self, value: object, *, status: int) -> None:
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


class DownloaderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), MockArchiveHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        host, port = cls.server.server_address
        cls.base_url = f"http://{host}:{port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def test_discovers_and_downloads_all_pages_with_notes_and_resume(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            downloader = ArchiveDownloader(
                base_url=self.base_url,
                token="Bearer test.token",
                output_dir=output,
                workers=2,
                delay=0,
                timeout=2,
                retries=0,
                include_notes=True,
            )
            viewer = ViewerRequest(100000001, 3596)
            urls = downloader.discover(viewer)
            self.assertEqual(urls, OPAQUE_URLS)

            results = downloader.download_all(urls, extension=".jpg")
            self.assertEqual([item.status for item in results], ["downloaded"] * 3)
            self.assertEqual([item.note for item in results], ["Лист 1", "Лист 2", "Лист 3"])
            self.assertEqual(
                (output / "page_0001.jpg").read_bytes(),
                JPEG + OPAQUE_URLS[0].encode(),
            )

            resumed = downloader.download_all(urls, extension=".jpg")
            self.assertEqual([item.status for item in resumed], ["skipped"] * 3)

            manifest = output / "manifest.json"
            write_manifest(manifest, viewer, len(urls), results)
            saved = json.loads(manifest.read_text())
            self.assertEqual(saved["completedPages"], 3)
            self.assertNotIn("urls", saved)
            self.assertNotIn("token", saved)

    def test_token_normalization(self) -> None:
        self.assertEqual(normalize_token(" Bearer abc.def-123 "), "abc.def-123")


if __name__ == "__main__":
    unittest.main()
