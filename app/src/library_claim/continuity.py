"""Pixel-backed continuity and admission gates; no OCR guesses or title-only merges."""
import re
from datetime import datetime
from PIL import Image
from .reconcile import normalized, overlap


def signatures(path, candidates):
    result=[]
    with Image.open(path) as image:
        for candidate in candidates:
            if len(candidate.bbox)!=4:result.append([]);continue
            l,t,r,b=candidate.bbox
            crop=image.crop((int(l*image.width),int(t*image.height),max(int(r*image.width),int(l*image.width)+1),max(int(b*image.height),int(t*image.height)+1)))
            values=[0]*15
            for h,s,v in crop.resize((24,48)).convert('HSV').getdata():
                index=12 if v<65 else 13 if s<45 and v<190 else 14 if s<45 else min(11,h*12//256)
                values[index]+=1
            result.append([v/1152 for v in values])
    return result


def similarity(a,b):
    return sum(min(x,y) for x,y in zip(a,b)) if len(a)==len(b)==15 else 0


def text_agrees(a,b):
    # OCR fragments/subtitles are compatible only alongside physical evidence.
    a,b=[re.findall(r'\w+',normalized(t)) for t in (a,b)]
    if not a or not b:return True
    short,long=sorted([a,b],key=len)
    return any(long[i:i+len(short)]==short for i in range(len(long)-len(short)+1))


def compatible(source,candidate,record):
    text=candidate.title if candidate.kind=='book' else candidate.description
    old=source.observed_text or (record.title if candidate.kind=='book' else record.description)
    author=lambda s:normalized(re.split(r'\btranslated\s+by\b',s,flags=re.I)[0])
    a,b=author(source.observed_author or getattr(record,'author','')),author(candidate.author)
    def colors(value):
        words=set(re.findall(r'\w+',normalized(value)))
        if 'dark' in words:words.add('black')
        if 'magenta' in words:words.add('pink')
        return words & {'black','white','green','blue','red','pink','purple','yellow','brown','grey','gray','orange'}
    ca,cb=colors(source.appearance),colors(candidate.appearance)
    identity_agrees = (text_agrees(old,text) if candidate.kind=='book' else
                       bool(record.category.strip()) and normalized(record.category)==normalized(candidate.category))
    return identity_agrees and (not a or not b or a==b) and (not ca or not cb or bool(ca & cb)) and not (
        source.shelf_context and candidate.shelf_context and normalized(source.shelf_context)!=normalized(candidate.shelf_context))


def relative_centers(boxes):
    left=min(b[0] for b in boxes);right=max(b[2] for b in boxes)
    top=min(b[1] for b in boxes);bottom=max(b[3] for b in boxes)
    return [((b[0]+b[2]-2*left)/(2*(right-left)),(b[1]+b[3]-2*top)/(2*(bottom-top))) for b in boxes]


def continuity_plan(packet,candidates,frame,features):
    plan=[None]*len(candidates)
    for kind in ('book','item'):
        indices=[i for i,c in enumerate(candidates) if c.kind==kind]
        if not indices:continue
        partial=kind_continuity_plan(packet,[candidates[i] for i in indices],frame,[features[i] for i in indices],kind)
        for i,rid in zip(indices,partial):plan[i]=rid
    return plan


def kind_continuity_plan(packet,candidates,frame,features,kind):
    records={r.id:r for r in [*packet.books,*packet.items]}
    proposals=[set() for _ in candidates]
    for old_frame in packet.frames:
        if old_frame.ref==frame.ref or old_frame.capture_session_id!=frame.capture_session_id:continue
        gap=(datetime.fromisoformat(frame.captured_at)-datetime.fromisoformat(old_frame.captured_at)).total_seconds()
        if not 0<=gap<=120:continue
        sources=[s for s in packet.observation_sources if s.frame_ref==old_frame.ref and s.note.endswith('quality: usable')
                 and (kind=='book')==hasattr(records[s.record_id],'title')]
        # A complete distinctive group supplies context even with unreadable titles.
        ordered=sorted(enumerate(candidates),key=lambda p:sum(p[1].bbox[::2]) if p[1].bbox else -1)
        prior=sorted(sources,key=lambda s:sum(s.bbox[::2]) if s.bbox else -1)
        if len(prior)==len(ordered)>=3 and all(len(s.bbox)==4 for s in prior) and all(len(c.bbox)==4 for _,c in ordered):
            old_centers=relative_centers([s.bbox for s in prior]);new_centers=relative_centers([c.bbox for _,c in ordered])
            distinctive=any(similarity(a.visual_signature,b.visual_signature)<.65 for a in prior for b in prior)
            consistent=distinctive and all(
                (c.kind=='book')==hasattr(records[s.record_id],'title') and compatible(s,c,records[s.record_id])
                and similarity(s.visual_signature,features[index])>=.45
                and max(abs(x-y) for x,y in zip(old_centers[n],new_centers[n]))<=.15
                for n,(s,(index,c)) in enumerate(zip(prior,ordered)))
            if consistent and all(b[0]-a[0]>.05 for a,b in zip(new_centers,new_centers[1:])):
                for s,(index,c) in zip(prior,ordered):proposals[index].add(s.record_id)
                continue
        # Close, steady overlap supports individual tracks when group size changes.
        for index,c in enumerate(candidates):
            for s in sources:
                if ((c.kind=='book')==hasattr(records[s.record_id],'title') and overlap(s.bbox,c.bbox)>=.7
                    and similarity(s.visual_signature,features[index])>=.55 and compatible(s,c,records[s.record_id])):
                    proposals[index].add(s.record_id)
    plan=[next(iter(ids)) if len(ids)==1 else None for ids in proposals]
    return [rid if rid and plan.count(rid)==1 else None for rid in plan]


def distinct_candidate(index,candidates,plan,existing):
    kind=candidates[index].kind
    if not existing:
        box=candidates[index].bbox
        return len(box)==4 and all(j==index or c.kind!=kind or (len(c.bbox)==4 and overlap(box,c.bbox)<.7
            and abs(sum(box[::2])-sum(c.bbox[::2]))>.04) for j,c in enumerate(candidates))
    matched=[candidates[i] for i,rid in enumerate(plan) if rid and candidates[i].kind==kind]
    candidate=candidates[index]
    # A new co-visible object outside established boxes is positive distinct-copy evidence.
    return bool(matched and set(existing)<=set(plan) and len(candidate.bbox)==4 and all(len(c.bbox)==4 and overlap(c.bbox,candidate.bbox)<.05
        and abs(sum(c.bbox[::2])-sum(candidate.bbox[::2]))>.08 for c in matched))
