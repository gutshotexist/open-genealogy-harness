from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw, ImageFont

from genealogy_toolkit.browser import BrowserClient, safe_session_name
from genealogy_toolkit.capsolver import (
    CapSolverClient,
    CapSolverNeedsInput,
    solution_clicks,
)
from genealogy_toolkit.db import (
    add_document,
    connect,
    database_stats,
    import_seed,
    initialize,
    record_ocr_page,
    search,
)
from genealogy_toolkit.downloader import hash_file, safe_filename
from genealogy_toolkit.imaging import (
    create_vision_packet,
    label_region,
    ordered_clicks,
    prepare_document_packet,
    segment_regions,
)
from genealogy_toolkit.inventory import inventory_archive
from genealogy_toolkit.jobs import run_worker
from genealogy_toolkit.local_htr import _executable, _merge_segmented_lines
from genealogy_toolkit.ocr import OCRResult, ocr_path, parse_pages
from genealogy_toolkit.queue import (
    claim_next_job,
    enqueue_job,
    fail_job,
    queue_stats,
    retry_jobs,
    set_queue_paused,
)
from genealogy_toolkit.review import (
    create_review_fact,
    get_review_document,
    list_review_documents,
    review_counts,
    save_review,
)
from genealogy_toolkit.server import ReviewRequestHandler, serve

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SEED_PATH = PROJECT_ROOT / "examples" / "demo_seed.json"


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.connection = connect(self.root / "test.sqlite3")
        initialize(self.connection)

    def tearDown(self) -> None:
        self.connection.close()
        self.temporary.cleanup()

    def test_seed_is_idempotent_and_searches_entity_labels(self) -> None:
        payload = json.loads(SEED_PATH.read_text(encoding="utf-8"))
        import_seed(self.connection, payload)
        first = database_stats(self.connection)
        import_seed(self.connection, payload)
        second = database_stats(self.connection)

        self.assertEqual(first, second)
        self.assertEqual(first["people"], 6)
        self.assertEqual(first["claims"], 9)
        matches = search(self.connection, "Орлов Никольское")
        keys = {match["entity_key"] for match in matches}
        self.assertIn("anna-birthplace", keys)
        self.assertIn("pyotr-residence", keys)

    def test_ocr_page_is_searchable(self) -> None:
        source = self.root / "note.txt"
        source.write_text("Пётр Иванович Орлов, Никольское", encoding="utf-8")
        digest = hash_file(source)
        document_id = add_document(
            self.connection,
            external_key="document-note",
            local_path=str(source),
            sha256=digest,
            size_bytes=source.stat().st_size,
        )
        record_ocr_page(
            self.connection,
            document_id=document_id,
            page_number=0,
            engine="text",
            language=None,
            preset="native",
            text=source.read_text(encoding="utf-8"),
            mean_confidence=100.0,
            text_path=str(source),
            image_path=None,
        )
        self.connection.commit()

        matches = search(self.connection, "Пётр Никольское")
        self.assertEqual(matches[0]["entity_type"], "ocr")
        self.assertEqual(matches[0]["entity_key"], "document-note:0:text:native")

    def test_archive_inventory_is_idempotent_and_queues_binary_ocr(self) -> None:
        archive = self.root / "archive" / "nikolskoe_1861_metric"
        archive.mkdir(parents=True)
        first = archive / "0001.jpg"
        second = archive / "0002.png"
        Image.new("RGB", (80, 60), "white").save(first)
        Image.new("RGB", (80, 60), "white").save(second)

        initial = inventory_archive(self.connection, [archive])
        repeated = inventory_archive(self.connection, [archive])

        self.assertEqual(initial.discovered, 2)
        self.assertEqual(initial.added, 2)
        self.assertEqual(initial.queued, 2)
        self.assertEqual(repeated.added, 0)
        self.assertEqual(repeated.unchanged, 2)
        self.assertEqual(repeated.queue_existing, 2)
        self.assertEqual(
            self.connection.execute(
                "SELECT COUNT(*) FROM archive_files"
            ).fetchone()[0],
            2,
        )
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],
            2,
        )

    def test_queue_pause_retry_and_attempt_limit(self) -> None:
        job_id, created = enqueue_job(
            self.connection,
            "test",
            {"value": 1},
            unique_key="test:one",
            max_attempts=2,
        )
        self.connection.commit()
        self.assertTrue(created)

        set_queue_paused(self.connection, True)
        self.connection.commit()
        self.assertIsNone(claim_next_job(self.connection, "worker"))

        set_queue_paused(self.connection, False)
        self.connection.commit()
        job = claim_next_job(self.connection, "worker")
        self.assertIsNotNone(job)
        self.assertEqual(job.id, job_id)
        status = fail_job(self.connection, job_id, "temporary")
        self.connection.commit()
        self.assertEqual(status, "retry_wait")

        retry_jobs(self.connection, job_id=job_id)
        self.connection.commit()
        retried = claim_next_job(self.connection, "worker")
        self.assertEqual(retried.attempts, 1)
        self.assertIn("running", queue_stats(self.connection)["counts"])

    def test_persistent_worker_waits_for_queue_resume(self) -> None:
        enqueue_job(
            self.connection,
            "unsupported-test-kind",
            {},
            unique_key="test:pause-resume",
        )
        set_queue_paused(self.connection, True)
        self.connection.commit()
        result: dict[str, int] = {}

        def work() -> None:
            with connect(self.root / "test.sqlite3") as worker_connection:
                result.update(
                    run_worker(
                        worker_connection,
                        limit=1,
                        poll_seconds=0.02,
                    )
                )

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        time.sleep(0.1)
        self.assertTrue(thread.is_alive())

        set_queue_paused(self.connection, False)
        self.connection.commit()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result["needs_input"], 1)

    def test_review_correction_is_indexed_and_fact_is_created(self) -> None:
        source = self.root / "scan.jpg"
        Image.new("RGB", (80, 60), "white").save(source)
        document_id = add_document(
            self.connection,
            external_key="review-document",
            local_path=str(source),
            sha256=hash_file(source),
            size_bytes=source.stat().st_size,
            media_type="image/jpeg",
        )
        ocr_id = record_ocr_page(
            self.connection,
            document_id=document_id,
            page_number=0,
            engine="local-trocr",
            language="rus",
            preset="handwriting",
            text="Птер Иванович",
            mean_confidence=None,
            text_path=None,
            image_path=str(source),
        )
        self.connection.commit()

        detail = get_review_document(self.connection, document_id)
        self.assertEqual(detail["ocr"]["id"], ocr_id)
        save_review(
            self.connection,
            document_id,
            ocr_page_id=ocr_id,
            status="corrected",
            corrected_text="Пётр Иванович Орлов",
            notes="Исправлено по скану",
        )
        self.assertEqual(review_counts(self.connection)["done"], 1)
        self.assertEqual(
            list_review_documents(
                self.connection, status="done", limit=10
            )[0]["id"],
            document_id,
        )
        self.assertEqual(search(self.connection, "Пётр Орлов")[0]["entity_type"], "ocr")

        fact = create_review_fact(
            self.connection,
            document_id,
            {
                "predicate": "mentions_person",
                "value": "Пётр Иванович Орлов",
                "confidence": "documented",
            },
        )
        self.assertGreater(fact["claim_id"], 0)


