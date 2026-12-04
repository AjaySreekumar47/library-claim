"""Third-party bookshelf image evaluation. Isolated from live sweeps and catalog calls."""
import argparse
import asyncio
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import unicodedata

from PIL import Image, ImageOps

LABEL = 'Third-party bookshelf image evaluation'
DEFAULT_ROOT = Path('data/third_party/library_dataset')


def sha(data): return hashlib.sha256(data).hexdigest()
def now(): return datetime.now(timezone.utc).isoformat()
def read(path): return json.loads(path.read_text(encoding='utf-8'))
def write(path, value): path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def norm(text): return ' '.join(unicodedata.normalize('NFKC',text).casefold().split())


def score_image(annotations, prediction, legibility=None):
    """Image-local multiset title score; never merge physical copies across photos."""
    books=[r for r in annotations if r['not_book']=='False']
    if any(r['segmentation_merged_books']=='True' for r in annotations):
        raise ValueError('Merged-book regions make the count denominator ambiguous')
    candidates=[c for c in prediction['candidates'] if c['kind']=='book']
    labelled=[r for r in books if r['title'].strip() and r['not_in_db']=='False']
    predicted=Counter(norm(c['title']) for c in candidates if c.get('title','').strip())
    truth=Counter(norm(r['title']) for r in labelled)
    correct=sum((predicted & truth).values())
    result={'annotated_book_regions':len(books),'predicted_book_candidates':len(candidates),
        'signed_count_error':len(candidates)-len(books),'absolute_count_error':abs(len(candidates)-len(books)),
        'count_error_denominator':len(books),'relative_count_error':abs(len(candidates)-len(books))/len(books) if books else None,
        'all_annotated_titles':{'matched_titles':correct,'denominator':len(labelled),'recall':correct/len(labelled) if labelled else None,
            'predicted_nonempty_title_claims':sum(predicted.values()),'unmatched_title_claims':sum(predicted.values())-correct,
            'excluded_book_rows_without_catalog_title':len(books)-len(labelled),
            'definition':'Exact NFKC/casefold/whitespace-normalized title multiset overlap within this image; not spatial instance matching or a human-legible denominator.'},
        'human_legible_titles':{'status':'not_evaluated','reason':'No frozen pre-prediction human legibility labels.'}}
    if legibility is not None:
        legible=[r for r in labelled if legibility.get(r['mask_id'])=='yes']
        count=sum((predicted & Counter(norm(r['title']) for r in legible)).values())
        result['human_legible_titles']={'status':'evaluated' if legible else 'not_evaluable','matched_titles':count,'denominator':len(legible),
            'recall':count/len(legible) if legible else None,'unknown_legibility_rows':sum(v=='unknown' for v in legibility.values()),
            'definition':'Image-local title multiset overlap for frozen human-marked legible annotation rows; not spatial matching.'}
    return result


def offline_check(root):
    # One intentionally tiny SYNTHETIC check, not an accuracy result.
    row=lambda mask,title:{'mask_id':mask,'title':title,'not_book':'False','not_in_db':'False','segmentation_merged_books':'False'}
    annotations=[row('1','SYNTHETIC repeat'),row('2','SYNTHETIC repeat'),row('3','SYNTHETIC other')]
    prediction={'candidates':[{'kind':'book','title':'SYNTHETIC repeat'},{'kind':'book','title':'wrong'},{'kind':'item','title':''}]}
    score=score_image(annotations,prediction,{'1':'yes','2':'yes','3':'no'})
    assert score['annotated_book_regions']==3 and score['predicted_book_candidates']==2
    assert score['all_annotated_titles']['matched_titles']==1 and score['all_annotated_titles']['denominator']==3
    assert score['human_legible_titles']['matched_titles']==1 and score['human_legible_titles']['denominator']==2
    write(root/'offline_check.json',{'label':'SYNTHETIC scoring logic check, not real-world accuracy','passed':True,'checked_at':now(),'scoring_code_sha256':sha(Path(__file__).read_bytes()),'api_calls':0})


