"""Offline replay of real saved observations; JPEG placeholders are synthetic.

No model calls; this verifies persistence and reconciliation, not recognition accuracy.
"""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
from PIL import Image
from library_claim.store import Store
from library_claim.live import LiveBridge
from library_claim.vision import FrameAnalysis

FIXTURE=Path(__file__).parent/'fixtures/latest_demo_observations.json'


async def replay(store, bridge, fixture, images=None):
    events=[];saved={};steps=[]
    for entry in fixture['frames']:
        events.extend([(entry['frame']['captured_at'],'capture',entry),(entry['ingested_at'],'analysis',entry)])
    if fixture.get('amendment'):
        events.append((fixture['amendment']['captured_at'],'amendment',fixture['amendment']))
    placeholder=io.BytesIO();Image.new('RGB',(32,32)).save(placeholder,'JPEG')
    for when,kind,entry in sorted(events,key=lambda e:e[0]):
        with patch('library_claim.store.utc_now',return_value=when):
            if kind=='capture':
                original=entry['frame']
                saved[original['ref']]=store.save_frame(bridge.sid,images[original['ref']] if images else placeholder.getvalue(),
                    original['capture_session_id'],original['capture_elapsed_s'])
                continue
            if kind=='analysis':
                frame=saved[entry['frame']['ref']]
                if not images and 'visual_signatures' in entry:
                    with patch('library_claim.continuity.signatures',return_value=entry['visual_signatures']):
                        result=store.apply_analysis(bridge.sid,frame['ref'],FrameAnalysis.model_validate(entry['analysis']))
                else:
                    result=store.apply_analysis(bridge.sid,frame['ref'],FrameAnalysis.model_validate(entry['analysis']))
            else:
                if fixture.get('amendment_via_tool'):
                    bridge.source_turn_id=store.append_turn(bridge.sid,'user',entry['quote'])
                    result=await bridge.execute_tool('exclude_inventory',{'position':'right','quote':entry['quote'],
                        'expected_revision':store.state(bridge.sid)['revision']},'saved-voice-amendment')
                else:
                    bridge.pending['user']=entry['quote']
                    await bridge.flush('user')
                    result=bridge.exclusion_feedback
            state=store.state(bridge.sid)
            steps.append({'at':when,'event':kind,'active':state['packet']['totals']['book_count'],
                          'revision':state['revision'],
                          'records':len(state['packet']['books']),'amendments':len(state['packet']['amendments']),
                          'result':{k:result[k] for k in ('record_ids','associated','created','ok','record_id') if k in result}})
    return steps


