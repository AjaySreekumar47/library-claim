"""Long-hold regression uses real saved observations and measured pixel signatures.

JPEG placeholders and additional lifecycle cases are synthetic, not accuracy evidence.
"""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,patch
from datetime import datetime,timedelta
from PIL import Image
from library_claim.store import Store
from library_claim.live import LiveBridge
from library_claim.vision import FrameAnalysis,Candidate
from test_latest_demo import replay
from test_exclusion_regression import group

FIXTURE=Path(__file__).parent/'fixtures/long_hold_observations.json'


class ObservationLifecycle(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=Store(Path(self.temp.name));self.sid=self.store.create()['packet']['sweep']['id']
        self.send=AsyncMock();self.bridge=LiveBridge(NS(send_json=self.send),self.store,self.sid,AsyncMock())
        self.image=io.BytesIO();Image.new('RGB',(32,32)).save(self.image,'JPEG')

    def ingest(self,analysis):
        frame=self.store.save_frame(self.sid,self.image.getvalue())
        return self.store.apply_analysis(self.sid,frame['ref'],analysis)

    def export(self):
        with zipfile.ZipFile(io.BytesIO(self.store.export(self.sid))) as z:
            p=json.loads(z.read('claim_packet.json'))
            for f in p['frames']:self.assertIn(f['saved_path'],z.namelist())
            self.assertIn('operations.json',z.namelist())
            return p,z.read('report.html').decode()

    async def test_real_long_hold_readings_exclusion_and_twenty_later_frames(self):
        fixture=json.loads(FIXTURE.read_text())
        steps=await replay(self.store,self.bridge,fixture)
        self.assertEqual([s['active'] for s in steps],[3,3,3,3,2,2])
        self.assertEqual([s['amendments'] for s in steps],[0,0,0,0,1,1])
        first_ids=steps[0]['result']['record_ids']
        for step in steps:
            if step['event']=='analysis':self.assertEqual(step['result']['record_ids'],first_ids)
        entry=fixture['frames'][-1]
        for n in range(20):
            stamp=(datetime.fromisoformat(entry['frame']['captured_at'])+timedelta(seconds=20*(n+1))).isoformat()
            with patch('library_claim.store.utc_now',return_value=stamp),patch('library_claim.continuity.signatures',return_value=entry['visual_signatures']):
                f=self.store.save_frame(self.sid,self.image.getvalue(),entry['frame']['capture_session_id'])
                self.store.apply_analysis(self.sid,f['ref'],FrameAnalysis.model_validate(entry['analysis']))
            self.assertEqual(self.store.state(self.sid)['packet']['totals']['book_count'],2)
        p,_=self.export()
        self.assertEqual(len(p['books']),3);self.assertEqual(len(p['amendments']),1)
        self.assertTrue(next(b for b in p['books'] if b['title'].startswith('Dream FOSSIL'))['excluded'])
        self.assertEqual(p['unresolved_observations'],[])
        await self.bridge.speak_inventory_count()
        self.assertEqual(self.send.call_args.args[0]['summary']['active_books'],p['totals']['book_count'])

    async def test_uncertain_sighting_not_counted_then_distinct_copy_promoted(self):
        first=self.ingest(group())
        extra=Candidate(kind='book',title='SYNTHETIC Alpha',appearance='black white spine',
                        location_in_frame='far right additional copy',bbox=[.86,.1,.98,.9])
        held=self.ingest(FrameAnalysis(quality='usable',candidates=[extra]))
        p,html=self.export()
        self.assertEqual(p['totals']['book_count'],3)
        self.assertEqual(len(held['unresolved_observation_ids']),1)
        self.assertIn('Unresolved sightings',html)
        self.assertTrue(any(r['ref_id']==held['unresolved_observation_ids'][0] for r in p['review_queue']))
        all_visible=group();all_visible.candidates.append(extra)
        result=self.ingest(all_visible);p,_=self.export()
        self.assertEqual(result['created'],1)
        self.assertEqual(p['totals']['book_count'],4)
        self.assertEqual(len([b for b in p['books'] if b['title']=='SYNTHETIC Alpha']),2)
        self.assertEqual(p['unresolved_observations'][0]['resolved_record_id'],result['record_ids'][-1])
        self.assertNotEqual(first['record_ids'][0],result['record_ids'][-1])

    async def test_review_link_preserves_exclusion_and_manual_distinct_promotion_is_audited(self):
        first=self.ingest(group())
        self.store.apply(self.sid,'exclude',1,'exclude',{'record_id':first['record_ids'][-1],'reason':'borrowed'},actor='manual')
        extra=Candidate(kind='book',title='SYNTHETIC ambiguous',location_in_frame='unknown',bbox=[.86,.1,.98,.9])
        held=self.ingest(FrameAnalysis(quality='usable',candidates=[extra]))
        args={'observation_id':held['unresolved_observation_ids'][0],'record_id':first['record_ids'][-1]}
        self.store.apply(self.sid,'link',self.store.state(self.sid)['revision'],'resolve_sighting',args,actor='manual')
        p,_=self.export();self.assertEqual(p['totals']['book_count'],2)
        self.assertTrue(p['books'][-1]['excluded'])
        extra.title='SYNTHETIC new physical copy';extra.bbox=[.02,.1,.08,.9]
        held=self.ingest(FrameAnalysis(quality='usable',candidates=[extra]))
        self.store.apply(self.sid,'promote',self.store.state(self.sid)['revision'],'resolve_sighting',
                         {'observation_id':held['unresolved_observation_ids'][0],'distinct':True},actor='manual')
        p,_=self.export();self.assertEqual(p['totals']['book_count'],3)
        self.assertTrue(p['amendments'][-1]['after']['distinct_copy_confirmed'])