def prepare(root):
    if (root/'inference_manifest.json').exists(): raise ValueError('Sample already prepared; do not overwrite a frozen run')
    selection=read(root/'selection.json'); annotations=read(root/'selected_annotations.json')
    from .vision import PROMPT, generation_schema
    manifest={'label':LABEL,'prepared_at':now(),'selection_sha256':sha((root/'selection.json').read_bytes()),
        'model':os.getenv('LIBRARY_VISION_MODEL','gemini-3.8-flash'),'prompt_sha256':sha(PROMPT.encode()),
        'generation_schema_sha256':sha(json.dumps(generation_schema(),sort_keys=True).encode()),
        'preprocessing':'Pillow EXIF transpose, RGB, max width 960, aspect retained, JPEG quality 85; fixed before pilot, mirrors default browser frame size/quality (different JPEG encoder).',
        'images':[],'catalog_calls_permitted':False,'model_inputs':'Only preprocessed JPEG bytes plus existing vision.PROMPT; no annotations, inventory, OCR labels or image counts.'}
    (root/'model_inputs').mkdir(exist_ok=True); (root/'predictions').mkdir(exist_ok=True)
    for entry in selection['images']:
        data=(root/'inputs'/entry['image_id']).read_bytes()
        if sha(data)!=entry['sha256']:raise ValueError('Downloaded source hash changed')
        with Image.open(io.BytesIO(data)) as original:
            image=ImageOps.exif_transpose(original).convert('RGB'); original_size=image.size
            image.thumbnail((960,10000),Image.Resampling.LANCZOS)
            buffer=io.BytesIO();image.save(buffer,'JPEG',quality=85);payload=buffer.getvalue()
        path=root/'model_inputs'/entry['image_id'];path.write_bytes(payload)
        manifest['images'].append({'image_id':entry['image_id'],'path':'model_inputs/'+entry['image_id'],
            'sha256':sha(payload),'source_sha256':entry['sha256'],'source_dimensions':original_size,'model_dimensions':image.size})
    write(root/'inference_manifest.json',manifest)
    write(root/'scoring_freeze.json',{'label':LABEL,'frozen_at':now(),'annotation_sha256':sha((root/'selected_annotations.json').read_bytes()),
        'title_rule':'exact NFKC/casefold/collapsed whitespace multiset matching per image; duplicate multiplicity capped',
        'count_rule':'not_book=False annotation rows, including not_in_db books; zero merged-book-region images only; a reference-region count, not a claim of exhaustive physical-book coverage',
        'legibility_status':'unlabelled; human-legible metric not evaluated','human_labels':None,
        'scoring_code_sha256':sha(Path(__file__).read_bytes())})
    with (root/'legibility.template.csv').open('w',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=['image_id','mask_id','annotation_title','legible','position_note','reviewer'])
        writer.writeheader()
        for row in annotations:
            if row['not_book']=='False':writer.writerow({'image_id':row['image_name'],'mask_id':row['mask_id'],'annotation_title':row['title']})
    offline_check(root)
    write(root/'progress.json',{'label':LABEL,'status':'prepared; Gemini pilot not run','api_calls_attempted':0,'errors':[],
        'selected_images':len(manifest['images']),'selected_annotated_book_instances':selection['selected_annotated_books']})


def freeze_legibility(root,path):
    if any((root/'predictions').glob('*.json')):raise ValueError('Human legibility must be frozen before any pilot prediction or attempt')
    rows=list(csv.DictReader(path.open(encoding='utf-8-sig')))
    truth=[r for r in read(root/'selected_annotations.json') if r['not_book']=='False']
    expected={(r['image_name'],r['mask_id']) for r in truth};labels={}
    for r in rows:
        key=(r['image_id'],r['mask_id'])
        if key not in expected or key in labels or r['legible'] not in {'yes','no','unknown'} or not r['reviewer'].strip():
            raise ValueError('Complete one unique yes/no/unknown row per annotation with a human reviewer')
        labels[key]=r['legible']
    if set(labels)!=expected:raise ValueError('Incomplete legibility review')
    freeze=read(root/'scoring_freeze.json');freeze['human_labels']=[{'image_id':a,'mask_id':b,'legible':v} for (a,b),v in labels.items()]
    freeze['human_review_sha256']=sha(path.read_bytes());freeze['frozen_at']=now();freeze['legibility_status']='pre-prediction human review'
    write(root/'scoring_freeze.json',freeze)


