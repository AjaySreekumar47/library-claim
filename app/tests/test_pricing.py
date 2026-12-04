"""Synthetic protocol fixtures, not real inventory/ground truth. All HTTP is mocked."""
import asyncio
import io
import json
import tempfile
import unittest
import zipfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import httpx
from PIL import Image
from fastapi.testclient import TestClient

from library_claim.packet import Book, Item, Frame, ClaimPacket
from library_claim.pricing import OfferProvider, PricingRequest, price_packet, isbn13
from library_claim.store import Store, Conflict
from library_claim.server import create_app

ISBN = '9780306406157'
OTHER_ISBN = '9780140328721'


def listing(number='1', condition='1000', amount='20.10', country='US', currency='USD', isbn=ISBN):
    return {'itemId': f'v1|{number}|0', 'itemWebUrl': f'https://www.ebay.com/itm/{number}',
            'title': 'Protocol fixture', 'itemLocation': {'country': country}, 'buyingOptions': ['FIXED_PRICE'],
            'estimatedAvailabilities': [{'estimatedAvailabilityStatus': 'IN_STOCK'}],
            'conditionId': condition, 'condition': 'New' if condition == '1000' else 'Good',
            'price': {'value': amount, 'currency': currency}, 'localizedAspects': [{'name': 'ISBN', 'value': isbn}]}


def packet(books=None, items=None):
    return ClaimPacket(books=books if books is not None else [Book(id='b', frame_ref='f', isbn=ISBN, status='unidentified')],
                       items=items or [], frames=[Frame(ref='f', saved_path='frames/f.jpg')])


def request(**kwargs):
    return PricingRequest(expected_revision=0, country='US', currency='USD', **kwargs)


