"""Explicit user exclusions; positional resolution never uses title-only identity."""
import re
from datetime import datetime


class AmbiguousTarget(ValueError):
    question = 'Which book do you mean? Select its inventory row or say its record ID.'


def spoken_exclusion(text):
    # Deliberately narrow fallback for direct commands, not quoted/hypothetical speech.
    match = re.fullmatch(r"(?:okay[, ]+)?(?:please\s+)?(?:you can\s+)?(?:skip|exclude)\s+(?:the\s+)?book\s+(?:on\s+the\s+)?(right|left|rightmost|leftmost)[.!]?(?:\s+it['’]s borrowed[.!]?)?", text.strip(), re.I)
    return match.group(1).lower() if match else None


def resolve_target(packet, args, turn_time):
    records = [*packet.books, *packet.items]
    if args.get('record_id'):
        target = next((r for r in records if r.id == args['record_id']), None)
        if target is None: raise AmbiguousTarget()
        return target
    position = args.get('position')
    if position not in {'left', 'right', 'leftmost', 'rightmost'}: raise AmbiguousTarget()
    frames = {f.ref:f for f in packet.frames}
    sources = [s for s in packet.observation_sources if s.note.startswith('Frame analysis candidate')
               and s.frame_ref in frames and frames[s.frame_ref].captured_at <= turn_time]
    if not sources: raise AmbiguousTarget()
    latest = max(sources, key=lambda s:frames[s.frame_ref].captured_at).frame_ref
    if any(not s.resolved_record_id and s.candidate.get('kind')=='book' and s.frame_ref in frames
           and frames[latest].captured_at <= frames[s.frame_ref].captured_at <= turn_time
           for s in packet.unresolved_observations):
        raise AmbiguousTarget()
    # Stale scenes and incomplete positions cannot establish a deictic target.
    if (datetime.fromisoformat(turn_time)-datetime.fromisoformat(frames[latest].captured_at)).total_seconds() > 90:
        raise AmbiguousTarget()
    book_ids = {b.id for b in packet.books}
    visible = [s for s in sources if s.frame_ref == latest and s.record_id in book_ids]
    if not visible or any(len(s.bbox)!=4 or not s.note.endswith('quality: usable') for s in visible):
        raise AmbiguousTarget()
    visible.sort(key=lambda s:(s.bbox[0]+s.bbox[2])/2)
    ordered = visible if position.startswith('left') else list(reversed(visible))
    target = ordered[0]
    if len(ordered)>1:
        other = ordered[1]
        separation = abs(sum(target.bbox[::2])-sum(other.bbox[::2]))/2
        vertical = min(target.bbox[3],other.bbox[3])-max(target.bbox[1],other.bbox[1])
        if separation < .02 or vertical <= 0: raise AmbiguousTarget()
    return next(r for r in records if r.id == target.record_id)
