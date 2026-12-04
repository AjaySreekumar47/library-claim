"""Offline readiness/provenance tests, not claimed metric-accuracy tests."""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError

from library_claim.measurement import MeasurementRequest, assess_measurement, ROOM_FIELDS
from library_claim.packet import Book, ClaimPacket, Frame, ScaleAnchor
from library_claim.server import create_app
from library_claim.store import Store, Conflict


def anchor(ref='f'):
    # Synthetic instrument metadata only; no real library dimensions.
    return ScaleAnchor(frame_ref=ref, description='Synthetic rigid board', width_m='0.2', height_m='0.1',
        dimension_source='Synthetic manufacturer specification', corners=[(.1,.1),(.8,.1),(.8,.7),(.1,.7)])


class MeasurementTests(unittest.TestCase):
    def setUp(self):
        self.packet = ClaimPacket(books=[Book(id='b', frame_ref='f')], frames=[Frame(ref='f', saved_path='frames/f.jpg')])

    def assert_unknown(self, packet):
        for field in ROOM_FIELDS:
            self.assertIsNone(getattr(packet.room, field), field)
        self.assertEqual(packet.room.scale_method, '')
        self.assertIsNone(packet.room.confidence)
        self.assertIsNone(packet.measurement_assessment.confidence)
        self.assertIsNone(packet.books[0].spine_height_cm)
        self.assertIsNone(packet.books[0].spine_thickness_cm)
        self.assertIsNone(packet.totals.shelf_run_m)

    def test_valid_calibration_inputs_do_not_claim_a_solved_calibration(self):
        request = MeasurementRequest(expected_revision=0, anchor=anchor(), wall_coverage='reported_complete', wall_frame_refs=['f'])
        # Even with coherent planar anchor inputs, geometry/depth is unsupported.
        with patch('httpx.AsyncClient.get', side_effect=AssertionError('No network allowed')):
            result = assess_measurement(self.packet, request)
        self.assert_unknown(result)
        self.assertEqual(result.measurement_assessment.status, 'unsupported_capture')
        self.assertEqual(result.measurement_assessment.anchor, anchor())
        self.assertEqual(result.measurement_assessment.frame_refs, ['f'])
        self.assertIn('user-reported only', ' '.join(i.reason for i in result.measurement_assessment.issues))

    def test_missing_calibration(self):
        result = assess_measurement(self.packet, MeasurementRequest(expected_revision=0))
        self.assert_unknown(result)
        self.assertIn('Metric calibration missing', result.measurement_assessment.issues[0].reason)

    def test_incomplete_walls_are_not_closed_by_assumption(self):
        result = assess_measurement(self.packet, MeasurementRequest(expected_revision=0, anchor=anchor(),
            room_shape='rectangular', wall_coverage='incomplete', wall_frame_refs=['f']))
        self.assert_unknown(result)
        self.assertTrue(any('Incomplete' in i.reason for i in result.measurement_assessment.issues))

    def test_non_rectangular_geometry_is_not_a_bounding_rectangle(self):
        result = assess_measurement(self.packet, MeasurementRequest(expected_revision=0, anchor=anchor(),
            room_shape='non_rectangular', wall_coverage='reported_complete', wall_frame_refs=['f']))
        self.assert_unknown(result)
        self.assertTrue(any('closed floor polygon' in i.reason for i in result.measurement_assessment.issues))
        self.assertEqual(result.measurement_assessment.room_shape, 'non_rectangular')

    def test_degenerate_or_crossed_calibration_corners_rejected(self):
        for corners in [[(.1,.1)]*4, [(0,0),(1,1),(0,1),(1,0)], [(0,0),(1,0),(1,1)], [(0,0),(2,0),(1,1),(0,1)]]:
            data = anchor().model_dump(); data['corners'] = corners
            with self.assertRaises(ValidationError): ScaleAnchor.model_validate(data)

    def test_predicted_dimensions_and_confidence_cannot_be_submitted(self):
        for field in ['length_m', 'spine_height_cm', 'confidence', 'floor_area_m2', 'ground_truth_path']:
            with self.assertRaises(ValidationError):
                MeasurementRequest.model_validate({'expected_revision': 0, field: 1})
        self.packet.books[0].spine_height_cm = 123
        result = assess_measurement(self.packet, MeasurementRequest(expected_revision=0))
        self.assert_unknown(result)  # An unsupported preexisting value is not legitimized.

    def test_unknown_frame_reference_rejected(self):
        with self.assertRaises(ValidationError):
            assess_measurement(self.packet, MeasurementRequest(expected_revision=0, anchor=anchor('missing')))


class MeasurementStoreTests(unittest.TestCase):
    def test_saved_anchor_frame_is_exported_and_integrity_checked(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory)); sid = store.create()['packet']['sweep']['id']
            image = io.BytesIO(); Image.new('RGB', (20,20)).save(image, 'JPEG')
            frame = store.save_frame(sid, image.getvalue())
            req = MeasurementRequest(expected_revision=0, anchor=anchor(frame['ref']))
            state = store.assess_measurements(sid, req)
            self.assertEqual(state['revision'], 1)
            with zipfile.ZipFile(io.BytesIO(store.export(sid))) as archive:
                payload = json.loads(archive.read('packet.json'))
                self.assertEqual(payload['measurement_assessment']['anchor']['frame_ref'], frame['ref'])
                self.assertEqual(payload['frames'][0]['sha256'], frame['sha256'])
                self.assertEqual(payload['frames'][0]['captured_at'], frame['captured_at'])
                self.assertIn(frame['saved_path'], archive.namelist())
            with self.assertRaises(Conflict): store.assess_measurements(sid, req)
            other = store.create()['packet']['sweep']['id']
            with self.assertRaises(ValueError): store.assess_measurements(other, req)
            store.frame_path(sid, frame['ref']).write_bytes(b'changed')
            with self.assertRaises(ValueError): store.assess_measurements(sid, req.model_copy(update={'expected_revision': 1}))

    def test_http_missing_anchor_assessment_and_review(self):
        with tempfile.TemporaryDirectory() as directory, TestClient(create_app(directory)) as client:
            headers = {'Origin': 'http://127.0.0.1:4180'}
            sid = client.post('/api/sweeps', headers=headers, json={}).json()['packet']['sweep']['id']
            response = client.post(f'/api/sweeps/{sid}/measurement-assessment', headers=headers,
                                   json={'expected_revision': 0, 'room_shape': 'non_rectangular', 'wall_coverage': 'incomplete'})
            self.assertEqual(response.status_code, 200)
            packet = response.json()['state']['packet']
            self.assertIsNone(packet['room']['floor_area_m2'])
            self.assertTrue(any('Non-rectangular' in i['reason'] for i in packet['review_queue']))


if __name__ == '__main__': unittest.main()
