import asyncio
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch, AsyncMock
from types import SimpleNamespace

from PIL import Image
from pydantic import ValidationError
from library_claim.store import Store
from library_claim.vision import Candidate, FrameAnalysis, quality_guidance, analysis_interval, GeminiFrameStage, generation_schema, analyze_with_deadline, AnalysisDeadline
from library_claim.live import LiveBridge


class VisionTests(unittest.TestCase):
    def test_candidates_evidence_duplicates_and_corrections(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            sid = store.create()["packet"]["sweep"]["id"]
            buffer = io.BytesIO()
            Image.new('RGB', (8, 8)).save(buffer, 'JPEG')
            frame = store.save_frame(sid, buffer.getvalue())
            result = FrameAnalysis(quality='unreadable', candidates=[Candidate(kind='book', location_in_frame='left',bbox=[.1,.1,.3,.9]), Candidate(kind='item', category='object', description='', location_in_frame='right',bbox=[.6,.1,.8,.9])])
            first = store.apply_analysis(sid, frame['ref'], result)
            self.assertEqual(first, store.apply_analysis(sid, frame['ref'], result))
            rid = first['record_ids'][0]
            store.apply(sid, 'correction', 1, 'correct', {'record_id': rid, 'fields': {'title': 'user correction'}}, actor='manual')
            second_frame = store.save_frame(sid, buffer.getvalue())
            store.apply_analysis(sid, second_frame['ref'], result)
            packet = store.state(sid)['packet']
            self.assertEqual(len(packet['books']), 1)  # Uncertain sightings no longer inflate active inventory.
            self.assertEqual(packet['books'][0]['title'], 'user correction')
            self.assertEqual(len(packet['amendments']), 1)
            self.assertEqual(len(packet['unresolved_observations']),2)
            self.assertEqual(packet['unresolved_observations'][0]['candidate']['title'],'')
            self.assertIsNone(packet['books'][0]['spine_height_cm'])
            self.assertIsNone(packet['items'][0]['replacement_cost']['low'])
            self.assertTrue(any('overlapping-frame' in r['reason'] for r in packet['review_queue']))
            with zipfile.ZipFile(io.BytesIO(store.export(sid))) as archive:
                exported = json.loads(archive.read('packet.json'))
                for row in exported['books'] + exported['items']:
                    evidence = next(f for f in exported['frames'] if f['ref'] == row['frame_ref'])
                    self.assertIn(evidence['saved_path'], archive.namelist())
            with self.assertRaises(ValueError):
                store.apply_analysis(sid, 'made-up-frame', result)

    def test_contract_rejects_unsupported_inference(self):
        with self.assertRaises(ValidationError):
            Candidate(kind='book', location_in_frame='left', price=123)
        result = FrameAnalysis(quality='blurred')
        self.assertIn('slow down', quality_guidance(result))
        self.assertIn('leave the books', quality_guidance(result))
        with patch.dict('os.environ', {'LIBRARY_ANALYSIS_INTERVAL_S': '0'}):
            with self.assertRaises(ValueError): analysis_interval()


class SchedulingTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_deadline_is_distinct_from_provider_timeout(self):
        cancelled = asyncio.Event()
        async def slow(image):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        with self.assertRaises(AnalysisDeadline):
            await analyze_with_deadline(SimpleNamespace(analyze=slow), b'', .01)
        self.assertTrue(cancelled.is_set())
        stage = SimpleNamespace(analyze=AsyncMock(side_effect=TimeoutError('provider timeout')))
        with self.assertRaises(TimeoutError) as error:
            await analyze_with_deadline(stage, b'', 1)
        self.assertNotIsInstance(error.exception, AnalysisDeadline)

    async def test_deadline_failure_waits_before_another_request(self):
        messages = []
        async def send(message): messages.append(message)
        bridge = LiveBridge(SimpleNamespace(send_json=send), None, 'sweep', None)
        bridge.last_analysis = float('-inf')
        with patch('library_claim.live.analyze_with_deadline', new=AsyncMock(side_effect=AnalysisDeadline())):
            await bridge.analyze_frame(None, {'ref': 'test'}, b'')
        self.assertIn('deadline', messages[-1]['message'])
        self.assertFalse(bridge.schedule_analysis(None, {}, b''))

    async def test_generation_uses_small_json_schema_and_validates_locally(self):
        generate = AsyncMock(return_value=SimpleNamespace(text='{"quality":"usable","candidates":[]}'))
        client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate)))
        stage = GeminiFrameStage(client)
        await stage.analyze(b'transport fixture')
        config = generate.call_args.kwargs['config']
        self.assertIsNone(config.response_schema)
        self.assertEqual(config.response_json_schema, generation_schema())
        bounds = config.response_json_schema['properties']['candidates']['items']['properties']['bbox']['items']
        self.assertEqual(bounds, {'type': 'number', 'minimum': 0, 'maximum': 1})
        # Synthetic protocol regression: never guess the scale of malformed boxes.
        with self.assertRaises(ValidationError):
            Candidate(kind='book', location_in_frame='left', bbox=[18, 142, 126, 977])
        wire = json.dumps(generation_schema())
        self.assertNotIn('maxLength', wire)
        self.assertNotIn('maxItems', wire)
        generate.return_value.text = json.dumps({'quality': 'usable', 'candidates': [{'kind': 'book', 'location_in_frame': 'left', 'title': 'x' * 1001}]})
        with self.assertRaises(ValidationError):
            await stage.analyze(b'transport fixture')

    async def test_sampling_and_single_flight(self):
        bridge = LiveBridge(None, None, 'sweep', None)
        gate = asyncio.Event()
        calls = []
        async def analysis(peer, frame, image):
            calls.append(frame)
            await gate.wait()
        bridge.analyze_frame = analysis
        self.assertTrue(bridge.schedule_analysis(None, 'frame1', b''))
        self.assertFalse(bridge.schedule_analysis(None, 'frame2', b''))
        await asyncio.sleep(0)
        gate.set()
        await bridge.analysis_task
        self.assertFalse(bridge.schedule_analysis(None, 'frame3', b''))
        bridge.last_analysis -= bridge.interval
        self.assertTrue(bridge.schedule_analysis(None, 'frame4', b''))
        await bridge.analysis_task
        self.assertEqual(calls, ['frame1', 'frame4'])