class IntegrationTests(unittest.TestCase):
    def test_capsolver_async_task_and_click_rects(self) -> None:
        replies = [
            {"errorId": 0, "taskId": "task-1", "status": "idle"},
            {
                "errorId": 0,
                "status": "ready",
                "solution": {
                    "token": "solved-token",
                    "rects": [{"x1": 10, "y1": 20, "x2": 30, "y2": 60}],
                },
            },
        ]
        requests: list[dict[str, object]] = []

        class Response:
            def __init__(self, payload: dict[str, object]) -> None:
                self.payload = payload

            def __enter__(self) -> "Response":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def read(self) -> bytes:
                return json.dumps(self.payload).encode("utf-8")

        def fake_urlopen(request: urllib.request.Request, **_: object) -> Response:
            requests.append(json.loads(request.data or b"{}"))
            return Response(replies.pop(0))

        client = CapSolverClient(api_key="test-secret", timeout=10)
        with (
            mock.patch("urllib.request.urlopen", side_effect=fake_urlopen),
            mock.patch("time.sleep"),
        ):
            result = client.solve_turnstile(
                "https://example.test/archive",
                "site-key",
            )

        self.assertEqual(result["solution"]["token"], "solved-token")
        self.assertEqual(
            solution_clicks(result),
            [{"order": 1, "x": 20.0, "y": 40.0}],
        )
        self.assertEqual(requests[0]["task"]["type"], "AntiTurnstileTaskProxyLess")
        self.assertEqual(requests[1]["taskId"], "task-1")

    def test_capsolver_missing_input_is_explicit(self) -> None:
        client = CapSolverClient(api_key="test-secret")
        with self.assertRaises(CapSolverNeedsInput):
            client.solve_vision(
                PROJECT_ROOT / "README.md",
                module="slider_1",
            )

    def test_review_http_api_and_range_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            db_path = root / "server.sqlite3"
            static_root = root / "dist"
            static_root.mkdir()
            (static_root / "index.html").write_text(
                "<!doctype html><title>Review</title>",
                encoding="utf-8",
            )
            image_path = root / "scan.jpg"
            Image.new("RGB", (80, 60), "white").save(image_path)
            with connect(db_path) as connection:
                initialize(connection)
                document_id = add_document(
                    connection,
                    external_key="server-document",
                    local_path=str(image_path),
                    sha256=hash_file(image_path),
                    size_bytes=image_path.stat().st_size,
                    media_type="image/jpeg",
                )
                record_ocr_page(
                    connection,
                    document_id=document_id,
                    page_number=0,
                    engine="test",
                    language="rus",
                    preset="print",
                    text="Пётр Иванович Орлов",
                    mean_confidence=90.0,
                    text_path=None,
                    image_path=str(image_path),
                )
                connection.commit()

            handler = type(
                "TestReviewRequestHandler",
                (ReviewRequestHandler,),
                {
                    "db_path": db_path,
                    "static_root": static_root,
                    "log_message": lambda *args: None,
                },
            )
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                with urllib.request.urlopen(f"{base}/api/health") as response:
                    self.assertEqual(json.load(response), {"ok": True})
                with urllib.request.urlopen(
                    f"{base}/api/documents/{document_id}"
                ) as response:
                    detail = json.load(response)
                    self.assertEqual(detail["display_text"], "Пётр Иванович Орлов")
                request = urllib.request.Request(
                    f"{base}/api/files/{document_id}",
                    headers={"Range": "bytes=0-9"},
                )
                with urllib.request.urlopen(request) as response:
                    self.assertEqual(response.status, 206)
                    self.assertEqual(len(response.read()), 10)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


