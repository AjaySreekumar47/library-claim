"""SYNTHETIC geometry fixtures only. These do not establish real-world accuracy."""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from decimal import Decimal
from PIL import Image
from fastapi.testclient import TestClient
from pydantic import ValidationError
from library_claim.server import create_app
from library_claim.packet import Book, ClaimPacket, Frame
from library_claim.planar import (Plane, PlanarRequest, estimate, homography, project,
                                  polygon_area, union_rectangles)
from library_claim.store import Store, Conflict


def pixel(x,y):return (.1+.2*x,.1+.2*y)
def rectangle(w,h):return [(0,0),(w,0),(w,h),(0,h)]
def plane(pid,kind,rid,points,extras=None):
    return Plane.model_validate({'id':pid,'anchor':{'frame_ref':'f','description':'SYNTHETIC known rectangle',
        'width_m':2,'height_m':2,'dimension_source':'SYNTHETIC fixture, not measured ground truth',
        'corners':[pixel(x,y) for x,y in rectangle(2,2)]},
        'coplanar_note':'SYNTHETIC planar scene by construction',
        'straight_lines':[[(x,y) for x in [.1,.3,.5,.7,.9]] for y in [.1,.5,.9]],
        'targets':[{'kind':kind,'ref_id':rid,'points':[pixel(x,y) for x,y in points]}]+(extras or [])})


class PlanarMathTests(unittest.TestCase):
    def packet(self):return ClaimPacket(books=[Book(id='b',frame_ref='f')],frames=[Frame(ref='f',saved_path='frames/f.jpg')])
    def solve(self,planes,**kwargs):return estimate(self.packet(),PlanarRequest(expected_revision=0,planes=planes,**kwargs),{'f':(1000,1000)})

    def test_projective_calibration_known_rectangle(self):
        def camera(x,y):return ((.1+.2*x)/(1+.1*y),(.1+.2*y)/(1+.1*y))
        h=homography([camera(x,y) for x,y in rectangle(2,2)],2,2)
        for x,y in [(0,0),(.3,1.2),(1.5,.8),(2,2)]:
            recovered=project(h,camera(x,y))
            self.assertAlmostEqual(recovered[0],x,places=9);self.assertAlmostEqual(recovered[1],y,places=9)

    def test_numeric_spine_dimensions(self):
        result=self.solve([plane('spine','book','b',rectangle(.1,.5))])
        self.assertEqual(result.books[0].spine_height_cm,Decimal('50'))
        self.assertEqual(result.books[0].spine_thickness_cm,Decimal('10'))
        self.assertEqual(result.totals.shelf_run_m,Decimal('.1'))
        self.assertIsNone(result.room.confidence)

    def test_complete_rectangular_room_and_union_shelving(self):
        floor=rectangle(4,3)
        planes=[plane('floor','floor','floor',floor)]
        for i,width in enumerate([4,3,4,3]):
            extras=[]
            if i==0:
                for name,points in [('a',[(0,0),(2,0),(2,2),(0,2)]),('b',[(1,0),(3,0),(3,2),(1,2)])]:
                    extras.append({'kind':'shelving','ref_id':'w0:'+name,'points':[pixel(x,y) for x,y in points]})
            planes.append(plane('p'+str(i),'wall','w'+str(i),rectangle(width,2.5),extras))
        result=self.solve(planes,complete_floor_boundary=True,wall_order=['w0','w1','w2','w3'],complete_shelving_coverage=True)
        self.assertEqual(result.room.floor_area_m2,Decimal('12'))
        self.assertEqual(result.room.length_m,Decimal('4'))
        self.assertEqual(result.room.width_m,Decimal('3'))
        self.assertEqual(result.room.height_m,Decimal('2.5'))
        self.assertEqual(result.room.wall_area_m2,Decimal('35'))
        self.assertEqual(result.room.shelved_wall_area_m2,Decimal('6'))

    def test_concave_room_polygon_is_not_bounding_box(self):
        floor=[(0,0),(4,0),(4,1),(2,1),(2,3),(0,3)]
        planes=[plane('floor','floor','floor',floor)]
        for i,width in enumerate([4,1,2,2,2,3]):planes.append(plane('p'+str(i),'wall','w'+str(i),rectangle(width,2.5)))
        result=self.solve(planes,complete_floor_boundary=True,wall_order=['w'+str(i) for i in range(6)])
        self.assertEqual(result.room.floor_area_m2,Decimal('8'))
        self.assertEqual(result.room.wall_area_m2,Decimal('35'))
        self.assertIsNone(result.room.length_m);self.assertIsNone(result.room.width_m)

    def test_missing_calibration_and_incomplete_walls_remain_null(self):
        result=self.solve([])
        self.assertIsNone(result.room.floor_area_m2);self.assertIsNone(result.books[0].spine_height_cm)
        result=self.solve([plane('floor','floor','floor',rectangle(4,3))],complete_floor_boundary=True,wall_order=['missing'])
        self.assertEqual(result.room.floor_area_m2,Decimal('12'))
        self.assertIsNone(result.room.wall_area_m2);self.assertIsNone(result.room.height_m)
        result=self.solve([plane('floor','floor','floor',rectangle(4,3))])
        self.assertIsNone(result.room.floor_area_m2)

    def test_bad_distortion_low_resolution_and_singular_reference(self):
        p=plane('spine','book','b',rectangle(.1,.5))
        p.straight_lines[0][2]=(.5,.2)
        result=self.solve([p]);self.assertIsNone(result.books[0].spine_height_cm)
        self.assertIn('residual',str(result.measurement_estimate['issues']))
        result=self.solve([plane('spine','book','b',rectangle(.001,.5))])
        self.assertIsNone(result.books[0].spine_height_cm)
        with self.assertRaises(ValueError):homography([(0,0)]*4,1,1)
        with self.assertRaises(ValueError):polygon_area([(0,0),(1,1),(0,1),(1,0)])

    def test_union_never_double_counts(self):
        self.assertEqual(union_rectangles([(0,0,2,2),(1,0,3,2),(0,0,2,2)]),6)

    def test_duplicate_targets_and_direct_dimensions_rejected(self):
        p=plane('spine','book','b',rectangle(.1,.5))
        p.targets.append(p.targets[0])
        with self.assertRaises(ValueError):self.solve([p])
        with self.assertRaises(ValidationError):PlanarRequest(expected_revision=0,length_m=10)


