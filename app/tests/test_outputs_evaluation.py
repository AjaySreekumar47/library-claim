"""All inventory, prices and ground truth here are SYNTHETIC TEMPORARY FIXTURES."""
import csv
import io
import json
import tempfile
import unittest
import zipfile
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from library_claim.packet import (Book, ClaimPacket, Item, Room, Sweep, ReplacementCost, UsedValue, OfferEvidence)
from library_claim.outputs import numeric_json, html_report, export_schema
from library_claim.evaluate import evaluate
from library_claim.store import Store
from library_claim.telemetry import usage_snapshot, measured
from library_claim.vision import GeminiFrameStage


def write_csv(root,name,rows,fields=None):
    fields=fields or list(rows[0])
    with (root/name).open('w',newline='',encoding='utf-8') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows)


def synthetic_dataset(root):
    """An exact arithmetic fixture, never an observed library or accuracy result."""
    books=[{'book_id':str(i),'spine_legible':'yes','hand_read_title':'SYNTHETIC '+str(i)} for i in range(60)]
    items=[{'item_id':'i'+str(i),'category':'synthetic object','description':'synthetic'} for i in range(8)]
    write_csv(root,'books.csv',books);write_csv(root,'non_book_items.csv',items)
    write_csv(root,'session.csv',[{'true_book_count':'60','non_book_item_count':'8','shelving_unit_count':'2','permission_confirmed':'yes','enclosed_room_confirmed':'yes','country':'US'}])
    write_csv(root,'shelving_units.csv',[{'shelving_unit_id':'s0'},{'shelving_unit_id':'s1'}])
    write_csv(root,'spine_measurements.csv',[{'measurement_id':str(i),'book_id':str(i),'spine_height_cm':'20','spine_thickness_cm':'2'} for i in range(20)])
    write_csv(root,'price_checks.csv',[{'check_id':str(i),'book_id':str(i),'value_type':'replacement_cost',
        'source_type':'marketplace_asking_price','source_url':'https://example.invalid/synthetic','retrieved_at':'synthetic',
        'original_amount':'10','original_currency':'USD','shipping_included':'no','tax_included':'source_amount_only'} for i in range(15)])
    write_csv(root,'room_measurements.csv',[
        {'measurement_type':'floor_area','measured_value':'12','unit':'m2','area_convention':'floor_footprint'},
        {'measurement_type':'wall_area','measured_value':'35','unit':'m2','area_convention':'gross_wall_envelope'}])
    write_csv(root,'matches.csv',[{'kind':'book','ground_truth_id':str(i),'prediction_id':str(i)} for i in range(60)]+
        [{'kind':'item','ground_truth_id':'i'+str(i),'prediction_id':'i'+str(i)} for i in range(8)])
    proof=OfferEvidence(url='https://example.invalid/synthetic',api_url='https://example.invalid/synthetic',retrieved_at='synthetic',country='US',currency='USD',amount=10,
        condition='New',match_basis='SYNTHETIC only',source_document={},source_sha256='synthetic')
    return ClaimPacket(sweep=Sweep(country='US',currency='USD'),books=[Book(id=str(i),title='SYNTHETIC '+str(i),status='identified',id_confidence=Decimal('.95'),
        spine_height_cm=20,spine_thickness_cm=2,replacement_cost=ReplacementCost(amount=10,currency='USD',provenance=[proof])) for i in range(60)],
        items=[Item(id='i'+str(i),category='synthetic object') for i in range(8)],room=Room(floor_area_m2=12,wall_area_m2=35))