class PricingTests(unittest.IsolatedAsyncioTestCase):
    async def run_stage(self, value=None, req=None, docs=None, fail=False, bad_fx=False):
        docs = docs if docs is not None else [listing(), listing('2', '4000', '7.25')]
        calls = []
        def transport(r):
            calls.append(r)
            if fail:
                return httpx.Response(503, json={'error': 'unavailable'})
            if 'frankfurter' in r.url.host:
                if bad_fx:
                    return httpx.Response(200, json={'base': 'WRONG', 'rates': {}})
                return httpx.Response(200, json={'base': r.url.params['base'], 'date': '2026-12-01', 'rates': {r.url.params['symbols']: '1.25'}})
            country = r.headers['X-EBAY-C-MARKETPLACE-ID'].removeprefix('EBAY_')
            if r.url.path.endswith('/search'):
                return httpx.Response(200, json={'itemSummaries': [{'itemId': d['itemId']} for d in docs]})
            doc = next(d for d in docs if d['itemId'] == r.url.path.split('/')[-1])
            return httpx.Response(200, json={**doc, 'itemLocation': {'country': country}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
            provider = OfferProvider(client, token='offline-test-placeholder')
            result = await price_packet(value or packet(), req or request(), provider)
        self.assertTrue(all(r.url.host in {'api.ebay.com', 'api.frankfurter.dev'} for r in calls))
        return result, calls

    async def test_source_present_separate_new_used_and_provenance(self):
        result, calls = await self.run_stage()
        book = result.books[0]
        self.assertEqual(book.replacement_cost.amount, Decimal('20.10'))
        self.assertEqual(book.used_value.amount, Decimal('7.25'))
        self.assertEqual(result.totals.books_replacement_cost, Decimal('20.10'))
        proof = book.replacement_cost.provenance[0]
        self.assertEqual(proof.source_document['price']['value'], '20.10')
        self.assertEqual((proof.country, proof.currency, proof.condition), ('US', 'USD', 'New'))
        self.assertTrue(proof.retrieved_at and proof.source_sha256)
        self.assertNotIn('offline-test-placeholder', result.model_dump_json())
        self.assertEqual(len(calls), 3)

    async def test_absent_unavailable_and_missing_isbn_stay_unknown(self):
        for docs, fail in [([], False), (None, True)]:
            result, _ = await self.run_stage(docs=docs, fail=fail)
            self.assertIsNone(result.books[0].replacement_cost.amount)
            self.assertTrue(result.pricing_checks[0].reason)
        value = packet(); value.books[0].isbn = ''
        result, calls = await self.run_stage(value=value)
        self.assertEqual(calls, [])
        self.assertIn('ISBN', result.pricing_checks[0].reason)

    async def test_wrong_edition_condition_and_identity_rejected(self):
        for doc in [listing(isbn=OTHER_ISBN), listing(condition='7000')]:
            result, _ = await self.run_stage(docs=[doc])
            self.assertIsNone(result.books[0].replacement_cost.amount)
        value = packet(); value.books[0].edition = 'Observed edition'
        result, _ = await self.run_stage(value=value)
        self.assertIsNone(result.books[0].replacement_cost.amount)

    async def test_currency_conversion_is_sourced_decimal_math(self):
        result, calls = await self.run_stage(docs=[listing(amount='10.01', currency='EUR')])
        cost = result.books[0].replacement_cost
        self.assertEqual(cost.amount, Decimal('12.51250000'))
        self.assertTrue(cost.converted)
        self.assertEqual(cost.provenance[0].amount, Decimal('10.01'))
        self.assertEqual(cost.provenance[0].conversion['rate'], '1.25')
        self.assertEqual(cost.provenance[0].conversion['rate_date'], '2026-12-01')
        self.assertEqual(cost.currency, 'USD')

    async def test_appraisal_flags_and_high_value_excluded(self):
        for flag in ['rare', 'signed', 'antiquarian', 'high value reported by owner']:
            value = packet(); value.books[0].appraisal_note = flag
            result, calls = await self.run_stage(value=value)
            self.assertEqual(calls, [])
            self.assertEqual(result.books[0].status, 'needs_appraisal')
            self.assertIsNone(result.totals.books_replacement_cost)
        result, _ = await self.run_stage(req=request(appraisal_threshold='20'))
        self.assertEqual(result.books[0].status, 'needs_appraisal')
        self.assertTrue(result.pricing_checks[0].appraisal_evidence)
        self.assertIsNone(result.books[0].replacement_cost.amount)

    async def test_art_asks_about_print_and_no_price_without_answer(self):
        for answer in [None, False]:
            value = packet(books=[], items=[Item(id='art', frame_ref='f', category='portrait', is_print=answer)])
            result, calls = await self.run_stage(value=value)
            self.assertEqual(calls, [])
            self.assertEqual(result.items[0].status, 'needs_appraisal')
            self.assertIn('print?', result.pricing_checks[0].reason)

    async def test_nonbook_comparable_range_requires_supported_features(self):
        value = packet(books=[], items=[Item(id='i', frame_ref='f', category='chair', description='wooden chair')])
        selection = {'offer_ids': ['v1|1|0', 'v1|2|0'], 'rationale': 'Same visible material and type', 'matching_features': ['wooden', 'chair']}
        req = request(item_comparables={'i': selection})
        docs = [listing(), listing('2', amount='30')]
        for doc in docs: doc['title'] = 'wooden chair'
        result, _ = await self.run_stage(value=value, req=req, docs=docs)
        self.assertEqual(result.items[0].replacement_cost.low, Decimal('20.10'))
        self.assertEqual(result.items[0].replacement_cost.high, Decimal('30'))
        self.assertEqual(len(result.items[0].replacement_cost.provenance), 2)
        docs[1]['title'] = 'unrelated object'
        result, _ = await self.run_stage(value=value, req=req, docs=docs)
        self.assertIsNone(result.items[0].replacement_cost.low)

    async def test_same_ten_books_second_country_excluded_from_totals(self):
        value = packet(books=[Book(id=str(i), frame_ref='f', isbn=ISBN, status='unidentified') for i in range(10)])
        req = request(second_country='GB', second_currency='GBP', comparison_book_ids=[b.id for b in value.books])
        result, calls = await self.run_stage(value=value, req=req)
        self.assertEqual(len(result.country_comparisons), 10)
        self.assertEqual({c.record_id for c in result.country_comparisons}, {b.id for b in result.books})
        self.assertEqual(result.totals.books_replacement_cost, Decimal('201'))
        self.assertEqual(result.country_comparisons[0].replacement_cost.currency, 'GBP')
        self.assertTrue(any(r.headers.get('X-EBAY-C-MARKETPLACE-ID') == 'EBAY_GB' for r in calls))
        # Repeated ISBNs share retrieval, never physical record identity.
        self.assertLess(len(calls), 10)

    async def test_no_credential_makes_no_http_call(self):
        def deny(r): raise AssertionError('Unexpected network request')
        async with httpx.AsyncClient(transport=httpx.MockTransport(deny)) as client:
            result = await price_packet(packet(), request(), OfferProvider(client, token=''))
        self.assertIn('token', result.pricing_checks[0].reason)

    async def test_missing_rate_cannot_fall_back_to_native_amount(self):
        result, _ = await self.run_stage(docs=[listing(currency='EUR')], bad_fx=True)
        self.assertIsNone(result.books[0].replacement_cost.amount)
        self.assertIn('exchange rate', result.pricing_checks[0].reason)

    async def test_second_country_high_value_also_excludes_primary_values(self):
        value = packet(books=[Book(id=str(i), frame_ref='f', isbn=ISBN, status='unidentified') for i in range(10)])
        req = request(second_country='GB', second_currency='GBP', comparison_book_ids=[b.id for b in value.books], appraisal_threshold='24')
        result, _ = await self.run_stage(value=value, req=req)
        self.assertEqual(result.books[0].status, 'needs_appraisal')
        self.assertIsNone(result.totals.books_replacement_cost)
        self.assertIsNone(result.country_comparisons[0].replacement_cost.amount)
        self.assertIn('appraisal_threshold_conversion', result.pricing_checks[0].appraisal_evidence[0].conversion)

    async def test_missing_saved_evidence_prevents_lookup(self):
        value = packet(); value.books[0].frame_ref = ''
        result, calls = await self.run_stage(value=value)
        self.assertEqual(calls, [])
        self.assertIn('Saved frame', result.pricing_checks[0].reason)


class PricingStoreTests(unittest.TestCase):
    def test_correction_invalidates_prices_and_stale_write_and_export(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory)); sid = store.create()['packet']['sweep']['id']
            image = io.BytesIO(); Image.new('RGB', (2, 2)).save(image, 'JPEG')
            frame = store.save_frame(sid, image.getvalue())
            result = store.apply(sid, 'observe', 0, 'observe', {'kind': 'book', 'fields': {'isbn': ISBN}, 'frame_ref': frame['ref']}, actor='manual')
            value = ClaimPacket.model_validate(store.state(sid)['packet'])
            priced, _ = asyncio.run(PricingTests().run_stage(value=value))
            store.save_pricing(sid, 1, priced)
            with zipfile.ZipFile(io.BytesIO(store.export(sid))) as archive:
                data = json.loads(archive.read('packet.json'))
                self.assertTrue(data['books'][0]['replacement_cost']['provenance'])
                self.assertIn(frame['saved_path'], archive.namelist())
            store.apply(sid, 'correction', 2, 'correct', {'record_id': result['record_id'], 'fields': {'isbn': OTHER_ISBN}}, actor='manual')
            current = store.state(sid)['packet']
            self.assertIsNone(current['books'][0]['replacement_cost']['amount'])
            with self.assertRaises(Conflict): store.save_pricing(sid, 1, priced)

    def test_api_missing_token_and_locale_validation(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', {'LIBRARY_EBAY_ACCESS_TOKEN': ''}):
            app = create_app(directory)
            with TestClient(app) as client:
                headers = {'Origin': 'http://127.0.0.1:4180'}
                sid = client.post('/api/sweeps', headers=headers, json={}).json()['packet']['sweep']['id']
                response = client.post(f'/api/sweeps/{sid}/pricing', headers=headers, json=request().model_dump(mode='json'))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['state']['packet']['sweep']['currency'], 'USD')
                bad = request().model_dump(mode='json'); bad['country'] = 'ZZ'
                self.assertEqual(client.post(f'/api/sweeps/{sid}/pricing', headers=headers, json=bad).status_code, 422)

    def test_isbn_checksum(self):
        self.assertEqual(isbn13('0-306-40615-2'), ISBN)
        self.assertEqual(isbn13('9780306406158'), '')


if __name__ == '__main__': unittest.main()