def check_inputs(root):
    manifest=read(root/'inference_manifest.json')
    from .vision import PROMPT,generation_schema
    if manifest['prompt_sha256']!=sha(PROMPT.encode()) or manifest['generation_schema_sha256']!=sha(json.dumps(generation_schema(),sort_keys=True).encode()):
        raise ValueError('Frame-analysis prompt/schema changed after sample freeze')
    if os.getenv('LIBRARY_VISION_MODEL',manifest['model'])!=manifest['model']:raise ValueError('Configured model differs from frozen model')
    if manifest['selection_sha256']!=sha((root/'selection.json').read_bytes()):raise ValueError('Sample selection changed after freeze')
    if read(root/'scoring_freeze.json')['scoring_code_sha256']!=sha(Path(__file__).read_bytes()):raise ValueError('Scoring code changed after freeze; use a separately declared new evaluation, not a silent rerun')
    if not read(root/'offline_check.json')['passed'] or read(root/'offline_check.json')['scoring_code_sha256']!=sha(Path(__file__).read_bytes()):
        raise ValueError('Run the offline scoring check after any scoring-code change, before pilot')
    for entry in manifest['images']:
        if sha((root/entry['path']).read_bytes())!=entry['sha256']:raise ValueError('Model input hash changed')
    return manifest


async def infer(root,mode):
    manifest=check_inputs(root)
    key=os.getenv('GOOGLE_API_KEY') or os.getenv('GEMINI_API_KEY')
    if not key:
        print('No Gemini credential in this process. No API call made. Run in the credentialed terminal; do not paste a key into chat.')
        return
    entries=manifest['images'][:1] if mode=='pilot' else manifest['images'][1:]
    if mode=='batch':
        pilot=root/'predictions'/(manifest['images'][0]['image_id']+'.json')
        if not pilot.exists() or read(pilot)['status']!='ok':raise ValueError('A successful one-image pilot is required before batch')
    from google import genai
    from google.genai import types
    from .vision import GeminiFrameStage, analyze_with_deadline, analysis_timeout
    client=genai.Client(api_key=key,vertexai=False,http_options=types.HttpOptions(api_version='v1beta',retry_options=types.HttpRetryOptions(attempts=1)))
    os.environ['LIBRARY_VISION_MODEL']=manifest['model']
    try:
        for entry in entries:
            path=root/'predictions'/(entry['image_id']+'.json')
            if path.exists():print(entry['image_id']+': existing attempt retained; no retry');continue
            result={'label':LABEL,'image_id':entry['image_id'],'input_sha256':entry['sha256'],'model':manifest['model'],'started_at':now(),
                'status':'started','mode':mode,'api_calls_attempted':1,'sdk_retries_enabled':False,
                'inference_manifest_sha256':sha((root/'inference_manifest.json').read_bytes()),'scoring_freeze_sha256':sha((root/'scoring_freeze.json').read_bytes()),'telemetry':[]}
            write(path,result)
            def raw(text): (root/'predictions'/(entry['image_id']+'.raw.txt')).write_text(text or '',encoding='utf-8')
            stage=GeminiFrameStage(client,result['telemetry'].append,raw)
            try:
                prediction=await analyze_with_deadline(stage,(root/entry['path']).read_bytes(),analysis_timeout())
                result['prediction']=prediction.model_dump(mode='json');result['status']='ok'
            except Exception as error:
                code=getattr(error,'code',None)
                result['status']='error';result['error']={'type':type(error).__name__,'http_status':code if type(code) is int else None}
            finally:
                result['finished_at']=now();write(path,result)
            print(entry['image_id']+': '+result['status'])
            if mode=='pilot' and result['status']!='ok':print('Pilot failed; batch remains blocked. Raw response, if any, is retained.')
    finally:await client.aio.aclose()


