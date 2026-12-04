"""Exact numeric JSON and a self-contained, escaped packet report."""
import json
import math
import re
from decimal import Decimal
from html import escape
from urllib.parse import urlparse
from .packet import ClaimPacket, finalize_packet


def numeric_json(value):
    """Emit Decimal as a JSON number without a binary-float round trip."""
    if hasattr(value, 'model_dump'): value = value.model_dump(mode='python')
    if isinstance(value, Decimal):
        if not value.is_finite(): raise ValueError('Nonfinite JSON number')
        return format(value, 'f')
    if isinstance(value, dict):
        return '{' + ','.join(json.dumps(str(k)) + ':' + numeric_json(v) for k,v in value.items()) + '}'
    if isinstance(value, (list, tuple)):
        return '[' + ','.join(numeric_json(v) for v in value) + ']'
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def export_schema():
    schema = ClaimPacket.model_json_schema()
    def visit(node):
        if isinstance(node, dict):
            if 'anyOf' in node and any(x.get('type') == 'number' for x in node['anyOf']):
                node['anyOf'] = [x for x in node['anyOf'] if x.get('type') != 'string']
            for value in node.values(): visit(value)
        elif isinstance(node, list):
            for value in node: visit(value)
    visit(schema)
    return schema


def text(value):
    return escape('Unknown' if value is None or value == '' else str(value))


def link(url, label):
    if urlparse(url).scheme not in {'https', 'http'}:
        return text(label) + ' (link unavailable)'
    return f'<a href="{escape(url, quote=True)}" rel="noreferrer noopener">{text(label)}</a>'


def table(headers, rows):
    return '<table><thead><tr>' + ''.join('<th>'+text(h)+'</th>' for h in headers) + '</tr></thead><tbody>' + ''.join('<tr>'+''.join('<td>'+cell+'</td>' for cell in row)+'</tr>' for row in rows) + '</tbody></table>'