class LatestDemo(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=Store(Path(self.temp.name));self.sid=self.store.create()['packet']['sweep']['id']
        self.messages=[]
        async def send(message):self.messages.append(message)
        self.bridge=LiveBridge(NS(send_json=send),self.store,self.sid,AsyncMock())
        self.fixture=json.loads(FIXTURE.read_text(encoding='utf-8'))

    async def test_four_frames_original_amendment_timing_and_export(self):
        steps=await replay(self.store,self.bridge,self.fixture)
        self.assertEqual([s['active'] for s in steps],[3,3,2,2,2])
        self.assertEqual([s['amendments'] for s in steps],[0,0,1,1,1])
        ids=[s['result']['record_ids'] for s in steps if s['event']=='analysis']
        self.assertTrue(all(current==ids[0] for current in ids))
        with zipfile.ZipFile(io.BytesIO(self.store.export(self.sid))) as z:
            p=json.loads(z.read('claim_packet.json'))
            self.assertEqual(p['totals']['book_count'],2)
            self.assertEqual(len(p['books']),3);self.assertEqual(len(p['amendments']),1)
            dream=next(b for b in p['books'] if b['excluded'])
            self.assertEqual(dream['title'],'Dream FOSSIL')
            self.assertEqual(p['amendments'][0]['record_id'],dream['id'])
            self.assertEqual(p['amendments'][0]['actor'],'voice')
            self.assertEqual(p['amendments'][0]['captured_at'],self.fixture['amendment']['captured_at'])
            self.assertEqual(len(p['observation_sources']),12)
            self.assertEqual(len(p['frames']),4)
            for frame in p['frames']:self.assertIn(frame['saved_path'],z.namelist())
        await self.bridge.speak_inventory_count()
        spoken=self.messages[-1]
        self.assertEqual(spoken['type'],'inventory_count')
        self.assertEqual(spoken['summary']['active_books'],p['totals']['book_count'])
        self.assertEqual(spoken['summary'],spoken['state']['inventory_summary'])
        self.assertIn('2 active book records',spoken['summary']['text'])
        self.assertIn('provisional',spoken['summary']['text'])

    async def test_history_recovery_after_unrelated_frame(self):
        # A different intermediate group must not hide earlier excluded identity.
        steps=await replay(self.store,self.bridge,self.fixture)
        last=self.fixture['frames'][-1]
        foreign=json.loads(json.dumps(last['analysis']))
        for c in foreign['candidates']:c['title']='SYNTHETIC different '+c['title'];c['appearance']='red yellow spine'
        image=io.BytesIO();Image.new('RGB',(8,8)).save(image,'JPEG')
        for analysis in [foreign,last['analysis']]:
            with patch('library_claim.store.utc_now',return_value='2026-12-03T17:43:15+00:00'):
                f=self.store.save_frame(self.sid,image.getvalue(),last['frame']['capture_session_id'])
                result=self.store.apply_analysis(self.sid,f['ref'],FrameAnalysis.model_validate(analysis))
        self.assertEqual(result['associated'],3)
        self.assertEqual(result['record_ids'],steps[0]['result']['record_ids'])
        self.assertEqual(sum(b['excluded'] for b in self.store.state(self.sid)['packet']['books']),1)

    async def test_count_request_discards_model_guess_and_uses_delivery_state(self):
        await replay(self.store,self.bridge,self.fixture)
        self.bridge.exclusion_feedback=None
        # Deliberately unresolved extra observation makes a real stored count of 3.
        self.store.apply(self.sid,'new',self.store.state(self.sid)['revision'],'observe',
                         {'kind':'book','fields':{'title':'SYNTHETIC unresolved'}},actor='manual')
        content=NS(interrupted=False,input_transcription=NS(text="What's the active count right now?",finished=True),
                   output_transcription=NS(text='You have two books.',finished=True),
                   model_turn=NS(parts=[NS(inline_data=NS(data=b'wrong count audio',mime_type='audio/pcm'))]),turn_complete=True)
        class Done(Exception):pass
        async def receive():
            yield NS(server_content=content,tool_call=None,go_away=None)
            raise Done()
        with self.assertRaises(Done):await self.bridge.model_output(NS(receive=receive))
        spoken=self.messages[-1]
        self.assertEqual(spoken['summary']['active_books'],3)
        self.assertEqual(spoken['state']['packet']['totals']['book_count'],3)
        self.assertFalse(any(m['type']=='audio' for m in self.messages))
        self.assertFalse(any(m.get('text')=='You have two books.' for m in self.messages))

    async def test_same_title_with_conflicting_known_author_not_merged(self):
        fixture=json.loads(json.dumps(self.fixture))
        fixture['frames']=fixture['frames'][:2]
        for index,entry in enumerate(fixture['frames']):
            entry['analysis']['candidates'][0]['author']='SYNTHETIC Author '+str(index)
        steps=await replay(self.store,self.bridge,fixture)
        self.assertEqual(steps[1]['records'],3)
        self.assertTrue(self.store.state(self.sid)['packet']['unresolved_observations'])

    async def test_older_unreadable_slot_cannot_hide_a_different_physical_book(self):
        await replay(self.store,self.bridge,self.fixture)
        last=self.fixture['frames'][-1]
        different=json.loads(json.dumps(last['analysis']))
        different['candidates'][2]['title']='SYNTHETIC Different Work'
        image=io.BytesIO();Image.new('RGB',(8,8)).save(image,'JPEG')
        with patch('library_claim.store.utc_now',return_value='2026-12-03T17:43:15+00:00'):
            f=self.store.save_frame(self.sid,image.getvalue(),last['frame']['capture_session_id'])
            result=self.store.apply_analysis(self.sid,f['ref'],FrameAnalysis.model_validate(different))
        packet=self.store.state(self.sid)['packet']
        sighting=next(s for s in packet['unresolved_observations'] if s['candidate']['title']=='SYNTHETIC Different Work')
        self.assertFalse(sighting['resolved_record_id'])
        self.assertEqual(packet['totals']['book_count'],2)
