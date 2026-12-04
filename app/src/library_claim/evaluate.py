"""Offline assignment evaluator. Never mutates predictions or ground-truth inputs."""
import argparse
import csv
import hashlib
import io
import json
import unicodedata
from decimal import Decimal, InvalidOperation
from pathlib import Path
from .packet import ClaimPacket, finalize_packet
from .outputs import numeric_json

PROTOCOL = {
    'version':'1.0', 'confidence_threshold':Decimal('.90'),
    'confidently_wrong_denominator':'all human-legible ground-truth physical book spines',
    'confidently_wrong_numerator':'wrong mapped legible title claims plus unmatched title claims, with id_confidence >= 0.90',
    'title_matching':'Unicode NFKC, casefold, collapse whitespace; no fuzzy matching',
    'sample_rule':'all 20 measured spines (both dimensions) and all 15 price checks must meet their tolerance; no mean-error-only pass',
    'missing_prediction':'failure when ground truth and physical correspondence are evaluable',
    'missing_confidence':'nonempty title claim with null confidence makes confidently-wrong bar not_evaluable',
    'thresholds':{'book_count':Decimal('.05'),'title_recall':Decimal('.70'),'confidently_wrong':Decimal('.03'),
        'spine_dimensions':Decimal('.15'),'book_prices':Decimal('.25'),'item_recall':Decimal('.80'),
        'floor_area':Decimal('.10'),'wall_area':Decimal('.15')},
}


def norm(value):return ' '.join(unicodedata.normalize('NFKC',str(value or '')).casefold().split())
def yes(value):return norm(value) in {'yes','true','1'}
def num(value):
    try:
        result=Decimal(str(value))
        return result if result.is_finite() and result>=0 else None
    except (InvalidOperation,TypeError,ValueError):return None
def relative(predicted,truth):return abs(predicted-truth)/truth if predicted is not None and truth is not None and truth>0 else None