def html_report(packet, telemetry=()):
    packet = finalize_packet(packet)
    frames = {f.ref:f for f in packet.frames}
    def evidence(record):
        refs = {record.frame_ref} | {s.frame_ref for s in packet.observation_sources if s.record_id == record.id}
        return '<br>'.join(f'<a href="{escape(frames[r].saved_path, quote=True)}">{text(r)}</a>' for r in sorted(refs)
                          if r in frames and re.fullmatch(r'frames/[A-Za-z0-9_-]+\.jpg', frames[r].saved_path)) or 'No saved frame'
    def sources(cost):
        return '<br>'.join(link(p.url, p.source_type) + ': ' + text(p.amount) + ' ' + text(p.currency) + ', ' + text(p.country)
            + ', condition ' + text(p.condition) + ', retrieved ' + text(p.retrieved_at) + '<br>Match: ' + text(p.match_basis)
            + ('<br>Conversion: ' + text(numeric_json(p.conversion)) if p.conversion else '') for p in cost.provenance) or 'No supported offer'
    parts = ['<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Library claim report</title>',
        '<style>body{font:16px system-ui;margin:2rem;line-height:1.5;color:#16232d}table{border-collapse:collapse;width:100%;margin:1rem 0}td,th{border:1px solid #ccd;padding:.5rem;text-align:left;vertical-align:top;overflow-wrap:anywhere}th{background:#eef}section{overflow:auto}h1,h2{color:#16394b}@media print{body{margin:.5cm}table{font-size:10px}}</style>',
        '<body><h1>Library contents — partial claim packet</h1><p>Counts and identities remain provisional. Unknowns are not zero. Human review is required. Asking prices are not appraisals; measurement estimates are conditional, not validated accuracy results.</p>',
        '<h2>Sweep</h2>', table(['Field','Value'], [[text(k),text(v)] for k,v in packet.sweep.model_dump().items()]),
        '<h2>Books</h2><section>', table(['ID / status','Identity','Spine cm (height / thickness)','Replacement','Used','Evidence','Sources'], [
            [text(b.id)+'<br>'+text(b.status)+('<br>EXCLUDED: '+text(b.exclusion_reason) if b.excluded else ''), '<br>'.join(text(v) for v in [b.title,b.author,b.edition,b.isbn]),
             text(b.spine_height_cm)+' / '+text(b.spine_thickness_cm), text(b.replacement_cost.amount)+' '+text(b.replacement_cost.currency),
             text(b.used_value.amount)+' '+text(b.used_value.currency), evidence(b), sources(b.replacement_cost)+'<hr>'+sources(b.used_value)] for b in packet.books]), '</section>',
        '<h2>Non-book items</h2><section>', table(['ID / status','Category / description / model','Dimensions cm','Replacement range','Evidence','Sources'], [
            [text(i.id)+'<br>'+text(i.status)+('<br>EXCLUDED: '+text(i.exclusion_reason) if i.excluded else ''), '<br>'.join(text(v) for v in [i.category,i.description,i.brand_model]), text(numeric_json(i.dimensions_cm)),
             text(i.replacement_cost.low)+' – '+text(i.replacement_cost.high)+' '+text(i.replacement_cost.currency),evidence(i),sources(i.replacement_cost)] for i in packet.items]), '</section>',
        '<h2>Room measurements</h2>',table(['Field','Value'], [[text(k),text(v)] for k,v in packet.room.model_dump().items()]),
        '<p>Gross wall envelope includes openings; shelving coverage means unioned supported wall projections. Non-rectangular spans may be unknown even where polygon area is known. See packet measurement provenance.</p>',
        '<h2>Deterministic totals</h2>',table(['Field','Value'],[[text(k),text(v)] for k,v in packet.totals.model_dump().items()]),
        '<p>Totals use primary-sweep values only. Missing values and appraisal exclusions are explicit. Unresolved duplicate candidates can overcount.</p>',
        '<h2>Second-country comparisons (excluded from totals)</h2>',table(['Book','Country / currency','Replacement','Used','Sources / reason'],[
            [text(c.record_id),text(c.country)+' / '+text(c.currency),text(c.replacement_cost.amount),text(c.used_value.amount),sources(c.replacement_cost)+'<hr>'+sources(c.used_value)+'<br>'+text(c.reason)] for c in packet.country_comparisons]),
        '<h2>Tester ISBN pricing (separate experiment; excluded from claim totals)</h2>',table(['Book / manually verified ISBN','Locale / verified time','Replacement','Used','Sources / blocker'],[
            [text(c.record_id)+'<br>'+text(c.isbn),text(c.country)+' / '+text(c.currency)+'<br>'+text(c.verified_at),text(c.replacement_cost.amount),text(c.used_value.amount),sources(c.replacement_cost)+'<hr>'+sources(c.used_value)+'<br>'+text(c.reason)] for c in packet.tester_price_checks]),
        '<h2>Manually marked planar estimates</h2><p>Conditional estimates from manually marked boundaries; confidence is unknown. See calibration and saved-frame evidence in the packet.</p>',
        '<pre>'+text(numeric_json(packet.measurement_estimate))+'</pre>',
        '<h2>Saved evidence</h2>',table(['Frame','Receipt UTC','Capture session / elapsed seconds','SHA-256'],[
            [(f'<a href="{escape(f.saved_path,quote=True)}">{text(f.ref)}</a>' if re.fullmatch(r'frames/[A-Za-z0-9_-]+\.jpg',f.saved_path) else text(f.ref)),text(f.captured_at),text(f.capture_session_id)+' / '+text(f.capture_elapsed_s),text(f.sha256)] for f in packet.frames]),
        '<h2>Review queue</h2>',table(['Record','Reason'],[[text(r.ref_id),text(r.reason)] for r in packet.review_queue]),
        '<h2>Unresolved sightings (not active inventory)</h2>',table(['Sighting','Reading','Evidence','Resolution / reason'],[
            [text(s.id),text(s.candidate.get('title') or s.candidate.get('description')),
             evidence(s),text(s.resolved_record_id or s.reason)] for s in packet.unresolved_observations]),
        '<h2>Amendments</h2>',table(['Record','Actor','Quote','Before','After'],[[text(a.record_id),text(a.actor),text(a.quote),text(numeric_json(a.before)),text(numeric_json(a.after))] for a in packet.amendments]),
        '<h2>Stage telemetry</h2><p>Latency is observed elapsed time. SDK usage snapshots are not blindly summed; live snapshots may overlap. Monetary cost is unavailable unless supplied by a billing source; no token-price estimate is fabricated.</p>',
        table(['Stage','Status','Elapsed ms','Model','Usage','Cost'],[[text(e.get('stage')),text(e.get('status')),text(e.get('latency_ms')),text(e.get('model')),text(numeric_json(e.get('usage'))),text(e.get('cost'))] for e in telemetry]),
        '<p><a href="claim_packet.json">Machine-readable claim packet</a> · <a href="telemetry.json">Telemetry</a> · <a href="transcript.json">Transcript</a></p></body></html>']
    return ''.join(parts)
