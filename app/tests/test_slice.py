"""Transport/state regressions only. Fixtures are not inventory or calibration data."""
import asyncio
import io
import json
import tempfile
import unittest
import zipfile
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from library_claim.live import LiveBridge, live_config, safe_live_error, create_live_client
from library_claim.packet import Book, ClaimPacket, compute_totals
from library_claim.server import create_app
from library_claim.store import Conflict, Store


def jpeg():
    output = io.BytesIO()
    Image.new("RGB", (8, 8)).save(output, "JPEG")
    return output.getvalue()


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name))
        self.sid = self.store.create()["packet"]["sweep"]["id"]

    def tearDown(self):
        self.temp.cleanup()

    def observe(self):
        frame = self.store.save_frame(self.sid, jpeg())
        return self.store.apply(self.sid, "add", 0, "observe", {"kind": "book", "basis": "visual", "frame_ref": frame["ref"], "fields": {"title": "uncorrected"}}, actor="manual")

    def test_correction_survives_reload_export_and_keeps_evidence(self):
        result = self.observe()
        quote = "The title should be corrected"
        turn = self.store.append_turn(self.sid, "user", quote)
        self.store.apply(self.sid, "correction", 1, "correct", {"record_id": result["record_id"], "fields": {"title": "corrected"}, "quote": quote}, actor="voice", source_turn_id=turn)
        reloaded = Store(Path(self.temp.name))
        with zipfile.ZipFile(io.BytesIO(reloaded.export(self.sid))) as archive:
            packet = json.loads(archive.read("packet.json"))
            self.assertEqual(packet["books"][0]["title"], "corrected")
            self.assertEqual(packet["amendments"][0]["before"], {"title": "uncorrected"})
            self.assertEqual(packet["amendments"][0]["source_turn_id"], turn)
            self.assertEqual(archive.read(packet["frames"][0]["saved_path"]), jpeg())
            self.assertEqual(packet["totals"]["book_count"], 1)
            self.assertIsNone(packet["books"][0]["replacement_cost"]["amount"])
            self.assertIsNone(packet["room"]["floor_area_m2"])

    def test_stale_result_cannot_overwrite_correction(self):
        result = self.observe()
        edit = {"record_id": result["record_id"], "fields": {"title": "new"}}
        self.store.apply(self.sid, "new", 1, "correct", edit, actor="manual")
        with self.assertRaises(Conflict):
            self.store.apply(self.sid, "late", 1, "correct", {**edit, "fields": {"title": "old"}}, actor="manual")
        self.assertEqual(self.store.state(self.sid)["packet"]["books"][0]["title"], "new")

    def test_duplicate_operation_is_idempotent(self):
        first = self.observe()
        repeat = self.store.apply(self.sid, "add", 0, "observe", {}, actor="manual")
        self.assertEqual(first, repeat)
        self.assertEqual(len(self.store.state(self.sid)["packet"]["books"]), 1)

    def test_bad_quote_does_not_modify_record(self):
        result = self.observe()
        turn = self.store.append_turn(self.sid, "user", "No correction requested")
        with self.assertRaises(ValueError):
            self.store.apply(self.sid, "bad", 1, "correct", {"record_id": result["record_id"], "fields": {"title": "wrong"}, "quote": "fabricated quote"}, actor="voice", source_turn_id=turn)
        self.assertEqual(self.store.state(self.sid)["revision"], 1)

    def test_wrong_sweep_frame_and_unimplemented_fields_rejected(self):
        other = self.store.create()["packet"]["sweep"]["id"]
        frame = self.store.save_frame(other, jpeg())
        with self.assertRaises(ValueError):
            self.store.apply(self.sid, "foreign", 0, "observe", {"kind": "book", "basis": "visual", "frame_ref": frame["ref"], "fields": {"title": ""}}, actor="manual")
        with self.assertRaises(ValueError):
            self.store.apply(self.sid, "price", 0, "observe", {"kind": "book", "basis": "user", "fields": {"replacement_cost": {"amount": 1}}}, actor="manual")
        self.assertEqual(self.store.state(self.sid)["revision"], 0)

    def test_changed_evidence_blocks_export(self):
        self.observe()
        ref = self.store.state(self.sid)["packet"]["frames"][0]["ref"]
        self.store.frame_path(self.sid, ref).write_bytes(b"modified")
        with self.assertRaises(ValueError):
            self.store.export(self.sid)

    def test_invalid_image_is_not_saved(self):
        with self.assertRaises(ValueError):
            self.store.save_frame(self.sid, b"not an image")
        self.assertEqual(self.store.state(self.sid)["recent_frames"], [])

    def test_full_transcript_export(self):
        for n in range(85):
            self.store.append_turn(self.sid, "user", str(n))
        with zipfile.ZipFile(io.BytesIO(self.store.export(self.sid))) as archive:
            self.assertEqual(len(json.loads(archive.read("transcript.json"))), 85)


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = create_app(self.temp.name)
        self.client = TestClient(self.app, headers={"origin": "http://127.0.0.1:4180"})

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    def test_local_flow_and_manual_correction(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        state = self.client.post("/api/sweeps", json={}).json()
        sid = state["packet"]["sweep"]["id"]
        base = f"/api/sweeps/{sid}"
        frame = self.client.post(base + "/frames", content=jpeg()).json()
        created = self.client.post(base + "/edits", json={"operation_id": "one", "expected_revision": 0, "action": "observe", "args": {"kind": "book", "basis": "visual", "frame_ref": frame["ref"], "fields": {"title": "before"}}})
        self.assertEqual(created.status_code, 200)
        rid = created.json()["record_id"]
        correction = {"operation_id": "two", "expected_revision": 1, "action": "correct", "args": {"record_id": rid, "fields": {"title": "after"}}}
        self.assertEqual(self.client.post(base + "/edits", json=correction).status_code, 200)
        correction["operation_id"] = "stale"
        self.assertEqual(self.client.post(base + "/edits", json=correction).status_code, 409)
        self.assertEqual(self.client.get(base).json()["packet"]["books"][0]["title"], "after")
        with zipfile.ZipFile(io.BytesIO(self.client.get(base + "/export").content)) as archive:
            self.assertEqual(json.loads(archive.read("packet.json"))["books"][0]["title"], "after")

    def test_cross_origin_write_rejected(self):
        response = self.client.post("/api/sweeps", json={}, headers={"origin": "https://other.invalid"})
        self.assertEqual(response.status_code, 403)

    def test_javascript_mime_ignores_windows_registry_associations(self):
        with patch('mimetypes.guess_type', return_value=('text/plain', None)):
            for name in ('app.js', 'capture-worklet.js'):
                response = self.client.get('/static/' + name)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers['content-type'], 'text/javascript; charset=utf-8')

    def test_missing_key_live_connection_reports_configuration(self):
        sid = self.client.post("/api/sweeps", json={}).json()["packet"]["sweep"]["id"]
        with patch.dict("os.environ", {}, clear=True):
            with self.client.websocket_connect(f"/api/sweeps/{sid}/live") as ws:
                self.assertEqual(ws.receive_json()["type"], "state")
                self.assertIn("GOOGLE_API_KEY", ws.receive_json()["message"])


