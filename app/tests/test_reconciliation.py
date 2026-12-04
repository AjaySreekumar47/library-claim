import io
import tempfile
import unittest
from pathlib import Path
from PIL import Image
from library_claim.store import Store
from library_claim.vision import Candidate, FrameAnalysis
from library_claim.catalog import classify_catalog
from library_claim.packet import Book
from library_claim.packet import ClaimPacket, ObservationSource, Item
from library_claim.reconcile import association_plan


class ReconciliationTests(unittest.TestCase):
    def test_competing_candidates_are_not_merged_and_items_can_associate(self):
        packet = ClaimPacket(items=[Item(id='item')], observation_sources=[])
        # Isolated pure-function fixture: evidence validation is covered by store tests.
        packet.observation_sources.append(ObservationSource(record_id='item', basis='visual', frame_ref='prior',
            note='Frame analysis candidate; quality: usable', shelf_context='label A', appearance='green handle',
            bbox=[.1,.1,.4,.5], observed_text='cup'))
        candidate=Candidate(kind='item', location_in_frame='left', shelf_context='label A', appearance='green handle',
                            bbox=[.1,.1,.4,.5], description='cup')
        self.assertEqual(association_plan(packet,[candidate],'prior','usable'),['item'])
        self.assertEqual(association_plan(packet,[candidate,candidate],'prior','usable'),[None,None])
        self.assertEqual(association_plan(packet,[candidate],'prior','blurred'),[None])

    def test_overlap_preserves_copies_and_all_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            sid = store.create()['packet']['sweep']['id']
            image = io.BytesIO(); Image.new('RGB', (10,10)).save(image, 'JPEG')
            def submit(candidates):
                frame = store.save_frame(sid, image.getvalue())
                return store.apply_analysis(sid, frame['ref'], FrameAnalysis(quality='usable', candidates=candidates))
            def candidate(box, context='distinct shelf label A'):
                return Candidate(kind='book', title='same title', location_in_frame='shelf', bbox=box,
                                 shelf_context=context, appearance='red spine with white band')
            left = candidate([.1,.1,.2,.8]); right = candidate([.3,.1,.4,.8])
            first = submit([left,right])
            second = submit([candidate([.101,.1,.201,.8]), right])
            self.assertEqual(first['record_ids'], second['record_ids'])
            self.assertEqual(second['associated'], 2)
            packet = store.state(sid)['packet']
            self.assertEqual(len(packet['books']), 2)  # identical titles are distinct physical copies
            self.assertEqual(len(packet['observation_sources']), 4)
            self.assertEqual(len(packet['frames']), 2)
            store.apply(sid, 'edit', 2, 'correct', {'record_id': first['record_ids'][0], 'fields': {'title':'corrected'}}, actor='manual')
            submit([left,right])
            self.assertEqual(store.state(sid)['packet']['books'][0]['title'], 'corrected')
            uncertain = submit([candidate([.5,.1,.6,.8], context='')])
            self.assertEqual(uncertain['associated'], 0)
            packet = store.state(sid)['packet']
            self.assertEqual(len(packet['books']), 2)
            self.assertEqual(len(packet['unresolved_observations']),1)
            self.assertTrue(any('omitted from active totals' in r['reason'] for r in packet['review_queue']))

    def test_catalog_work_requires_observed_author_and_unique_complete_match(self):
        payload = {'numFound':1, 'docs':[{'key':'/works/OL1W','title':'Visible title','author_name':['Visible author']}]}
        book = Book(id='test', title='Visible title')
        self.assertEqual(classify_catalog(book,payload,'https://openlibrary.org/search.json','time').status,'ambiguous')
        book.author='Visible author'
        check = classify_catalog(book,payload,'https://openlibrary.org/search.json','time')
        self.assertEqual(check.status,'verified_work')
        self.assertEqual(book.isbn,''); self.assertEqual(book.edition,'')
        payload['numFound']=21
        self.assertEqual(classify_catalog(book,payload,'https://openlibrary.org/search.json','time').status,'ambiguous')
        payload['numFound']=2; payload['docs'] *= 2
        self.assertEqual(classify_catalog(book,payload,'https://openlibrary.org/search.json','time').status,'ambiguous')

    def test_catalog_result_cannot_apply_after_user_correction(self):
        with tempfile.TemporaryDirectory() as directory:
            store=Store(Path(directory)); sid=store.create()['packet']['sweep']['id']
            result=store.apply(sid,'add',0,'observe',{'kind':'book','fields':{'title':'before'}},actor='manual')
            book=Book(id=result['record_id'],title='before')
            check=classify_catalog(book,{'numFound':0,'docs':[]},'https://openlibrary.org/search.json','time')
            store.apply(sid,'correct',1,'correct',{'record_id':book.id,'fields':{'title':'after'}},actor='manual')
            self.assertFalse(store.save_catalog_check(sid,check))
