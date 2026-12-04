"""Offline demo-contract tests. Geometry and offers are SYNTHETIC, not accuracy results."""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
from decimal import Decimal
import httpx
from PIL import Image
from fastapi.testclient import TestClient
from library_claim.server import create_app
from library_claim.store import Store
from library_claim.live import LiveBridge,live_config,INSTRUCTIONS
from library_claim.packet import ClaimPacket
from library_claim.planar import PlanarRequest
from library_claim.pricing import OfferProvider
from library_claim.tester_pricing import TesterPriceRequest,check
from test_pricing import listing,ISBN,OTHER_ISBN


class FinalDemoTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=Store(Path(self.temp.name));self.sid=self.store.create()['packet']['sweep']['id']

    def capture(self):
        image=io.BytesIO();Image.new('RGB',(1000,1000)).save(image,'JPEG')
        return self.store.save_frame(self.sid,image.getvalue())

    def export(self):
        return zipfile.ZipFile(io.BytesIO(self.store.export(self.sid)))

    async def test_spoken_locale_is_persisted_and_exported(self):
        bridge=LiveBridge(SimpleNamespace(send_json=AsyncMock()),self.store,self.sid,AsyncMock())
        bridge.pending['user']='United States, US dollars';await bridge.flush('user')
        self.assertTrue(bridge.locale_feedback['ok'])
        self.assertIn('set_sweep_locale',str(live_config().tools))
        self.assertIn('ask which country',INSTRUCTIONS)
        with self.export() as z:
            p=json.loads(z.read('claim_packet.json'));html=z.read('report.html').decode()
            self.assertEqual((p['sweep']['country'],p['sweep']['currency']),('US','USD'))
            self.assertEqual(p['amendments'][0]['quote'],'United States, US dollars')
            self.assertEqual(p['amendments'][0]['actor'],'voice')
            self.assertIn('US',html);self.assertIn('USD',html)

    async def test_letter_calibration_manual_link_numeric_export_and_invalid_evidence(self):
        frame=self.capture()
        record=self.store.apply(self.sid,'book',0,'observe',{'kind':'book','fields':{'title':'SYNTHETIC spine'}},actor='manual')['record_id']
        body={'expected_revision':1,'confirm_book_frame_links':True,'planes':[{'id':'letter',
            'anchor':{'frame_ref':frame['ref'],'preset':'US Letter (portrait)','description':'SYNTHETIC upright Letter sheet','width_m':'0.2159','height_m':'0.2794',
                      'dimension_source':'SYNTHETIC reference specification','corners':[[.1,.1],[.5,.1],[.5,.9],[.1,.9]]},
            'coplanar_note':'SYNTHETIC manually marked boundaries in a coplanar scene',
            'straight_lines':[[[x,y] for y in [.1,.3,.5,.7,.9]] for x in [.1,.5]]+[[[x,.1] for x in [.1,.2,.3,.4,.5]]],
            'targets':[{'kind':'book','ref_id':record,'points':[[.55,.2],[.59,.2],[.59,.8],[.55,.8]]}]}]}
        state=self.store.estimate_measurements(self.sid,PlanarRequest.model_validate(body))
        with self.export() as z:
            p=json.loads(z.read('claim_packet.json'),parse_float=Decimal)
            self.assertEqual(p['books'][0]['spine_height_cm'],Decimal('20.955'))
            self.assertEqual(p['books'][0]['spine_thickness_cm'],Decimal('2.159'))
            self.assertIn(frame['saved_path'],z.namelist())
            self.assertEqual(p['measurement_estimate']['source_hashes'][frame['ref']],frame['sha256'])
            self.assertEqual(Decimal(p['measurement_estimate']['request']['planes'][0]['anchor']['width_m']),Decimal('.2159'))
            anchor=p['measurement_estimate']['request']['planes'][0]['anchor']
            self.assertEqual(anchor['preset'],'US Letter (portrait)')
            self.assertEqual(Decimal(anchor['height_m']),Decimal('.2794'))
            self.assertIn('US Letter (portrait)',z.read('report.html').decode())
            self.assertTrue(any(s['frame_ref']==frame['ref'] and s['record_id']==record for s in p['observation_sources']))
            html=z.read('report.html').decode();self.assertIn(frame['saved_path'],html);self.assertIn('manually marked boundaries',html)
        body['expected_revision']=state['revision'];body['planes'][0]['straight_lines'][0][2][0]=.15
        state=self.store.estimate_measurements(self.sid,body)
        self.assertIsNone(state['packet']['books'][0]['spine_height_cm'])
        self.assertTrue(any('residual' in i['reason'] for i in state['packet']['measurement_estimate']['issues']))

    async def test_tester_isbn_pricing_is_sourced_and_isolated(self):
        await self.run_pricing_case('matching')

    async def test_tester_isbn_missing_access_and_wrong_edition_stay_blank(self):
        await self.run_pricing_case('no_access')
        await self.run_pricing_case('wrong_edition')

    async def test_separate_tester_http_page_and_blocker_persistence(self):
        frame=self.capture()
        rid=self.store.apply(self.sid,'book',0,'observe',{'kind':'book','basis':'visual','frame_ref':frame['ref'],
            'fields':{'title':'SYNTHETIC HTTP book'}},actor='manual')['record_id']
        self.store.apply(self.sid,'locale',1,'set_locale',{'country':'US','currency':'USD'},actor='manual')
        with patch.dict('os.environ',{'LIBRARY_EBAY_ACCESS_TOKEN':''}),TestClient(create_app(self.temp.name)) as client:
            self.assertEqual(client.get('/tester').status_code,200)
            self.assertEqual(client.get('/static/annotation.js').status_code,200)
            response=client.post(f'/api/sweeps/{self.sid}/tester-pricing',headers={'origin':'http://127.0.0.1:4180'},
                json={'expected_revision':2,'record_id':rid,'isbn':ISBN,'manually_verified':True})
            self.assertEqual(response.status_code,200)
            result=response.json()['state']['packet']['tester_price_checks'][0]
            self.assertIsNone(result['replacement_cost']['amount'])
            self.assertIn('not configured',result['reason'])

    async def run_pricing_case(self,mode):
        sid=self.store.create()['packet']['sweep']['id']
        image=io.BytesIO();Image.new('RGB',(16,16)).save(image,'JPEG');f=self.store.save_frame(sid,image.getvalue())
        rid=self.store.apply(sid,'book',0,'observe',{'kind':'book','basis':'visual','frame_ref':f['ref'],'fields':{'title':'SYNTHETIC book'}},actor='manual')['record_id']
        self.store.apply(sid,'locale',1,'set_locale',{'country':'US','currency':'USD'},actor='manual')
        snapshot=self.store.state(sid);calls=[]
        docs=[listing(),listing('2','4000','7.25')]
        if mode=='wrong_edition':docs=[listing(isbn=OTHER_ISBN)]
        def transport(request):
            calls.append(request)
            if request.url.path.endswith('/search'):return httpx.Response(200,json={'itemSummaries':[{'itemId':d['itemId']} for d in docs]})
            return httpx.Response(200,json=next(d for d in docs if d['itemId']==request.url.path.split('/')[-1]))
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
            request=TesterPriceRequest(expected_revision=snapshot['revision'],record_id=rid,isbn=ISBN,manually_verified=True)
            result=await check(ClaimPacket.model_validate(snapshot['packet']),request,OfferProvider(client,token='' if mode=='no_access' else 'SYNTHETIC'))
        self.store.save_tester_price(sid,snapshot['revision'],result)
        with zipfile.ZipFile(io.BytesIO(self.store.export(sid))) as z:
            packet=json.loads(z.read('claim_packet.json'));tester=packet['tester_price_checks'][0]
            self.assertEqual(packet['books'][0]['isbn'],'');self.assertIsNone(packet['books'][0]['replacement_cost']['amount'])
            self.assertIsNone(packet['totals']['books_replacement_cost'])
            self.assertTrue(tester['manually_verified']);self.assertEqual(tester['isbn'],ISBN)
            self.assertEqual((tester['country'],tester['currency']),('US','USD'))
            self.assertIn('separate experiment',z.read('report.html').decode())
            if mode=='matching':
                self.assertEqual(tester['replacement_cost']['amount'],20.1);self.assertEqual(tester['used_value']['amount'],7.25)
                for field in ['replacement_cost','used_value']:
                    offer=tester[field]['provenance'][0]
                    self.assertTrue(offer['url'] and offer['retrieved_at'] and offer['condition']);self.assertEqual(offer['currency'],'USD')
            else:
                self.assertIsNone(tester['replacement_cost']['amount']);self.assertIsNone(tester['used_value']['amount']);self.assertTrue(tester['reason'])
            if mode=='no_access':self.assertEqual(calls,[])