def evaluate(packet, ground_truth, matches_path, dataset_label):
    if dataset_label not in {'real','synthetic'}:raise ValueError('Explicit dataset label required')
    packet=finalize_packet(packet)
    root=Path(ground_truth); hashes={};warnings=[]
    def read(path):
        path=Path(path)
        if not path.is_file():warnings.append('Missing input: '+path.name);return []
        raw=path.read_bytes();hashes[path.name]=hashlib.sha256(raw).hexdigest()
        return [{k:(v or '').strip() for k,v in row.items() if k is not None} for row in csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
                if any((v or '').strip() for k,v in row.items() if k is not None)]
    data={name:read(root/(name+'.csv')) for name in ['session','books','spine_measurements','price_checks','non_book_items','room_measurements','shelving_units']}
    mapping_rows=read(matches_path)
    sessions=[r for r in data['session'] if r.get('true_book_count')]
    session=sessions[0] if len(sessions)==1 else {}
    if len(sessions)!=1:warnings.append('Exactly one completed session with independent true_book_count is required.')
    books=[r for r in data['books'] if r.get('spine_legible') or r.get('hand_read_title')]
    items=[r for r in data['non_book_items'] if r.get('category') or r.get('description')]
    def index(rows,key):
        ids=[r.get(key,'') for r in rows]
        if '' in ids or len(ids)!=len(set(ids)):raise ValueError('Observed rows require unique nonempty '+key)
        return {r[key]:r for r in rows}
    truth_books=index(books,'book_id');truth_items=index(items,'item_id')
    predicted={'book':{b.id:b for b in packet.books},'item':{i.id:i for i in packet.items}}
    truth={'book':truth_books,'item':truth_items};mapping={'book':{},'item':{}};used={'book':set(),'item':set()}
    for row in mapping_rows:
        kind=row.get('kind');gid=row.get('ground_truth_id');pid=row.get('prediction_id','')
        if kind not in truth or gid not in truth[kind] or gid in mapping[kind]:raise ValueError('Invalid or duplicate physical-item match')
        if pid and (pid not in predicted[kind] or pid in used[kind]):raise ValueError('Predictions must map one-to-one to physical ground truth')
        mapping[kind][gid]=pid
        if pid:used[kind].add(pid)
    complete={k:set(mapping[k])==set(truth[k]) for k in truth}
    results={}
    def metric(name,status,sample_size,denominator,error=None,**details):
        results[name]={'status':status,'sample_size':sample_size,'denominator':denominator,'error':error,**details}
    true_count=num(session.get('true_book_count'))
    count_error=relative(Decimal(len(packet.books)),true_count)
    metric('book_count','not_evaluable' if count_error is None else 'pass' if count_error<=Decimal('.05') else 'fail',
           1 if count_error is not None else 0,true_count,count_error,predicted=len(packet.books),threshold=Decimal('.05'))
    legible={gid:r for gid,r in truth_books.items() if yes(r.get('spine_legible'))}
    title_truth_ok=bool(legible) and all(r.get('hand_read_title') for r in legible.values()) and complete['book']
    correct=sum(bool(mapping['book'].get(gid)) and norm(predicted['book'][mapping['book'][gid]].title)==norm(r['hand_read_title']) for gid,r in legible.items())
    recall=Decimal(correct)/len(legible) if legible else None
    metric('legible_title_identification','not_evaluable' if not title_truth_ok else 'pass' if recall>=Decimal('.70') else 'fail',
           len(legible),len(legible),None if recall is None else 1-recall,correct=correct,recall=recall,threshold=Decimal('.70'),
           reason='Requires complete physical matching and a hand-read title for every declared legible spine.')
    claims=[b for b in packet.books if b.title.strip()]
    unknown_confidence=sum(b.id_confidence is None for b in claims)
    confident=[b for b in claims if b.id_confidence is not None and b.id_confidence>=Decimal('.90')]
    inverse={pid:gid for gid,pid in mapping['book'].items() if pid}
    wrong=[];unjudgeable=[]
    for b in confident:
        gid=inverse.get(b.id)
        if gid is None:wrong.append(b.id)
        elif gid not in legible:unjudgeable.append(b.id)
        elif norm(b.title)!=norm(legible[gid]['hand_read_title']):wrong.append(b.id)
    wrong_rate=Decimal(len(wrong))/len(legible) if legible else None
    judgeable=title_truth_ok and not unknown_confidence and not unjudgeable
    metric('confidently_wrong','not_evaluable' if not judgeable else 'pass' if wrong_rate<=Decimal('.03') else 'fail',
           len(confident),len(legible),wrong_rate,wrong_count=len(wrong),wrong_prediction_ids=wrong,
           confidence_threshold=Decimal('.90'),threshold=Decimal('.03'),unknown_confidence_claims=unknown_confidence,
           unjudgeable_confident_claims=unjudgeable,denominator_definition=PROTOCOL['confidently_wrong_denominator'])
    n_items=num(session.get('non_book_item_count'))
    item_ready=bool(items) and n_items==len(items) and complete['item'] and all(r.get('category') for r in items)
    found=sum(bool(mapping['item'].get(gid)) and norm(predicted['item'][mapping['item'][gid]].category)==norm(r['category']) for gid,r in truth_items.items())
    item_recall=Decimal(found)/len(items) if items else None
    metric('non_book_detection','not_evaluable' if not item_ready else 'pass' if item_recall>=Decimal('.80') else 'fail',
           len(items),len(items),None if item_recall is None else 1-item_recall,correct_category_matches=found,recall=item_recall,threshold=Decimal('.80'))

    def sample_metric(name,rows,minimum,tolerance,evaluate_row,identity_key):
        samples=[evaluate_row(row) for row in rows]
        valid_truth=all(s['truth_valid'] for s in samples)
        enough=len({r.get(identity_key) for r in rows if r.get(identity_key)})>=minimum
        ready=enough and valid_truth and complete['book']
        errors=[e for s in samples for e in s['errors'] if e is not None]
        passed=sum(all(e is not None and e<=tolerance for e in s['errors']) for s in samples)
        metric(name,'not_evaluable' if not ready else 'pass' if passed==len(samples) else 'fail',len(samples),len(samples),
               max(errors) if errors else None,minimum_sample_size=minimum,passing_samples=passed,threshold=tolerance,
               missing_or_incomparable_values=sum(e is None for s in samples for e in s['errors']),
               aggregation='maximum relative error; every required value must be within tolerance',samples=samples)
    def spine(row):
        b=predicted['book'].get(mapping['book'].get(row.get('book_id')))
        gt=[num(row.get(k)) for k in ['spine_height_cm','spine_thickness_cm']]
        values=[b.spine_height_cm,b.spine_thickness_cm] if b else [None,None]
        return {'id':row.get('measurement_id'),'book_id':row.get('book_id'),'truth_valid':all(v is not None and v>0 for v in gt) and row.get('book_id') in truth_books,
                'errors':[relative(p,g) for p,g in zip(values,gt)],'predicted':values,'ground_truth':gt,'reason':'Missing prediction is a failed sample, not an exclusion.'}
    spines=[r for r in data['spine_measurements'] if r.get('book_id') or r.get('spine_height_cm') or r.get('spine_thickness_cm')]
    index(spines,'measurement_id')
    sample_metric('spine_dimensions',spines,20,Decimal('.15'),spine,'book_id')
    def price(row):
        b=predicted['book'].get(mapping['book'].get(row.get('book_id')))
        converted=bool(row.get('converted_amount'))
        gt=num(row.get('converted_amount') if converted else row.get('original_amount'))
        currency=row.get('target_currency') if converted else row.get('original_currency')
        kind=row.get('value_type');cost=getattr(b,kind,None) if b and kind in {'replacement_cost','used_value'} else None
        valid=(gt is not None and gt>0 and bool(currency) and row.get('book_id') in truth_books and bool(row.get('source_type'))
               and bool(row.get('source_url')) and bool(row.get('retrieved_at')) and kind in {'replacement_cost','used_value'})
        comparable=(cost is not None and cost.currency==currency and bool(cost.provenance)
                    and bool(session.get('country')) and packet.sweep.country==session.get('country')
                    and norm(row.get('shipping_included')) in {'no','false','0'}
                    and norm(row.get('tax_included')) in {'source_amount_only','no_additional_tax'})
        if comparable:
            comparable=all(norm(p.source_type)==norm(row['source_type']) for p in cost.provenance)
            if row.get('condition'):comparable=comparable and any(norm(p.condition)==norm(row['condition']) for p in cost.provenance)
            if row.get('matched_isbn'):
                from .pricing import isbn13
                comparable=comparable and bool(isbn13(row['matched_isbn'])) and isbn13(b.isbn)==isbn13(row['matched_isbn'])
            if row.get('matched_edition'):comparable=comparable and norm(b.edition)==norm(row['matched_edition'])
            if row.get('matched_title'):comparable=comparable and norm(b.title)==norm(row['matched_title'])
        error=relative(cost.amount,gt) if comparable else None
        return {'id':row.get('check_id'),'book_id':row.get('book_id'),'truth_valid':bool(valid),'errors':[error],
                'predicted':cost.amount if cost else None,'ground_truth':gt,'currency':currency,
                'reason':'Comparable source/condition/edition, locale, currency and checkout basis' if comparable else 'Missing value or source type, condition, edition, locale, currency or checkout-basis mismatch; sample fails, not dropped.'}
    prices=[r for r in data['price_checks'] if r.get('book_id') or r.get('original_amount') or r.get('converted_amount')]
    index(prices,'check_id')
    sample_metric('book_prices',prices,15,Decimal('.25'),price,'book_id')
    for field,tolerance,conventions in [('floor_area_m2',Decimal('.10'),{'floor_footprint','floor_area'}),('wall_area_m2',Decimal('.15'),{'gross_wall_envelope','gross'})]:
        rows=[r for r in data['room_measurements'] if r.get('measurement_type') in {field,field.removesuffix('_m2')} and r.get('measured_value')]
        amounts=[num(r.get('measured_value')) for r in rows]
        valid=bool(rows) and all(v is not None and v>0 for v in amounts) and all(r.get('unit') in {'m2','m^2','m²'} and norm(r.get('area_convention')) in conventions for r in rows)
        if len(rows)>1:valid=valid and all(r.get('segment_id') for r in rows) and len({r['segment_id'] for r in rows})==len(rows)
        total=sum(amounts,Decimal(0)) if valid else None
        error=relative(getattr(packet.room,field),total)
        metric(field,'not_evaluable' if not valid else 'pass' if error is not None and error<=tolerance else 'fail',len(rows),total,error,
               denominator_unit='m2',predicted=getattr(packet.room,field),threshold=tolerance,
               reason='Requires explicit independently measured total or non-overlapping unique segments in m2 with matching area convention. No rectangle inferred from tape lengths.')
    eligibility={
        'permission_confirmed':yes(session.get('permission_confirmed')),
        'enclosed_room':yes(session.get('enclosed_room_confirmed')),
        'at_least_60_books':true_count is not None and true_count>=60,
        'at_least_2_shelving_units':(num(session.get('shelving_unit_count')) or 0)>=2,
        'at_least_8_non_book_items':(n_items or 0)>=8,
        'book_list_matches_independent_count':true_count==len(books),
        'complete_book_physical_mapping':complete['book'],'complete_item_physical_mapping':complete['item']}
    return {'dataset_label':dataset_label,'not_real_world_accuracy':dataset_label=='synthetic','protocol':PROTOCOL,
        'input_sha256':hashes,'prediction_sha256':hashlib.sha256(numeric_json(packet).encode()).hexdigest(),
        'eligibility':eligibility,'pass_bars':results,'warnings':warnings,
        'overall_pass':all(eligibility.values()) and all(m['status']=='pass' for m in results.values()),
        'manual_checks_remaining':['permission documentation','ground truth frozen before tuning','same 10 books second-country sourced comparisons','live voice/camera/correction demo','architecture note and actual failure log','measurement/evidence validity and price-source equivalence review']}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--packet',required=True,type=Path);parser.add_argument('--ground-truth',required=True,type=Path)
    parser.add_argument('--matches',required=True,type=Path);parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--dataset-label',required=True,choices=['real','synthetic'])
    args=parser.parse_args()
    destination=args.output.resolve()
    reference=Path(__file__).resolve().parents[3]/'reference'
    if destination.is_relative_to(args.ground_truth.resolve()) or destination.is_relative_to(reference) or destination in {args.packet.resolve(),args.matches.resolve()}:
        parser.error('Output must not overwrite ground truth or input files')
    packet=ClaimPacket.model_validate(json.loads(args.packet.read_text(encoding='utf-8'),parse_float=Decimal))
    result=evaluate(packet,args.ground_truth,args.matches,args.dataset_label)
    destination.parent.mkdir(parents=True,exist_ok=True);destination.write_text(numeric_json(result)+'\n',encoding='utf-8')
    print('Evaluation saved. Dataset label: '+args.dataset_label+'. Inspect eligibility, denominators and not_evaluable results.')


if __name__=='__main__':main()