class StopFakePeer(Exception):
    pass


class VoiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_finalized_spoken_correction_uses_same_export_path(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            sid = store.create()["packet"]["sweep"]["id"]
            observed = store.apply(sid, "add", 0, "observe", {"kind": "book", "basis": "user", "fields": {"title": "before"}}, actor="manual")
            sent, publications, responses = [], [], []

            class Browser:
                async def send_json(self, message): sent.append(message)

            async def publish(sweep): publications.append(store.state(sweep))

            bridge = LiveBridge(Browser(), store, sid, publish)
            quote = "Correct that title to after"
            chunk = NS(text=quote, finished=True)
            call = NS(id="voice-call", name="correct_inventory", args={"record_id": observed["record_id"], "fields": {"title": "after"}, "quote": quote, "expected_revision": 1})
            content = NS(interrupted=False, input_transcription=chunk, output_transcription=None, model_turn=None, turn_complete=False)

            class Peer:
                async def receive(self):
                    yield NS(server_content=content, tool_call=NS(function_calls=[call]), go_away=None)
                    raise StopFakePeer()

                async def send_tool_response(self, **response): responses.append(response)

            with self.assertRaises(StopFakePeer):
                await bridge.model_output(Peer())
            self.assertTrue(responses[0]["function_responses"][0].response["ok"])
            self.assertEqual(publications[-1]["packet"]["books"][0]["title"], "after")
            self.assertEqual(sent[-1]["type"], "saved")
            with zipfile.ZipFile(io.BytesIO(store.export(sid))) as archive:
                packet = json.loads(archive.read("packet.json"))
                self.assertEqual(packet["books"][0]["title"], "after")
                self.assertEqual(packet["amendments"][0]["quote"], quote)

    async def test_sdk_configuration_constructs_without_credentials(self):
        self.assertEqual(live_config().response_modalities, ["AUDIO"])


class TotalsTests(unittest.TestCase):
    def test_live_client_explicitly_uses_beta_endpoint(self):
        with patch('library_claim.live.genai.Client') as client:
            create_live_client()
            self.assertEqual(client.call_args.kwargs['http_options'].api_version, 'v1beta')
            self.assertFalse(client.call_args.kwargs['vertexai'])

    def test_handshake_status_is_reported_without_response_body(self):
        from websockets.exceptions import InvalidStatus
        error = InvalidStatus(NS(status_code=403, body=b'private-response'))
        message = safe_live_error(error, 'Gemini session setup')
        self.assertIn('HTTP 403', message)
        self.assertIn('permission', message)
        self.assertNotIn('private-response', message)

    def test_live_diagnostics_do_not_echo_secrets(self):
        for raw in ('api key not valid: secret-test-value', 'quota secret-test-value', 'unknown https://host/?key=secret-test-value'):
            result = safe_live_error(ValueError(raw), 'Gemini session setup')
            self.assertNotIn('secret-test-value', result)
            self.assertNotIn('https://', result)
            self.assertIn('Gemini session setup', result)

    def test_exact_known_subtotals_and_unknowns(self):
        packet = ClaimPacket(books=[Book(id=str(n), status="unidentified", replacement_cost={"amount": Decimal(n) / 10}) for n in (1, 2)])
        totals = compute_totals(packet)
        self.assertEqual(totals.books_replacement_cost, Decimal("0.3"))
        self.assertIsNone(totals.books_used_value)
        self.assertEqual(totals.excluded_from_totals, 2)


if __name__ == "__main__":
    unittest.main()
