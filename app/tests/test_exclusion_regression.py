"""Offline synthetic regressions plus optional replay of the actual local demo.

Replay uses saved observations, not model inference; it is not a fresh live accuracy run.
"""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from PIL import Image
from library_claim.live import LiveBridge
from library_claim.store import Store
from library_claim.vision import Candidate, FrameAnalysis
from library_claim.packet import Book, ClaimPacket, ReplacementCost, UsedValue, compute_totals


def synthetic_frame():
    out=io.BytesIO();Image.new('RGB',(32,32)).save(out,'JPEG');return out.getvalue()


def group(titles=('SYNTHETIC Alpha','SYNTHETIC Beta','SYNTHETIC Gamma')):
    return FrameAnalysis(quality='usable', candidates=[Candidate(kind='book',title=title,
        location_in_frame=position,appearance=appearance,bbox=[.1+i*.25,.1,.3+i*.25,.9])
        for i,(title,position,appearance) in enumerate(zip(titles,['left','middle','right'],
        ['black white spine','black pink white spine','green white spine']))])


class ExclusionRegression(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=Store(Path(self.temp.name));self.sid=self.store.create()['packet']['sweep']['id']
        self.send=AsyncMock();self.publish=AsyncMock()
        self.bridge=LiveBridge(SimpleNamespace(send_json=self.send),self.store,self.sid,self.publish)

    def ingest(self,analysis,image=None):
        frame=self.store.save_frame(self.sid,image or synthetic_frame())
        return self.store.apply_analysis(self.sid,frame['ref'],analysis)

    def exported(self):
        with zipfile.ZipFile(io.BytesIO(self.store.export(self.sid))) as z:
            packet=json.loads(z.read('claim_packet.json'))
            for frame in packet['frames']:self.assertIn(frame['saved_path'],z.namelist())
            return packet,z.read('report.html').decode()

    async def exclude_right(self):
        self.bridge.pending['user']="Okay, you can skip the book on the right. It's borrowed."
        await self.bridge.flush('user')

    async def test_three_twice_exclusion_repeat_and_export(self):
        first=self.ingest(group());second=self.ingest(group())
        self.assertEqual(second['record_ids'],first['record_ids'])
        self.assertEqual(self.exported()[0]['totals']['book_count'],3)
        await self.exclude_right()
        third=self.ingest(group())
        packet,html=self.exported()
        self.assertEqual(third['record_ids'],first['record_ids'])
        self.assertEqual(len(packet['books']),3)
        self.assertEqual(packet['totals']['book_count'],2)
        self.assertEqual(sum(b['excluded'] for b in packet['books']),1)
        amendment=packet['amendments'][0]
        self.assertEqual(len(packet['amendments']),1)
        self.assertEqual(amendment['record_id'],first['record_ids'][-1])
        self.assertEqual(amendment['actor'],'voice')
        self.assertFalse(amendment['before']['excluded']);self.assertTrue(amendment['after']['excluded'])
        self.assertTrue(amendment['source_turn_id']);self.assertIn('borrowed',amendment['quote'])
        self.assertIn('EXCLUDED',html);self.assertIn('Amendments',html)
        self.assertEqual(len(packet['observation_sources']),9)
        self.assertTrue(self.bridge.exclusion_feedback['ok'])
        # A subsequent model tool call does not duplicate the transcript amendment.
        result=await self.bridge.execute_tool('exclude_inventory',{'record_id':first['record_ids'][-1],
            'quote':amendment['quote'],'expected_revision':self.store.state(self.sid)['revision']},'repeat-tool')
        self.assertTrue(result['ok']);self.assertEqual(len(self.exported()[0]['amendments']),1)

    async def test_ambiguous_position_asks_without_mutation(self):
        analysis=group();analysis.candidates[2].bbox=analysis.candidates[1].bbox.copy()
        self.ingest(analysis);await self.exclude_right()
        self.assertFalse(self.bridge.exclusion_feedback['ok'])
        self.assertTrue(self.bridge.exclusion_feedback['clarification_required'])
        self.assertIn('Which book',self.bridge.exclusion_feedback['question'])
        self.assertEqual(self.exported()[0]['amendments'],[])
        self.assertEqual(self.exported()[0]['totals']['book_count'],1)
        self.assertEqual(len(self.exported()[0]['unresolved_observations']),2)

    async def test_identical_title_copies_remain_separate(self):
        analysis=group(('SYNTHETIC Same','SYNTHETIC Same','SYNTHETIC Other'))
        first=self.ingest(analysis);second=self.ingest(analysis)
        self.assertEqual(first['record_ids'],second['record_ids'])
        self.assertNotEqual(first['record_ids'][0],first['record_ids'][1])
        self.assertEqual(self.exported()[0]['totals']['book_count'],3)

    async def test_uncertain_appearance_remains_for_review(self):
        self.ingest(group());other=group();other.candidates[0].appearance='red blue spine'
        second=self.ingest(other);packet,_=self.exported()
        self.assertEqual(second['associated'],2)
        self.assertEqual(packet['totals']['book_count'],3)
        self.assertEqual(len(packet['unresolved_observations']),1)
        self.assertTrue(any('omitted from active totals' in r['reason'] for r in packet['review_queue']))

    async def test_explicit_tool_and_invalid_quote(self):
        ids=self.ingest(group())['record_ids']
        self.bridge.source_turn_id=self.store.append_turn(self.sid,'user','Exclude that borrowed book.')
        args={'record_id':ids[-1],'quote':'not in transcript','expected_revision':1}
        self.assertFalse((await self.bridge.execute_tool('exclude_inventory',args,'bad'))['ok'])
        args['quote']='Exclude that borrowed book.'
        self.assertTrue((await self.bridge.execute_tool('exclude_inventory',args,'good'))['ok'])
        self.assertEqual(self.exported()[0]['totals']['book_count'],2)

    async def test_live_transcript_without_tool_persists_before_acknowledgement(self):
        self.ingest(group())
        quote="Okay, you can skip the book on the right. It's borrowed."
        content=SimpleNamespace(interrupted=False,input_transcription=SimpleNamespace(text=quote,finished=True),
            output_transcription=SimpleNamespace(text='I will exclude it.',finished=True),
            model_turn=SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(data=b'premature',mime_type='audio/pcm'))]),
            turn_complete=True)
        class Done(Exception):pass
        peer=SimpleNamespace(send_client_content=AsyncMock())
        async def receive():
            yield SimpleNamespace(server_content=content,tool_call=None,go_away=None)
            raise Done()
        peer.receive=receive
        with self.assertRaises(Done):await self.bridge.model_output(peer)
        messages=[call.args[0] for call in self.send.await_args_list]
        self.assertFalse(any(m['type']=='audio' for m in messages))
        self.assertFalse(any(m.get('speaker')=='agent' for m in messages))
        self.assertTrue(any(m['type']=='saved' and m['action']=='exclude' for m in messages))
        self.assertIn('persisted',peer.send_client_content.call_args.kwargs['turns']['parts'][0]['text'])
        self.assertEqual(self.exported()[0]['totals']['book_count'],2)

    async def test_negation_is_not_an_exclusion(self):
        self.ingest(group())
        self.bridge.pending['user']="Do not skip the book on the right."
        await self.bridge.flush('user')
        self.assertEqual(self.exported()[0]['totals']['book_count'],3)
        self.assertEqual(self.exported()[0]['amendments'],[])

    async def test_optional_real_demo_replay(self):
        paths=list((Path(__file__).resolve().parents[1]/'data').glob('*/small-live-demo.zip'))
        selected=None
        for path in paths:
            with zipfile.ZipFile(path) as z:
                packet=json.loads(z.read('claim_packet.json'))
                if packet['sweep']['id']=='da8a7940d376415a959d2f6303efc4ad':selected=path;break
        if selected is None:self.skipTest('Original local 152-second demo unavailable')
        with zipfile.ZipFile(selected) as z:
            before=json.loads(z.read('claim_packet.json'))
            books={b['id']:b for b in before['books']}
            refs=list(dict.fromkeys(s['frame_ref'] for s in before['observation_sources']))
            for ref in refs:
                sources=[s for s in before['observation_sources'] if s['frame_ref']==ref]
                analysis=FrameAnalysis(quality='usable',candidates=[Candidate(kind='book',title=s['observed_text'],
                    author=books[s['record_id']]['author'],location_in_frame=s['note'],
                    shelf_context=s['shelf_context'],appearance=s['appearance'],bbox=s['bbox']) for s in sources])
                frame=next(f for f in before['frames'] if f['ref']==ref)
                self.ingest(analysis,z.read(frame['saved_path']))
            self.assertEqual(before['totals']['book_count'],6)
            self.assertEqual(self.exported()[0]['totals']['book_count'],3)
            await self.exclude_right()
            self.ingest(analysis,z.read(frame['saved_path']))
        after,_=self.exported()
        self.assertEqual(after['totals']['book_count'],2)
        excluded=[b for b in after['books'] if b['excluded']]
        self.assertEqual([b['title'] for b in excluded],['THE THREE-BODY PROBLEM'])
        self.assertEqual(len(after['amendments']),1)


class ExclusionTotals(unittest.TestCase):
    def test_excluded_known_prices_do_not_contribute(self):
        packet=ClaimPacket(books=[Book(id='synthetic',status='identified',excluded=True,
            replacement_cost=ReplacementCost(amount=100),used_value=UsedValue(amount=50),spine_thickness_cm=4)])
        totals=compute_totals(packet)
        self.assertEqual(totals.book_count,0);self.assertEqual(totals.books_replacement_cost,0)
        self.assertEqual(totals.books_used_value,0);self.assertEqual(totals.shelf_run_m,0)
        self.assertEqual(totals.excluded_from_totals,1)