class EvaluationTests(unittest.TestCase):
    def test_synthetic_all_bars_and_exact_thresholds(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);packet=synthetic_dataset(root)
            result=evaluate(packet,root,root/'matches.csv','synthetic')
            self.assertTrue(result['overall_pass']);self.assertTrue(result['not_real_world_accuracy'])
            self.assertEqual(result['pass_bars']['spine_dimensions']['sample_size'],20)
            self.assertEqual(result['pass_bars']['book_prices']['denominator'],15)
            packet.books[0].spine_height_cm=23  # exactly 15%
            self.assertEqual(evaluate(packet,root,root/'matches.csv','synthetic')['pass_bars']['spine_dimensions']['status'],'pass')
            packet.books[0].spine_height_cm=Decimal('23.0001')
            self.assertEqual(evaluate(packet,root,root/'matches.csv','synthetic')['pass_bars']['spine_dimensions']['status'],'fail')

    def test_missing_predictions_do_not_shrink_denominator(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);packet=synthetic_dataset(root);packet.books[0].spine_height_cm=None
            packet.books[0].replacement_cost.amount=None;packet.room.floor_area_m2=None
            packet.books[1].title='wrong';packet.books[2].title='also wrong'
            result=evaluate(packet,root,root/'matches.csv','synthetic')['pass_bars']
            for key in ['spine_dimensions','book_prices','floor_area_m2','confidently_wrong']:self.assertEqual(result[key]['status'],'fail')
            self.assertEqual(result['confidently_wrong']['denominator'],60)
            self.assertEqual(result['confidently_wrong']['wrong_count'],2)

    def test_confidence_missing_and_wrong_source_are_not_passes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);packet=synthetic_dataset(root);packet.books[0].id_confidence=None
            packet.books[0].replacement_cost.provenance[0].source_type='different_source'
            result=evaluate(packet,root,root/'matches.csv','synthetic')
            self.assertEqual(result['pass_bars']['confidently_wrong']['status'],'not_evaluable')
            self.assertEqual(result['pass_bars']['book_prices']['status'],'fail')

    def test_blank_ground_truth_is_not_an_accuracy_result_and_readonly(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);write_csv(root,'books.csv',[{'book_id':'slot','spine_legible':'','hand_read_title':''}])
            before=(root/'books.csv').read_bytes()
            result=evaluate(ClaimPacket(),root,root/'matches.csv','synthetic')
            self.assertFalse(result['overall_pass']);self.assertEqual(result['pass_bars']['book_count']['status'],'not_evaluable')
            self.assertEqual(before,(root/'books.csv').read_bytes())

    def test_duplicate_title_matching_cannot_be_many_to_one(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);packet=synthetic_dataset(root)
            write_csv(root,'matches.csv',[{'kind':'book','ground_truth_id':'0','prediction_id':'0'},{'kind':'book','ground_truth_id':'1','prediction_id':'0'}])
            with self.assertRaises(ValueError):evaluate(packet,root,root/'matches.csv','synthetic')

    def test_count_recall_and_area_failures_are_reported(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);packet=synthetic_dataset(root)
            packet.books.extend(Book(id='extra'+str(i)) for i in range(4))
            for b in packet.books[:19]:b.title='wrong'
            packet.items[0].category='wrong';packet.items[1].category='wrong'
            packet.room.floor_area_m2=Decimal('13.21');packet.room.wall_area_m2=Decimal('40.26')
            result=evaluate(packet,root,root/'matches.csv','synthetic')['pass_bars']
            for key in ['book_count','legible_title_identification','non_book_detection','floor_area_m2','wall_area_m2']:
                self.assertEqual(result[key]['status'],'fail',key)


