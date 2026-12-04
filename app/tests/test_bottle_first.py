"""Real bottle-first observations; voice exclusion below is a SYNTHETIC extension.

Portable tests inject the saved measured pixel signatures over placeholder JPEGs.
Artifact replay uses the original JPEGs and recomputes pixel features offline.
"""
import io
import json
import tempfile
import unittest
import zipfile
from datetime import datetime,timedelta
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,patch
from PIL import Image
from library_claim.store import Store
from library_claim.live import LiveBridge
from library_claim.vision import FrameAnalysis
from test_latest_demo import replay

FIXTURE=Path(__file__).parent/'fixtures/bottle_first_observations.json'


async def exclude_and_repeat(store,bridge,fixture,image=None):
    last=fixture['frames'][-1]
    stamp=(datetime.fromisoformat(last['ingested_at'])+timedelta(seconds=1)).isoformat()
    with patch('library_claim.store.utc_now',return_value=stamp):
        bridge.pending['user']="Skip the book on the right. It's borrowed."
        await bridge.flush('user')
    if image is None:
        buffer=io.BytesIO();Image.new('RGB',(32,32)).save(buffer,'JPEG');image=buffer.getvalue()
        features=patch('library_claim.continuity.signatures',return_value=last['visual_signatures'])
    else:
        from contextlib import nullcontext
        features=nullcontext()
    stamp=(datetime.fromisoformat(stamp)+timedelta(seconds=1)).isoformat()
    with patch('library_claim.store.utc_now',return_value=stamp),features:
        frame=store.save_frame(bridge.sid,image,last['frame']['capture_session_id'])
        store.apply_analysis(bridge.sid,frame['ref'],FrameAnalysis.model_validate(last['analysis']))
    return store.state(bridge.sid)


class BottleFirst(unittest.IsolatedAsyncioTestCase):
    async def test_saved_bottle_then_books_repeats_and_synthetic_voice_exclusion(self):
        fixture=json.loads(FIXTURE.read_text())
        with tempfile.TemporaryDirectory() as directory:
            store=Store(Path(directory));sid=store.create()['packet']['sweep']['id']
            send=AsyncMock();bridge=LiveBridge(NS(send_json=send),store,sid,AsyncMock())
            steps=await replay(store,bridge,fixture)
            self.assertEqual([s['active'] for s in steps],[0,3,3,3,3,3])
            p=store.state(sid)['packet'];bottle_id=p['items'][0]['id']
            self.assertEqual(len(p['items']),1);self.assertEqual(len(p['books']),3)
            self.assertEqual(len(p['amendments']),0)
            self.assertFalse(any(not s['resolved_record_id'] for s in p['unresolved_observations']))
            state=await exclude_and_repeat(store,bridge,fixture)
            p=state['packet']
            self.assertEqual(p['totals']['book_count'],2)
            self.assertEqual(len(p['items']),1);self.assertEqual(p['items'][0]['id'],bottle_id)
            self.assertFalse(p['items'][0]['excluded'])
            self.assertEqual(len(p['books']),3);self.assertEqual(sum(b['excluded'] for b in p['books']),1)
            self.assertEqual(len(p['amendments']),1);self.assertEqual(p['amendments'][0]['actor'],'voice')
            self.assertTrue(next(b for b in p['books'] if b['title'].startswith('Dream FOSSIL'))['excluded'])
            await bridge.speak_inventory_count()
            self.assertEqual(send.call_args.args[0]['summary']['active_books'],2)
            with zipfile.ZipFile(io.BytesIO(store.export(sid))) as z:
                exported=json.loads(z.read('claim_packet.json'))
                self.assertEqual(exported['totals']['book_count'],2)
                for frame in exported['frames']:self.assertIn(frame['saved_path'],z.namelist())

    async def test_nonbook_without_match_cannot_block_first_book_kind(self):
        fixture=json.loads(FIXTURE.read_text())
        # Keep the bottle in inventory but omit it from all subsequent analyzed views.
        for entry in fixture['frames'][1:]:
            pairs=[(c,f) for c,f in zip(entry['analysis']['candidates'],entry['visual_signatures']) if c['kind']=='book']
            entry['analysis']['candidates']=[c for c,f in pairs];entry['visual_signatures']=[f for c,f in pairs]
        with tempfile.TemporaryDirectory() as directory:
            store=Store(Path(directory));sid=store.create()['packet']['sweep']['id']
            bridge=LiveBridge(NS(send_json=AsyncMock()),store,sid,AsyncMock())
            steps=await replay(store,bridge,fixture)
            self.assertEqual([s['active'] for s in steps],[0,3,3,3,3,3])
            self.assertEqual(len(store.state(sid)['packet']['items']),1)