class PlanarStoreTests(unittest.TestCase):
    def test_http_numeric_estimator_and_dense_capture_metadata(self):
        with tempfile.TemporaryDirectory() as directory, TestClient(create_app(directory)) as client:
            headers={'Origin':'http://127.0.0.1:4180'}
            sid=client.post('/api/sweeps',json={},headers=headers).json()['packet']['sweep']['id']
            image=io.BytesIO();Image.new('RGB',(1000,1000)).save(image,'JPEG')
            response=client.post(f'/api/sweeps/{sid}/frames',content=image.getvalue(),headers={**headers,'Content-Type':'image/jpeg','X-Capture-Session':'synthetic','X-Capture-Elapsed-S':'2.5'})
            frame=response.json();self.assertEqual(frame['capture_elapsed_s'],'2.5');self.assertEqual(frame['width_px'],1000)
            p=plane('floor','floor','floor',rectangle(4,3));p.anchor.frame_ref=frame['ref']
            req=PlanarRequest(expected_revision=0,planes=[p],complete_floor_boundary=True)
            response=client.post(f'/api/sweeps/{sid}/measurements',json=req.model_dump(mode='json'),headers=headers)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json()['state']['packet']['room']['floor_area_m2'],'12.0')
            self.assertEqual(client.get(f'/api/sweeps/{sid}/capture-export').status_code,200)

    def test_measurement_export_frames_correction_and_capture_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            store=Store(Path(directory));sid=store.create()['packet']['sweep']['id']
            image=io.BytesIO();Image.new('RGB',(1000,1000)).save(image,'JPEG')
            f=store.save_frame(sid,image.getvalue(),'synthetic-session','1.25')
            other=store.save_frame(sid,image.getvalue(),'synthetic-session','1.75')
            rid=store.apply(sid,'observe',0,'observe',{'kind':'book','fields':{'title':'SYNTHETIC'},'frame_ref':f['ref']},actor='manual')['record_id']
            p=plane('spine','book',rid,rectangle(.1,.5));p.anchor.frame_ref=f['ref']
            request=PlanarRequest(expected_revision=1,planes=[p])
            state=store.estimate_measurements(sid,request)
            self.assertEqual(state['packet']['books'][0]['spine_height_cm'],'50.0')
            with zipfile.ZipFile(io.BytesIO(store.export(sid,all_frames=True))) as archive:
                self.assertIn(other['saved_path'],archive.namelist())
                data=json.loads(archive.read('packet.json'))
                self.assertEqual(data['frames'][0]['capture_elapsed_s'],1.25)
                self.assertTrue(data['measurement_estimate']['source_hashes'])
            with self.assertRaises(Conflict):store.estimate_measurements(sid,request)
            store.apply(sid,'edit',2,'correct',{'record_id':rid,'fields':{'title':'changed'}},actor='manual')
            self.assertIsNone(store.state(sid)['packet']['books'][0]['spine_height_cm'])


if __name__=='__main__':unittest.main()