class OCRTests(unittest.TestCase):
    def test_local_htr_keeps_virtualenv_python_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            link = Path(temporary) / "python"
            link.symlink_to(sys.executable)

            selected = _executable(link, link, "test Python")

            self.assertEqual(selected, link.absolute())
            self.assertNotEqual(selected, link.resolve())

    def test_local_htr_merges_cursive_fragments_inside_table_column(self) -> None:
        fragments = [
            {
                "source_index": 1,
                "source_id": None,
                "boundary": [],
                "bbox": [120, 80, 220, 112],
                "baseline_y": 105.0,
            },
            {
                "source_index": 2,
                "source_id": None,
                "boundary": [],
                "bbox": [310, 78, 530, 115],
                "baseline_y": 106.0,
            },
            {
                "source_index": 3,
                "source_id": None,
                "boundary": [],
                "bbox": [690, 82, 780, 116],
                "baseline_y": 107.0,
            },
            {
                "source_index": 4,
                "source_id": None,
                "boundary": [],
                "bbox": [840, 81, 960, 115],
                "baseline_y": 106.0,
            },
        ]
        merged = _merge_segmented_lines(
            fragments,
            width=1000,
            height=300,
            rows=[{"y": 80, "height": 40}],
            vertical_lines=[20, 800],
        )

        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["source_indices"], [1, 2, 3])
        self.assertEqual(merged[0]["bbox"][0:3:2], [20, 800])
        self.assertEqual(merged[1]["source_indices"], [4])

    def test_native_text_ingestion_and_page_ranges(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.md"
            source.write_text("# Орлов\nАнна Петровна", encoding="utf-8")
            results = ocr_path(source, root / "cache")

            self.assertEqual(len(results), 1)
            self.assertEqual(results[0].engine, "text")
            self.assertIn("Анна", results[0].text)
            self.assertEqual(parse_pages("1,3-5", total=8), [1, 3, 4, 5])

    def test_raster_table_routes_to_tesseract_ensemble(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "table.png"
            image = Image.new("RGB", (800, 260), "white")
            draw = ImageDraw.Draw(image)
            font = ImageFont.truetype("DejaVuSans.ttf", 38)
            draw.rectangle((10, 10, 790, 250), outline="black", width=3)
            draw.line((10, 125, 790, 125), fill="black", width=3)
            draw.line((400, 10, 400, 250), fill="black", width=3)
            draw.text((35, 45), "PETR ORLOV", fill="black", font=font)
            draw.text((450, 165), "1886", fill="black", font=font)
            image.save(source)
            text_path = root / "kraken.txt"
            text_path.write_text("PETR ORLOV 1886\n", encoding="utf-8")
            metadata_path = root / "kraken_manifest.json"
            metadata_path.write_text("{}\n", encoding="utf-8")
            fake = mock.Mock(
                engine="kraken-party",
                text=text_path.read_text(encoding="utf-8"),
                text_path=text_path,
                image_path=source,
                metadata_path=metadata_path,
            )

            ensemble_result = OCRResult(
                page_number=0,
                engine="tesseract-ensemble",
                language="eng",
                preset="table",
                text=fake.text,
                mean_confidence=91.0,
                text_path=text_path,
                image_path=source,
            )
            with mock.patch(
                "genealogy_toolkit.ocr._ensemble_ocr_image",
                return_value=ensemble_result,
            ) as ensemble, mock.patch("genealogy_toolkit.ocr.run_kraken") as kraken:
                results = ocr_path(
                    source,
                    root / "cache",
                    language="eng",
                    preset="table",
                    ensemble=True,
                )

            self.assertEqual(results[0].engine, "tesseract-ensemble")
            self.assertEqual(results[0].preset, "table")
            ensemble.assert_called_once()
            kraken.assert_not_called()

    def test_handwriting_defaults_to_local_trocr(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "handwriting.png"
            Image.new("RGB", (400, 120), "white").save(source)
            text_path = root / "local_htr.txt"
            text_path.write_text("Орлов Пётр Иванович\n", encoding="utf-8")
            metadata_path = root / "local_htr_manifest.json"
            metadata_path.write_text("{}\n", encoding="utf-8")
            fake = mock.Mock(
                engine="local-trocr",
                text=text_path.read_text(encoding="utf-8"),
                text_path=text_path,
                image_path=source,
                metadata_path=metadata_path,
                mean_confidence=None,
            )

            with mock.patch(
                "genealogy_toolkit.ocr.run_local_htr", return_value=fake
            ) as run, mock.patch("genealogy_toolkit.ocr.run_kraken") as kraken:
                results = ocr_path(source, root / "cache", preset="handwriting")

            self.assertEqual(results[0].engine, "local-trocr")
            self.assertIn("Орлов Пётр", results[0].text)
            self.assertEqual(run.call_args.kwargs["engine"], "trocr")
            kraken.assert_not_called()

    def test_kraken_engine_is_explicit_opt_in(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "handwriting.png"
            Image.new("RGB", (400, 120), "white").save(source)
            text_path = root / "kraken.txt"
            text_path.write_text("Орлов Пётр Иванович\n", encoding="utf-8")
            metadata_path = root / "kraken_manifest.json"
            metadata_path.write_text("{}\n", encoding="utf-8")
            fake = mock.Mock(
                engine="kraken-party",
                text=text_path.read_text(encoding="utf-8"),
                text_path=text_path,
                image_path=source,
                metadata_path=metadata_path,
            )

            with mock.patch(
                "genealogy_toolkit.ocr.run_kraken", return_value=fake
            ) as run:
                results = ocr_path(
                    source,
                    root / "cache",
                    preset="handwriting",
                    htr_engine="kraken",
                )

            self.assertEqual(results[0].engine, "kraken-party")
            self.assertIn("Орлов Пётр", results[0].text)
            self.assertFalse(run.call_args.kwargs["force"])

    def test_handwriting_routes_to_kraken_without_tesseract_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "handwriting.png"
            Image.new("RGB", (400, 120), "white").save(source)
            model = root / "model.safetensors"
            model.write_bytes(b"test model")
            binary = root / "kraken"
            binary.write_text("#!/bin/sh\n", encoding="utf-8")
            binary.chmod(0o755)

            def fake_run(command, **kwargs):
                if "--version" in command:
                    return mock.Mock(returncode=0, stdout="kraken, version test\n", stderr="")
                output = Path(command[command.index("-i") + 2])
                output.write_text("Орлов Пётр Иванович\n", encoding="utf-8")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch(
                "genealogy_toolkit.htr.subprocess.run", side_effect=fake_run
            ) as run:
                results = ocr_path(
                    source,
                    root / "cache",
                    preset="handwriting",
                    htr_engine="kraken",
                    kraken_model=model,
                    kraken_binary=binary,
                )

            self.assertEqual(results[0].engine, "kraken-party")
            self.assertIn("Орлов Пётр", results[0].text)
            command = run.call_args_list[0].args[0]
            self.assertIn("segment", command)
            self.assertIn("ocr", command)
            self.assertNotIn("tesseract", command)

    def test_handwriting_requires_a_kraken_model(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "handwriting.png"
            Image.new("RGB", (100, 50), "white").save(source)
            binary = root / "kraken"
            binary.write_text("#!/bin/sh\n", encoding="utf-8")
            binary.chmod(0o755)

            with self.assertRaisesRegex(RuntimeError, "recognition model"):
                ocr_path(
                    source,
                    root / "cache",
                    preset="handwriting",
                    htr_engine="kraken",
                    kraken_model=root / "missing.safetensors",
                    kraken_binary=binary,
                )

    def test_unknown_raster_engine_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "handwriting.png"
            Image.new("RGB", (400, 120), "white").save(source)

            for engine in ("transkribus", "tesseract"):
                with self.subTest(engine=engine), self.assertRaisesRegex(
                    ValueError, "Unknown HTR engine"
                ):
                    ocr_path(
                        source,
                        root / "cache",
                        preset="handwriting",
                        htr_engine=engine,
                    )

    def test_native_text_does_not_invoke_kraken(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.txt"
            source.write_text("Пётр Иванович Орлов", encoding="utf-8")

            with mock.patch("genealogy_toolkit.ocr.run_kraken") as run:
                results = ocr_path(
                    source,
                    root / "cache",
                )

            self.assertEqual(results[0].engine, "text")
            run.assert_not_called()


class ImagingTests(unittest.TestCase):
    def _sample_image(self, path: Path) -> None:
        image = Image.new("RGB", (320, 120), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((20, 25, 70, 90), fill="black")
        draw.rectangle((125, 20, 175, 85), fill="black")
        draw.rectangle((230, 30, 285, 95), fill="black")
        image.save(path)

    def test_segmentation_labeling_and_click_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "symbols.png"
            self._sample_image(source)

            _, regions = segment_regions(source)
            self.assertEqual(len(regions), 3)

            manifest_path = create_vision_packet(
                source, root / "packet", kind="captcha", segment=True
            )
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["regions"]), 3)

            first, second = manifest["regions"][0:2]
            label_region(
                manifest_path,
                first["id"],
                label="Б",
                order=2,
                confidence=0.9,
            )
            label_region(
                manifest_path,
                second["id"],
                label="А",
                order=1,
                confidence=0.95,
            )
            clicks = ordered_clicks(manifest_path)
            self.assertEqual([click["order"] for click in clicks], [1, 2])
            self.assertEqual([click["label"] for click in clicks], ["А", "Б"])

    def test_document_packet_detects_table_and_text_bands(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "document.png"
            image = Image.new("RGB", (600, 300), "white")
            draw = ImageDraw.Draw(image)
            for y in (10, 145, 290):
                draw.line((8, y, 592, y), fill="black", width=3)
            for x in (8, 300, 592):
                draw.line((x, 10, x, 290), fill="black", width=3)
            for y in (55, 190):
                draw.rectangle((35, y, 110, y + 18), fill="black")
                draw.rectangle((145, y, 215, y + 18), fill="black")
                draw.rectangle((335, y, 390, y + 18), fill="black")
            image.save(source)

            packet = prepare_document_packet(
                source, root / "packet", preset="table"
            )
            self.assertTrue(Path(packet["manifest_path"]).exists())
            self.assertGreaterEqual(
                len(packet["table"]["horizontal_lines"]), 2
            )
            self.assertGreaterEqual(len(packet["table"]["vertical_lines"]), 2)
            self.assertGreaterEqual(len(packet["table"]["cells"]), 1)
            self.assertGreaterEqual(len(packet["rows"]), 1)


class DownloaderTests(unittest.TestCase):
    def test_safe_filename_uses_embedded_archive_path(self) -> None:
        url = (
            "https://example.invalid/images?id=1&"
            "path=TV%2F011%2F568877_021%2F00000506.jpg"
        )
        self.assertEqual(safe_filename(url, "ivan"), "00000506.jpg")


class ServerTests(unittest.TestCase):
    def test_legacy_review_api_refuses_non_loopback_host(self) -> None:
        with self.assertRaisesRegex(ValueError, "local-only"):
            serve(":memory:", host="0.0.0.0")


class BrowserTests(unittest.TestCase):
    def test_session_paths_are_isolated_and_private(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            client = BrowserClient(
                "../../Орлов browser",
                Path(temporary) / "browser",
                executable="/bin/echo",
                allowed_domains="example.com",
            )
            self.assertEqual(client.session, "Орлов-browser")
            self.assertTrue(client.profile_path.is_relative_to(Path(temporary)))
            self.assertEqual(client.profile_path.stat().st_mode & 0o777, 0o700)
            command = client._command(["open", "https://example.com"])
            self.assertIn("--profile", command)
            self.assertIn("--allowed-domains", command)
            self.assertNotIn("..", str(client.profile_path))

    def test_safe_session_rejects_empty_name(self) -> None:
        with self.assertRaises(ValueError):
            safe_session_name("///")

    def test_authenticated_headers_only_include_matching_cookies(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            client = BrowserClient(
                "auth-test",
                Path(temporary) / "browser",
                executable="/bin/echo",
            )
            cookie_payload = json.dumps(
                {
                    "data": {
                        "cookies": [
                            {
                                "name": "session",
                                "value": "secret",
                                "domain": ".example.com",
                                "path": "/archive",
                                "secure": True,
                            },
                            {
                                "name": "foreign",
                                "value": "exclude",
                                "domain": ".other.test",
                                "path": "/",
                                "secure": False,
                            },
                        ]
                    }
                }
            )
            with mock.patch.object(
                client,
                "run",
                side_effect=[
                    cookie_payload,
                    "https://example.com/archive/card",
                    "Browser Test Agent",
                ],
            ):
                headers = client.request_headers(
                    "https://files.example.com/archive/image.jpg"
                )
            self.assertEqual(headers["Cookie"], "session=secret")
            self.assertNotIn("exclude", headers["Cookie"])
            self.assertEqual(headers["User-Agent"], "Browser Test Agent")


if __name__ == "__main__":
    unittest.main()
