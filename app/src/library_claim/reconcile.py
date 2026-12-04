"""Conservative association for stable, overlapping views; no title-only merges."""
import unicodedata
import re
from datetime import datetime


def normalized(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def overlap(a, b):
    if len(a) != 4 or len(b) != 4:
        return 0
    area = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    union = (a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - area
    return area / union if union else 0


def association_plan(packet, candidates, previous_ref, quality, current_frame=None):
    """Resolve against recent evidence for existing IDs, including excluded IDs.

    Conflicting historical proposals never silently choose one physical copy.
    """
    if current_frame is None:
        return view_plan(packet,candidates,previous_ref,quality)
    refs={s.frame_ref for s in packet.observation_sources if s.note.startswith('Frame analysis candidate')}
    plans=[]
    for frame in packet.frames:
        if frame.ref not in refs or frame.ref == current_frame.ref:continue
        gap=(datetime.fromisoformat(current_frame.captured_at)-datetime.fromisoformat(frame.captured_at)).total_seconds()
        if not 0 <= gap <= 120 or frame.capture_session_id != current_frame.capture_session_id:continue
        plans.append(view_plan(packet,candidates,frame.ref,quality))
    proposed=[]
    for index in range(len(candidates)):
        ids={plan[index] for plan in plans if plan[index] is not None}
        proposed.append(next(iter(ids)) if len(ids)==1 else None)
    return [rid if rid and proposed.count(rid)==1 else None for rid in proposed]


def view_plan(packet, candidates, previous_ref, quality):
    """Only uniquely supported one-to-one links to the immediately prior view.

    0.85 IoU is a conservative engineering gate, not a measured accuracy threshold.
    Motion/ambiguous copies fall back to separate records for review.
    """
    kinds={c.kind for c in candidates}
    if len(kinds)>1:
        plan=[None]*len(candidates)
        for kind in kinds:
            indices=[i for i,c in enumerate(candidates) if c.kind==kind]
            for i,rid in zip(indices,view_plan(packet,[candidates[j] for j in indices],previous_ref,quality)):plan[i]=rid
        return plan
    group = group_plan(packet, candidates, previous_ref, quality)
    if group is not None:
        return group
    records = {r.id: r for r in [*packet.books, *packet.items]}
    proposals = []
    for candidate in candidates:
        matches = set()
        if quality == 'usable' and candidate.shelf_context.strip() and candidate.appearance.strip() and candidate.bbox:
            for source in packet.observation_sources:
                if source.frame_ref != previous_ref:
                    continue
                if not source.note.endswith('quality: usable'):
                    continue
                record = records[source.record_id]
                if (candidate.kind == 'book') != hasattr(record, 'title'):
                    continue
                text = candidate.title if candidate.kind == 'book' else candidate.description
                if (normalized(source.shelf_context) == normalized(candidate.shelf_context)
                    and normalized(source.appearance) == normalized(candidate.appearance)
                    and normalized(source.observed_text) == normalized(text)
                    and overlap(source.bbox, candidate.bbox) >= .85):
                    matches.add(source.record_id)
        proposals.append(next(iter(matches)) if len(matches) == 1 else None)
    # Two current objects cannot both be the same prior physical object.
    return [rid if rid and proposals.count(rid) == 1 else None for rid in proposals]


def group_plan(packet, candidates, previous_ref, quality):
    """An ordered distinctive group can supply context when no shelf label exists.

    Require >=3 objects, >=2 distinct readable anchors, corroborating appearance,
    same ordering and group-relative geometry. Never infer identity from a title alone.
    Thresholds are conservative engineering gates, not accuracy claims.
    """
    prior = [s for s in packet.observation_sources if s.frame_ref == previous_ref
             and s.note.startswith('Frame analysis candidate')
             and any(c.kind=='book' for c in candidates)==any(b.id==s.record_id for b in packet.books)]
    if quality != 'usable' or len(prior) != len(candidates) or len(prior)<3:
        return None
    if any(len(s.bbox)!=4 or not s.note.endswith('quality: usable') for s in prior) or any(len(c.bbox)!=4 for c in candidates):
        return None
    records = {r.id:r for r in [*packet.books,*packet.items]}
    ordered = sorted(enumerate(candidates),key=lambda pair:pair[1].bbox[0]+pair[1].bbox[2])
    prior.sort(key=lambda s:s.bbox[0]+s.bbox[2])
    def words(text): return re.findall(r'\w+',normalized(text))
    def compatible(a,b):
        a,b=words(a),words(b)
        if not a or not b: return False
        if a==b:return True
        short,long=sorted([a,b],key=len)
        return len(short)>=3 and long[:len(short)]==short and all(t.isdigit() for t in long[len(short):])
    palette={'black','white','pink','green','blue','red','yellow','orange','purple','brown','grey','gray'}
    def colors(text):
        tokens=set(words(text))
        if 'dark' in tokens:tokens.add('black')
        if 'magenta' in tokens:tokens.add('pink')
        if 'gray' in tokens:tokens.add('grey')
        return tokens & palette
    def appearance_agrees(a,b):
        a,b=colors(a),colors(b)
        chromatic=palette-{'black','white','grey','gray'}
        # Missing color details are unknown; conflicting positive color evidence is not.
        return bool(a & b) and not (a & chromatic and b & chromatic and not (a & b & chromatic))
    def author(text):return normalized(re.split(r'\btranslated\s+by\b',text,flags=re.I)[0])
    def relative(box,group):
        left=min(b[0] for b in group);top=min(b[1] for b in group)
        width=max(b[2] for b in group)-left;height=max(b[3] for b in group)-top
        return [(box[0]-left)/width,(box[1]-top)/height,(box[2]-left)/width,(box[3]-top)/height]
    for sources in [prior,[c for _,c in ordered]]:
        centers=[(s.bbox[0]+s.bbox[2])/2 for s in sources]
        if any(b-a<.02 for a,b in zip(centers,centers[1:])):return None
    plan=[None]*len(candidates)
    anchors=set()
    unreadable=0
    for source,(index,candidate) in zip(prior,ordered):
        if (candidate.kind=='book') != hasattr(records[source.record_id],'title'):return None
        text=candidate.title if candidate.kind=='book' else candidate.description
        record=records[source.record_id]
        known_text=record.title if candidate.kind=='book' else record.description
        # An older unreadable observation cannot bypass identity learned later.
        reference_text=source.observed_text or known_text
        if reference_text.strip() and text.strip():
            if not compatible(reference_text,text):return None
            if source.observed_text.strip():anchors.add(tuple(words(source.observed_text)))
        else:
            unreadable+=1
        old_author=author(source.observed_author or (record.author if candidate.kind=='book' else ''))
        new_author=author(candidate.author)
        if old_author and new_author and old_author!=new_author:return None
        if not appearance_agrees(source.appearance,candidate.appearance):return None
        if source.shelf_context and candidate.shelf_context and normalized(source.shelf_context)!=normalized(candidate.shelf_context):return None
        old_box=relative(source.bbox,[s.bbox for s in prior])
        new_box=relative(candidate.bbox,[c.bbox for c in candidates])
        # Shared order and relative centers survive box-width/occlusion changes.
        # Never use this gate without the independent text/appearance anchors.
        if abs((old_box[0]+old_box[2]-new_box[0]-new_box[2])/2)>.15:return None
        if abs((old_box[1]+old_box[3]-new_box[1]-new_box[3])/2)>.15:return None
        plan[index]=source.record_id
    return plan if len(set(plan))==len(plan) and len(anchors)>=2 and unreadable<=1 else None