def score(root):
    manifest=check_inputs(root);freeze=read(root/'scoring_freeze.json')
    if sha((root/'selected_annotations.json').read_bytes())!=freeze['annotation_sha256']:raise ValueError('Scoring annotations changed')
    annotations=read(root/'selected_annotations.json');selection=read(root/'selection.json');results=[];calls=0;errors=[]
    for entry in manifest['images']:
        path=root/'predictions'/(entry['image_id']+'.json');attempt=read(path) if path.exists() else None
        if attempt:
            calls+=attempt['api_calls_attempted']
            if attempt['inference_manifest_sha256']!=sha((root/'inference_manifest.json').read_bytes()):raise ValueError('Inference manifest changed after prediction')
            if attempt['scoring_freeze_sha256']!=sha((root/'scoring_freeze.json').read_bytes()):raise ValueError('Legibility/scoring protocol changed after inference')
        if not attempt or attempt['status']!='ok':
            results.append({'image_id':entry['image_id'],'status':attempt['status'] if attempt else 'not_run'})
            if attempt:errors.append({'image_id':entry['image_id'],**attempt.get('error',{'type':'InterruptedAttempt'})})
            continue
        labels=None if freeze['human_labels'] is None else {r['mask_id']:r['legible'] for r in freeze['human_labels'] if r['image_id']==entry['image_id']}
        rows=[r for r in annotations if r['image_name']==entry['image_id']]
        results.append({'image_id':entry['image_id'],'status':'ok',**score_image(rows,attempt['prediction'],labels)})
    completed=[r for r in results if r['status']=='ok'];complete=len(completed)==len(results)
    correct=sum(r['all_annotated_titles']['matched_titles'] for r in completed);den=sum(r['all_annotated_titles']['denominator'] for r in completed)
    report={'label':LABEL,'scored_at':now(),'matched_archive_images':selection['matched_image_count'],'selected_images':len(results),
        'selected_annotation_book_instances':selection['selected_annotated_books'],'completed_images':len(completed),'api_calls_attempted':calls,'errors':errors,
        'all_selected_images_complete':complete,'per_image':results,
        'completed_images_all_annotated_titles':{'matched_titles':correct,'denominator':den,'recall':correct/den if den else None},
        'full_selected_sample_title_recall':correct/den if complete and den else None,
        'completed_images_count_absolute_error_sum':sum(r['absolute_count_error'] for r in completed),
        'completed_images_count_denominator':sum(r['annotated_book_regions'] for r in completed),
        'unevaluated':['physical measurements','room area','full-sweep performance','cross-photo physical-copy reconciliation','spatial instance title accuracy'],
        'legibility_status':freeze['legibility_status'],'catalog_calls':0,'cost':None,
        'limitations':['Fixed small third-party sample; no tuning or assignment accuracy claim.','Annotation count is single-book annotation-region count, not independently verified exhaustive visibility.','Exact title multiset scoring may penalize subtitle/orthographic differences; no fuzzy post-hoc changes.','960-pixel inputs may make originally legible spines unreadable.','MIT repository license retained; images are excluded from submission bundles.']}
    if freeze['human_labels'] is None:report['unevaluated'].append('human-legible title accuracy')
    write(root/'results.json',report)
    lines=['# '+LABEL,'',f"Matched archive images: {selection['matched_image_count']}. Fixed sample: {len(results)} images / {selection['selected_annotated_books']} annotation book instances.",
        f'Completed: {len(completed)}/{len(results)} images. API attempts: {calls}. Errors: {len(errors)}. Catalog calls: 0.',
        '', '| Image | Status | Count predicted / annotated | Absolute error | Exact title matches / all annotated titles |', '| --- | --- | --- | --- | --- |']
    for r in results:
        lines.append(f"| {r['image_id']} | {r['status']} | "+(f"{r['predicted_book_candidates']} / {r['annotated_book_regions']} | {r['absolute_count_error']} | {r['all_annotated_titles']['matched_titles']} / {r['all_annotated_titles']['denominator']} |" if r['status']=='ok' else 'Not evaluated | Not evaluated | Not evaluated |'))
    lines+=['',f'Completed-image title matches: {correct}/{den}. Full selected-sample score: '+(str(report['full_selected_sample_title_recall']) if complete else 'not available until all images succeed.'),
        '', 'Human legibility: '+freeze['legibility_status']+'.','', 'Physical dimensions, room area and full-sweep performance are unevaluated. This is not an assignment pass-bar result.']
    (root/'RESULTS.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(f'{LABEL}: {len(completed)}/{len(results)} images completed; {calls} API attempts; {len(errors)} errors. See RESULTS.md.')


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('command',choices=['prepare','check','freeze-legibility','pilot','batch','score'])
    parser.add_argument('--root',type=Path,default=DEFAULT_ROOT);parser.add_argument('--legibility-csv',type=Path);args=parser.parse_args()
    if args.command=='prepare':prepare(args.root)
    elif args.command=='check':offline_check(args.root);print('One SYNTHETIC offline scoring check passed; API calls: 0.')
    elif args.command=='freeze-legibility':
        if not args.legibility_csv:parser.error('--legibility-csv required')
        freeze_legibility(args.root,args.legibility_csv)
    elif args.command in {'pilot','batch'}:asyncio.run(infer(args.root,args.command))
    else:score(args.root)


if __name__=='__main__':main()
