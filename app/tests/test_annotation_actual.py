"""Real submitted point regression; synthetic JPEG plumbing is not accuracy evidence."""
import io,json,tempfile,unittest,zipfile
from pathlib import Path
from PIL import Image
from fastapi.testclient import TestClient
from library_claim.planar import PlanarRequest,edge_checks,spine_checks
from library_claim.server import create_app
from library_claim.store import Store

class ActualAnnotationTests(unittest.TestCase):
    def test_actual_checks_and_http_export(self):
        fixture=json.loads((Path(__file__).parent/'fixtures/letter_annotation_actual.json').read_text())
        body=fixture['request'];plane=PlanarRequest.model_validate(body).planes[0]
        checks=edge_checks(plane.straight_lines,fixture['size'])
        values={c['check']:c for c in checks}
        self.assertAlmostEqual(values['Edge 1 straightness residual px']['value'],7.5972987354)
        self.assertAlmostEqual(values['Edge 2 length px']['value'],83.0240928857)
        self.assertAlmostEqual(values['Edge 3 length px']['value'],106.0188595075)
        self.assertFalse(values['Combined horizontal coverage']['passed'])
        self.assertTrue(values['Combined vertical coverage']['passed'])
        self.assertIn('Self-intersecting',spine_checks(plane,fixture['size'])[0])
        with tempfile.TemporaryDirectory() as root:
            store=Store(Path(root));sid=store.create()['packet']['sweep']['id']
            image=io.BytesIO();Image.new('RGB',tuple(fixture['size'])).save(image,'JPEG')
            frame=store.save_frame(sid,image.getvalue())
            book=store.apply(sid,'synthetic',0,'observe',{'kind':'book','fields':{'title':'Synthetic plumbing record'}},actor='manual')['record_id']
            body['planes'][0]['anchor']['frame_ref']=frame['ref'];body['planes'][0]['targets'][0]['ref_id']=book
            with store.connect() as db:db.execute('UPDATE sweeps SET revision=8 WHERE id=?',(sid,))
            with TestClient(create_app(root)) as client:
                response=client.post(f'/api/sweeps/{sid}/measurements',json=body,headers={'Origin':'http://127.0.0.1:4180'})
                self.assertEqual(response.status_code,200,response.text)
                state=response.json()['state'];self.assertEqual(state['revision'],9)
                self.assertIsNone(state['packet']['books'][0]['spine_height_cm'])
                self.assertEqual(state['packet']['measurement_estimate']['diagnostics'][0]['edge_checks'],checks)
                stale=client.post(f'/api/sweeps/{sid}/measurements',json=body,headers={'Origin':'http://127.0.0.1:4180'})
                self.assertEqual(stale.status_code,409);self.assertIn('revision 8 is stale',stale.json()['detail'])
            with zipfile.ZipFile(io.BytesIO(store.export(sid))) as z:
                packet=json.loads(z.read('claim_packet.json'))
                self.assertEqual(packet['measurement_estimate']['request']['planes'][0]['targets'][0]['points'],body['planes'][0]['targets'][0]['points'])
                self.assertIn(frame['saved_path'],z.namelist())
