"""Synthetic lifecycle tests only; never evidence of a real live demonstration."""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from library_claim.store import Store
from library_claim.demo_evidence import DemoEvidence


class DemoTests(unittest.TestCase):
    def test_fresh_timed_snapshot_retains_zero_observations_and_is_immutable(self):
        with tempfile.TemporaryDirectory() as directory:
            store=Store(Path(directory));demo=DemoEvidence(store);result=demo.begin('SYNTHETIC TEST')
            sid=result['state']['packet']['sweep']['id']
            self.assertEqual(result['state']['revision'],0)
            report=demo.finish(sid)
            self.assertGreaterEqual(report['elapsed_seconds'],0)
            self.assertEqual(report['observed_book_candidates'],0)
            before=demo.bundle_path(sid).read_bytes()
            store.apply(sid,'synthetic-add',0,'observe',{'kind':'book','fields':{'title':'SYNTHETIC'}},actor='manual')
            self.assertEqual(demo.finish(sid),report)
            self.assertEqual(demo.bundle_path(sid).read_bytes(),before)
            with zipfile.ZipFile(io.BytesIO(before)) as archive:
                self.assertEqual(json.loads(archive.read('claim_packet.json'))['books'],[])
                self.assertIn('report.html',archive.namelist())
                self.assertEqual(json.loads(archive.read('demo_manifest.json'))['source'],'user_owned_capture')

    def test_existing_sweep_cannot_be_relabelled_a_fresh_demo(self):
        with tempfile.TemporaryDirectory() as directory:
            store=Store(Path(directory));sid=store.create()['packet']['sweep']['id']
            with self.assertRaises(ValueError):DemoEvidence(store).finish(sid)