class OutputTests(unittest.TestCase):
    def test_exact_decimal_json_and_contract_fields(self):
        packet=ClaimPacket(books=[Book(id='b',status='identified',replacement_cost=ReplacementCost(amount=Decimal('.1')+Decimal('.2')))])
        raw=numeric_json(packet);data=json.loads(raw,parse_float=Decimal)
        self.assertEqual(data['books'][0]['replacement_cost']['amount'],Decimal('.3'))
        self.assertNotIn('"amount":"',raw)
        self.assertTrue({'sweep','room','books','items','totals','review_queue'}<=data.keys())
        self.assertTrue({'length_m','width_m','height_m','floor_area_m2','wall_area_m2','shelved_wall_area_m2','scale_method','confidence'}<=data['room'].keys())
        self.assertTrue({'id','captured_at','device','duration_s','country','currency'}<=data['sweep'].keys())
        self.assertTrue({'id','shelf','position','frame_ref','status','title','author','edition','isbn','spine_height_cm','spine_thickness_cm','id_confidence','replacement_cost','used_value'}<=data['books'][0].keys())
        self.assertTrue({'amount','source','url','retrieved_at','converted'}<=data['books'][0]['replacement_cost'].keys())
        self.assertTrue({'amount','source','url','retrieved_at','condition_assumed'}<=data['books'][0]['used_value'].keys())
        item=json.loads(numeric_json(Item(id='i')))
        self.assertTrue({'id','category','description','brand_model','frame_ref','dimensions_cm','status','replacement_cost','confidence'}<=item.keys())
        self.assertEqual(set(item['dimensions_cm']),{'w','h','d'})
        self.assertTrue({'low','high','source','url','retrieved_at'}<=item['replacement_cost'].keys())
        self.assertTrue({'book_count','books_identified','books_unidentified','shelf_run_m','books_replacement_cost','books_used_value','items_replacement_cost_low','items_replacement_cost_high','excluded_from_totals'}<=data['totals'].keys())
        self.assertNotIn('string',str(export_schema()['$defs']['ReplacementCost']['properties']['amount']))

    def test_report_escapes_inventory_and_rejects_script_urls(self):
        packet=ClaimPacket(books=[Book(id='b',title='<script>alert(1)</script>')])
        report=html_report(packet)
        self.assertNotIn('<script>',report);self.assertIn('&lt;script&gt;',report)
        for heading in ['Books','Room measurements','Deterministic totals','Review queue','Saved evidence']:self.assertIn(heading,report)
        from library_claim.outputs import link
        self.assertNotIn('href=',link('javascript:alert(1)','evil'))

    def test_zip_names_numbers_and_telemetry_do_not_change_revision(self):
        with tempfile.TemporaryDirectory() as d:
            store=Store(Path(d));state=store.create();sid=state['packet']['sweep']['id']
            with measured(lambda e:store.record_telemetry(sid,e),'synthetic_stage'):pass
            self.assertEqual(store.state(sid)['revision'],0)
            with zipfile.ZipFile(io.BytesIO(store.export(sid))) as archive:
                self.assertTrue({'claim_packet.json','packet.json','report.html','telemetry.json'}<=set(archive.namelist()))
                self.assertEqual(archive.read('claim_packet.json'),archive.read('packet.json'))
                data=json.loads(archive.read('claim_packet.json'))
                self.assertIsInstance(data['totals']['books_replacement_cost'],int)
                events=json.loads(archive.read('telemetry.json'));self.assertGreaterEqual(events[0]['latency_ms'],0);self.assertIsNone(events[0]['cost'])

    def test_usage_allowlist_never_records_provider_secrets(self):
        result=usage_snapshot({'total_token_count':12,'api_key':'DO_NOT_EXPORT','prompt':'secret','cost':123})
        self.assertEqual(result,{'total_token_count':12})


class ModelTelemetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_mock_sdk_usage_recorded_without_network(self):
        response=SimpleNamespace(text='{"quality":"usable","candidates":[]}',usage_metadata={'prompt_token_count':10,'candidates_token_count':5,'total_token_count':15})
        client=SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=AsyncMock(return_value=response))))
        events=[];stage=GeminiFrameStage(client,events.append)
        await stage.analyze(b'synthetic protocol bytes')
        self.assertEqual(events[0]['usage']['total_token_count'],15);self.assertIsNone(events[0]['cost'])
        self.assertGreaterEqual(events[0]['latency_ms'],0)


if __name__=='__main__':unittest.main()
