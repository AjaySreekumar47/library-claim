"""Durable, transactional state shared by live tools, UI edits, and exports."""
from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from contextlib import contextmanager

from PIL import Image, UnidentifiedImageError

from .packet import Amendment, Book, ClaimPacket, Frame, Item, ObservationSource, UnresolvedObservation, Sweep, finalize_packet
from .stages import STAGE_STATUS, provisional_review
from .telemetry import timed_store


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class Conflict(ValueError):
    pass


class Store:
    BOOK_FIELDS = {"title", "author", "edition", "isbn", "shelf", "position", "appraisal_note"}
    ITEM_FIELDS = {"category", "description", "brand_model", "is_print"}

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / "sweeps.sqlite3"
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS sweeps (id TEXT PRIMARY KEY, revision INTEGER NOT NULL, packet TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS frames (sweep_id TEXT, ref TEXT, metadata TEXT, PRIMARY KEY(sweep_id, ref));
                CREATE TABLE IF NOT EXISTS turns (id TEXT PRIMARY KEY, sweep_id TEXT, speaker TEXT, text TEXT, captured_at TEXT);
                CREATE TABLE IF NOT EXISTS operations (sweep_id TEXT, id TEXT, result TEXT, PRIMARY KEY(sweep_id, id));
                CREATE TABLE IF NOT EXISTS telemetry (sweep_id TEXT, event TEXT);
            ''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.db, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, device: str = ""):
        sid = uuid.uuid4().hex
        packet = ClaimPacket(sweep=Sweep(id=sid, captured_at=utc_now(), device=device[:250]))
        with self.connect() as db:
            db.execute("INSERT INTO sweeps VALUES (?, 0, ?)", (sid, packet.model_dump_json()))
        (self.root / sid / "frames").mkdir(parents=True)
        return self.state(sid)

    @staticmethod
    def load(db, sid):
        row = db.execute("SELECT * FROM sweeps WHERE id=?", (sid,)).fetchone()
        if row is None:
            raise KeyError("Sweep not found")
        return row["revision"], ClaimPacket.model_validate_json(row["packet"])

    def state(self, sid):
        with self.connect() as db:
            revision, packet = self.load(db, sid)
            recent = db.execute("SELECT metadata FROM frames WHERE sweep_id=? ORDER BY rowid DESC LIMIT 6", (sid,)).fetchall()
            turns = db.execute("SELECT id,speaker,text,captured_at FROM turns WHERE sweep_id=? ORDER BY rowid DESC LIMIT 80", (sid,)).fetchall()
        packet.review_queue = provisional_review(packet)
        packet = finalize_packet(packet)
        state = {"revision": revision, "packet": packet.model_dump(mode="json"), "recent_frames": [json.loads(row[0]) for row in recent],
                 "transcript": [dict(row) for row in reversed(turns)], "stages": STAGE_STATUS}
        from .inventory import inventory_summary
        state['inventory_summary'] = inventory_summary(state)
        return state

    def append_turn(self, sid, speaker, text):
        if not text.strip():
            return ""
        tid = uuid.uuid4().hex
        with self.connect() as db:
            self.load(db, sid)
            db.execute("INSERT INTO turns VALUES (?, ?, ?, ?, ?)", (tid, sid, speaker, text[:8000], utc_now()))
        return tid

    @timed_store('capture_persistence')
    def save_frame(self, sid, image: bytes, capture_session_id='', capture_elapsed_s=None):
        if not image or len(image) > 1_500_000:
            raise ValueError("Frame must be a JPEG under 1.5 MB")
        try:
            with Image.open(io.BytesIO(image)) as decoded:
                if decoded.format != "JPEG" or decoded.width * decoded.height > 4_000_000:
                    raise ValueError("Frame must be a JPEG under 4 megapixels")
                width, height = decoded.size
                decoded.verify()
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise ValueError("Invalid JPEG frame") from exc
        with self.connect() as db:
            self.load(db, sid)
            if db.execute("SELECT COUNT(*) FROM frames WHERE sweep_id=?", (sid,)).fetchone()[0] >= 1800:
                raise ValueError("Sweep reached its 1800-frame limit; start another sweep")
            ref = uuid.uuid4().hex
            frame = Frame(ref=ref, saved_path=f"frames/{ref}.jpg", captured_at=utc_now(), sha256=hashlib.sha256(image).hexdigest(),
                          width_px=width, height_px=height, capture_session_id=capture_session_id, capture_elapsed_s=capture_elapsed_s)
            directory = self.root / sid / "frames"
            directory.mkdir(parents=True, exist_ok=True)
            (directory / f"{ref}.jpg").write_bytes(image)
            db.execute("INSERT INTO frames VALUES (?, ?, ?)", (sid, ref, frame.model_dump_json()))
        return frame.model_dump(mode="json")

    def frame_path(self, sid, ref):
        with self.connect() as db:
            self.load(db, sid)
            row = db.execute("SELECT metadata FROM frames WHERE sweep_id=? AND ref=?", (sid, ref)).fetchone()
        if row is None:
            raise KeyError("Frame not found")
        return self.root / sid / Frame.model_validate_json(row[0]).saved_path

    @timed_store('inventory_mutation')
    def apply(self, sid, operation_id, expected_revision, action, args, *, actor, source_turn_id=""):
        """Single writer transaction. No delayed full-inventory replacement exists."""
        if not isinstance(operation_id, str) or not operation_id or len(operation_id) > 250:
            raise ValueError("A bounded operation ID is required")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            revision, packet = self.load(db, sid)
            prior = db.execute("SELECT result FROM operations WHERE sweep_id=? AND id=?", (sid, operation_id)).fetchone()
            if prior:
                return json.loads(prior[0])
            if type(expected_revision) is not int or expected_revision != revision:
                raise Conflict("Inventory changed; refresh state and retry the intended edit")
            quote = args.get("quote", "")
            basis = args.get("basis", "user")
            if actor == "voice" and (action in {"correct", "exclude", "set_locale"} or basis == "user"):
                turn = db.execute("SELECT text,captured_at FROM turns WHERE id=? AND sweep_id=? AND speaker='user'", (source_turn_id, sid)).fetchone()
                normalize = lambda value: " ".join(value.casefold().split())
                if not turn or not quote.strip() or normalize(quote) not in normalize(turn[0]):
                    raise ValueError("A matching quote from the current user turn is required")
            fields = args.get("fields", {})
            if action == 'set_locale':
                fields={k:args.get(k,'') for k in ('country','currency')}
            if action == 'resolve_sighting':
                if actor != 'manual':raise ValueError('Sighting confirmation requires explicit user review')
                fields = {'resolution':'user-confirmed'}
            if action == 'exclude':
                fields = {'excluded': True, 'exclusion_reason': quote if actor == 'voice' else args.get('reason','Excluded by user')}
            if not isinstance(fields, dict) or not fields:
                raise ValueError("Supply at least one explicit field")
            if any(isinstance(v, str) and len(v) > 2000 for v in fields.values()):
                raise ValueError("Field text is too long")
            if action == 'set_locale':
                import re
                if not re.fullmatch('[A-Z]{2}',fields['country']) or not re.fullmatch('[A-Z]{3}',fields['currency']):
                    raise ValueError('Use ISO country/currency codes')
                before={k:getattr(packet.sweep,k) for k in fields}
                record_id=packet.sweep.id
                if before==fields:return {'ok':True,'record_id':record_id,'revision':revision}
                if any(b.replacement_cost.amount is not None or b.used_value.amount is not None for b in packet.books) or any(i.replacement_cost.low is not None for i in packet.items):
                    raise ValueError('Existing sourced prices prevent changing locale; start a fresh sweep')
                for k,v in fields.items():setattr(packet.sweep,k,v)
                packet.amendments.append(Amendment(revision=revision+1,record_id=record_id,captured_at=utc_now(),actor=actor,
                    before=before,after=fields,source_turn_id=source_turn_id,quote=quote))
            elif action == "observe":
                kind = args.get("kind")
                if kind not in {"book", "item"} or basis not in {"visual", "user"}:
                    raise ValueError("Observation requires book/item kind and visual/user basis")
                allowed = self.BOOK_FIELDS if kind == "book" else self.ITEM_FIELDS
                if not set(fields) <= allowed:
                    raise ValueError("Only provisional identity/location fields are writable")
                frame_ref = args.get("frame_ref", "")
                if basis == "visual" and not frame_ref:
                    raise ValueError("Visual observations require a saved frame")
                if frame_ref:
                    row = db.execute("SELECT metadata FROM frames WHERE sweep_id=? AND ref=?", (sid, frame_ref)).fetchone()
                    if row is None:
                        raise ValueError("Evidence frame does not exist in this sweep")
                    frame = Frame.model_validate_json(row[0])
                    if not (self.root / sid / frame.saved_path).is_file():
                        raise ValueError("Evidence frame file is missing")
                    if frame.ref not in {f.ref for f in packet.frames}:
                        packet.frames.append(frame)
                record_id = uuid.uuid4().hex
                record = (Book(id=record_id, status="unidentified", frame_ref=frame_ref, **fields) if kind == "book"
                          else Item(id=record_id, frame_ref=frame_ref, **fields))
                (packet.books if kind == "book" else packet.items).append(record)
                packet.observation_sources.append(ObservationSource(record_id=record_id, basis=basis, note=args.get("note", ""), frame_ref=frame_ref, source_turn_id=source_turn_id))
            elif action == 'resolve_sighting':
                sighting=next((s for s in packet.unresolved_observations if s.id==args.get('observation_id') and not s.resolved_record_id),None)
                if sighting is None:raise ValueError('Unresolved sighting not found')
                from .vision import Candidate
                candidate=Candidate.model_validate(sighting.candidate)
                record_id=args.get('record_id')
                distinct=args.get('distinct') is True
                if record_id:
                    target=next((r for r in [*packet.books,*packet.items] if r.id==record_id),None)
                    if target is None or (candidate.kind=='book')!=isinstance(target,Book):raise ValueError('Choose a record of the same kind')
                elif distinct:
                    record_id=uuid.uuid4().hex
                    target=(Book(id=record_id,frame_ref=sighting.frame_ref,status='unidentified',title=candidate.title,author=candidate.author,
                                 edition=candidate.edition,isbn=candidate.isbn) if candidate.kind=='book' else
                            Item(id=record_id,frame_ref=sighting.frame_ref,category=candidate.category,description=candidate.description))
                    (packet.books if candidate.kind=='book' else packet.items).append(target)
                else:raise ValueError('Confirm a distinct physical copy or select its existing record')
                sighting.resolved_record_id=record_id;sighting.reason='Resolved by explicit user review.'
                packet.observation_sources.append(ObservationSource(record_id=record_id,basis='visual',frame_ref=sighting.frame_ref,
                    note='Frame analysis candidate; user-confirmed resolution; quality: usable',bbox=candidate.bbox,
                    observed_text=candidate.title if candidate.kind=='book' else candidate.description,observed_author=candidate.author,
                    appearance=candidate.appearance,shelf_context=candidate.shelf_context,visual_signature=sighting.visual_signature,association='associated'))
                packet.amendments.append(Amendment(revision=revision+1,record_id=record_id,captured_at=utc_now(),actor=actor,
                    before={'unresolved_observation_id':sighting.id},after={'resolved_record_id':record_id,'distinct_copy_confirmed':distinct},quote='User confirmed sighting resolution in the UI.'))
            elif action in {"correct", "exclude"}:
                if action == 'exclude':
                    from .exclusion import resolve_target
                    target = resolve_target(packet,args,turn['captured_at'] if actor == 'voice' else utc_now())
                    record_id = target.id
                else:
                    record_id = args.get("record_id")
                records = [*packet.books, *packet.items]
                target = next((r for r in records if r.id == record_id), None)
                if target is None:
                    raise ValueError("Record not found; ask the user which record they meant")
                allowed = {'excluded','exclusion_reason'} if action == 'exclude' else self.BOOK_FIELDS if isinstance(target, Book) else self.ITEM_FIELDS
                if not set(fields) <= allowed:
                    raise ValueError("Correction cannot write prices, dimensions, confidence, evidence or totals")
                before = {field: getattr(target, field) for field in fields}
                if action == 'exclude' and target.excluded:
                    return {'ok': True, 'record_id': record_id, 'revision': revision, 'already_excluded': True}
                updated = type(target).model_validate({**target.model_dump(), **fields})
                if action == 'correct' and isinstance(updated, Book):
                    updated.spine_height_cm = None
                    updated.spine_thickness_cm = None
                    if packet.measurement_estimate:
                        packet.measurement_estimate.setdefault('invalidated_book_ids', []).append(record_id)
                # A correction invalidates values derived from the previous identity.
                from .packet import ReplacementCost, UsedValue, ItemCost
                if action == 'exclude':
                    pass  # Retain original valuation evidence; totals explicitly filter exclusions.
                elif isinstance(updated, Book):
                    updated.replacement_cost, updated.used_value = ReplacementCost(), UsedValue()
                else:
                    updated.replacement_cost = ItemCost()
                    if updated.status in {'priced', 'range'} or ('is_print' in fields and updated.is_print is True):
                        updated.status = None
                if action == 'correct':
                    packet.pricing_checks = [c for c in packet.pricing_checks if c.record_id != record_id]
                    packet.country_comparisons = [c for c in packet.country_comparisons if c.record_id != record_id]
                collection = packet.books if isinstance(target, Book) else packet.items
                collection[collection.index(target)] = updated
                packet.amendments.append(Amendment(revision=revision + 1, record_id=record_id, captured_at=utc_now(), actor=actor,
                                                   before=before, after={field: getattr(updated, field) for field in fields}, source_turn_id=source_turn_id, quote=quote))
            else:
                raise ValueError("Unknown inventory action")
            from .pricing import appraisal_reason
            for record in [*packet.books, *packet.items]:
                if appraisal_reason(record):
                    record.status = 'needs_appraisal'
            packet.review_queue = provisional_review(packet)
            packet = finalize_packet(packet)
            result = {"ok": True, "record_id": record_id, "revision": revision + 1}
            db.execute("UPDATE sweeps SET revision=?, packet=? WHERE id=?", (revision + 1, packet.model_dump_json(), sid))
            db.execute("INSERT INTO operations VALUES (?, ?, ?)", (sid, operation_id, json.dumps(result)))
        return result

    @timed_store('packet_export')
    def export(self, sid, all_frames=False):
        state = self.state(sid)
        packet = ClaimPacket.model_validate(state["packet"])
        if all_frames:
            with self.connect() as db:
                packet.frames = [Frame.model_validate_json(r[0]) for r in db.execute('SELECT metadata FROM frames WHERE sweep_id=? ORDER BY rowid', (sid,))]
        from .outputs import numeric_json, html_report
        telemetry = self.telemetry_events(sid)
        serialized = numeric_json(finalize_packet(packet))
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('claim_packet.json', serialized)
            archive.writestr('packet.json', serialized)  # Backward-compatible filename; same numeric contract.
            archive.writestr('report.html', html_report(packet, telemetry))
            archive.writestr('telemetry.json', numeric_json(telemetry))
            with self.connect() as db:
                turns = db.execute("SELECT id,speaker,text,captured_at FROM turns WHERE sweep_id=? ORDER BY rowid", (sid,)).fetchall()
                operations = db.execute('SELECT id,result FROM operations WHERE sweep_id=? ORDER BY rowid',(sid,)).fetchall()
            archive.writestr('operations.json',numeric_json([{'operation_id':r[0],'result':json.loads(r[1])} for r in operations]))
            archive.writestr("transcript.json", json.dumps([dict(row) for row in turns], indent=2))
            archive.writestr("README.txt", "Partial library contents packet. Counts and identities are provisional. See pricing_checks and offer provenance for sourced values. See measurement_estimate for conditional planar results and their evidence; unsupported measurements are null. No validated metric accuracy is claimed. Country comparisons are excluded from totals. See review_queue. Frame hashes and capture metadata are in packet.json.\n")
            for frame in packet.frames:
                path = self.frame_path(sid, frame.ref)
                if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != frame.sha256:
                    raise ValueError("Evidence missing or changed; export stopped")
                archive.write(path, frame.saved_path)
        return output.getvalue()

    @timed_store('frame_reconciliation_and_persistence')
    def apply_analysis(self, sid, frame_ref, analysis):
        """Associate supported repeat views or append candidates, never replace edits.

        One result per saved frame is idempotent. Association requires independent
        spatial, context and appearance evidence; title equality is insufficient.
        """
        from .vision import FrameAnalysis
        from .reconcile import association_plan
        analysis = FrameAnalysis.model_validate(analysis)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            revision, packet = self.load(db, sid)
            operation = "frame-analysis:" + frame_ref
            previous = db.execute("SELECT result FROM operations WHERE sweep_id=? AND id=?", (sid, operation)).fetchone()
            if previous:
                return json.loads(previous[0])
            row = db.execute("SELECT metadata FROM frames WHERE sweep_id=? AND ref=?", (sid, frame_ref)).fetchone()
            if row is None:
                raise ValueError("Analysis requires saved evidence")
            frame = Frame.model_validate_json(row[0])
            path = self.root / sid / frame.saved_path
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != frame.sha256:
                raise ValueError("Analysis evidence missing or changed")
            if frame.ref not in {f.ref for f in packet.frames}:
                packet.frames.append(frame)
            prior_sources = [s for s in packet.observation_sources if s.note.startswith('Frame analysis candidate')]
            previous_ref = prior_sources[-1].frame_ref if prior_sources else ''
            previous_frame = next((f for f in packet.frames if f.ref == previous_ref), None)
            if previous_frame:
                gap = (datetime.fromisoformat(frame.captured_at)-datetime.fromisoformat(previous_frame.captured_at)).total_seconds()
                if not 0 <= gap <= 120 or frame.capture_session_id != previous_frame.capture_session_id:
                    previous_ref = ''
            plan = association_plan(packet, analysis.candidates, previous_ref, analysis.quality, frame)
            from .continuity import signatures, continuity_plan, distinct_candidate, similarity, text_agrees
            features = signatures(path,analysis.candidates)
            pixel_plan = continuity_plan(packet,analysis.candidates,frame,features) if analysis.quality == 'usable' else [None]*len(plan)
            plan = [a if a==b or not b else b if not a else None for a,b in zip(plan,pixel_plan)]
            plan = [rid if rid and plan.count(rid)==1 else None for rid in plan]
            existing = {r.id for r in [*packet.books,*packet.items]}
            existing_by_kind = {'book':{r.id for r in packet.books},'item':{r.id for r in packet.items}}
            ids = []
            observation_ids = []
            associated = 0
            for index,(candidate, match) in enumerate(zip(analysis.candidates, plan)):
                same_kind = existing_by_kind[candidate.kind]
                if not match and not distinct_candidate(index,analysis.candidates,plan,same_kind):
                    sighting=UnresolvedObservation(id=uuid.uuid4().hex,frame_ref=frame_ref,
                        candidate=candidate.model_dump(),visual_signature=features[index],possible_record_ids=sorted(same_kind))
                    packet.unresolved_observations.append(sighting);observation_ids.append(sighting.id)
                    continue
                rid = match or uuid.uuid4().hex
                ids.append(rid)
                if match:
                    associated += 1
                    for prior in packet.observation_sources:
                        if prior.record_id == match:
                            prior.association = 'associated'
                    record = next(r for r in [*packet.books,*packet.items] if r.id == match)
                    # Enrich only missing observed text. Never replace a user correction,
                    # known identity, exclusion, or valuation with later model wording.
                    fields = ('title','author') if candidate.kind == 'book' else ('category','description')
                    for field in fields:
                        amended = any(a.record_id == match and field in a.after for a in packet.amendments)
                        current=getattr(record,field);new=getattr(candidate,field)
                        # A longer supported reading may expand a clipped fragment,
                        # but does not overwrite user edits or conflicting identity.
                        expansion=field=='title' and current and new and text_agrees(current,new) and len(new)>len(current)
                        if not amended and (not current or expansion) and new:
                            setattr(record,field,getattr(candidate,field))
                elif candidate.kind == "book":
                    packet.books.append(Book(id=rid, frame_ref=frame_ref, status="unidentified",
                        title=candidate.title, author=candidate.author, edition=candidate.edition, isbn=candidate.isbn))
                else:
                    packet.items.append(Item(id=rid, frame_ref=frame_ref, category=candidate.category, description=candidate.description))
                packet.observation_sources.append(ObservationSource(record_id=rid, basis="visual", frame_ref=frame_ref,
                    note="Frame analysis candidate; location: " + candidate.location_in_frame + "; quality: " + analysis.quality,
                    shelf_context=candidate.shelf_context, appearance=candidate.appearance, bbox=candidate.bbox,
                    observed_text=candidate.title if candidate.kind == 'book' else candidate.description,
                    observed_author=candidate.author if candidate.kind == 'book' else '',
                    visual_signature=features[index],
                    association='associated' if match else 'unresolved'))
                # Resolve older pending sightings only when the now-established record
                # has a unique overlapping pixel/text correspondence. Retain the ledger.
                for sighting in packet.unresolved_observations:
                    old=sighting.candidate
                    from .reconcile import overlap
                    old_frame=next(f for f in packet.frames if f.ref==sighting.frame_ref)
                    age=(datetime.fromisoformat(frame.captured_at)-datetime.fromisoformat(old_frame.captured_at)).total_seconds()
                    if old_frame.capture_session_id!=frame.capture_session_id or not 0<=age<=120:continue
                    if (not sighting.resolved_record_id and old['kind']==candidate.kind
                        and overlap(old.get('bbox',[]),candidate.bbox)>=.7
                        and similarity(sighting.visual_signature,features[index])>=.55
                        and text_agrees(old.get('title') or old.get('description',''),candidate.title or candidate.description)):
                        # Multiple current objects with compatible evidence are ambiguous.
                        alternatives=[j for j,c in enumerate(analysis.candidates) if c.kind==old['kind']
                            and overlap(old.get('bbox',[]),c.bbox)>=.7 and similarity(sighting.visual_signature,features[j])>=.55]
                        if alternatives!=[index]:continue
                        sighting.resolved_record_id=rid
                        sighting.reason='Resolved by later co-visible/associated physical evidence; original sighting retained.'
                        packet.observation_sources.append(ObservationSource(record_id=rid,basis='visual',frame_ref=sighting.frame_ref,
                            note='Frame analysis candidate; resolved pending sighting; quality: usable',bbox=old.get('bbox',[]),
                            observed_text=old.get('title') or old.get('description',''),observed_author=old.get('author',''),
                            appearance=old.get('appearance',''),shelf_context=old.get('shelf_context',''),
                            visual_signature=sighting.visual_signature,association='associated'))
            from .pricing import appraisal_reason
            for record in [*packet.books, *packet.items]:
                if appraisal_reason(record):
                    record.status = 'needs_appraisal'
            packet.review_queue = provisional_review(packet)
            packet = finalize_packet(packet)
            result = {"revision": revision + 1, "record_ids": ids, "frame_ref": frame_ref, "quality": analysis.quality,
                      "associated": associated, "created": len(ids) - associated, "unresolved_observation_ids":observation_ids}
            db.execute("UPDATE sweeps SET revision=?, packet=? WHERE id=?", (revision + 1, packet.model_dump_json(), sid))
            db.execute("INSERT INTO operations VALUES (?, ?, ?)", (sid, operation, json.dumps(result)))
        return result

    @timed_store('catalog_persistence')
    def save_catalog_check(self, sid, check):
        from .packet import CatalogCheck
        check = CatalogCheck.model_validate(check)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            revision, packet = self.load(db, sid)
            book = next((b for b in packet.books if b.id == check.record_id), None)
            if book is None or (book.title, book.author) != (check.observed_title, check.observed_author):
                return False  # User corrected identity during the request.
            packet.catalog_checks = [c for c in packet.catalog_checks if c.record_id != check.record_id] + [check]
            packet.review_queue = provisional_review(packet)
            db.execute('UPDATE sweeps SET revision=?, packet=? WHERE id=?', (revision + 1, finalize_packet(packet).model_dump_json(), sid))
        return True

    @timed_store('pricing_persistence')
    def save_pricing(self, sid, expected_revision, packet):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            revision, current = self.load(db, sid)
            if revision != expected_revision or packet.sweep.id != current.sweep.id:
                raise Conflict('Inventory changed during pricing; results not applied')
            packet.review_queue = provisional_review(packet)
            db.execute('UPDATE sweeps SET revision=?, packet=? WHERE id=?',
                       (revision + 1, finalize_packet(packet).model_dump_json(), sid))

    def save_tester_price(self,sid,expected_revision,check):
        from .packet import TesterPriceCheck
        check=TesterPriceCheck.model_validate(check)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE');revision,packet=self.load(db,sid)
            if revision!=expected_revision:raise Conflict('Inventory changed during tester check')
            if check.record_id not in {b.id for b in packet.books}:raise ValueError('Unknown book')
            packet.tester_price_checks.append(check)
            db.execute('UPDATE sweeps SET revision=?,packet=? WHERE id=?',(revision+1,packet.model_dump_json(),sid))
        return self.state(sid)

    @timed_store('measurement_readiness')
    def assess_measurements(self, sid, request):
        from .measurement import MeasurementRequest, assess_measurement
        request = MeasurementRequest.model_validate(request)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            revision, packet = self.load(db, sid)
            if revision != request.expected_revision:
                raise Conflict('Inventory changed before measurement assessment')
            refs = set(request.wall_frame_refs)
            if request.anchor:
                refs.add(request.anchor.frame_ref)
            for ref in sorted(refs):
                row = db.execute('SELECT metadata FROM frames WHERE sweep_id=? AND ref=?', (sid, ref)).fetchone()
                if row is None:
                    raise ValueError('Measurement frame must belong to this sweep')
                frame = Frame.model_validate_json(row[0])
                path = self.root / sid / frame.saved_path
                if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != frame.sha256:
                    raise ValueError('Measurement evidence missing or changed')
                if ref not in {f.ref for f in packet.frames}:
                    packet.frames.append(frame)
            packet = assess_measurement(packet, request)
            packet.review_queue = provisional_review(packet)
            db.execute('UPDATE sweeps SET revision=?, packet=? WHERE id=?', (revision + 1, packet.model_dump_json(), sid))
        return self.state(sid)

    @timed_store('planar_geometry')
    def estimate_measurements(self, sid, request):
        from .planar import PlanarRequest, estimate
        request = PlanarRequest.model_validate(request)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            revision, packet = self.load(db, sid)
            if revision != request.expected_revision:
                raise Conflict('Inventory changed before measurement')
            sizes={}
            for plane in request.planes:
                ref=plane.anchor.frame_ref
                row=db.execute('SELECT metadata FROM frames WHERE sweep_id=? AND ref=?',(sid,ref)).fetchone()
                if row is None:raise ValueError('Measurement frame does not belong to sweep')
                frame=Frame.model_validate_json(row[0]);path=self.root/sid/frame.saved_path
                if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=frame.sha256:
                    raise ValueError('Measurement evidence missing or changed')
                with Image.open(path) as image:sizes[ref]=image.size
                for target in plane.targets:
                    if target.kind=='book':
                        book=next((b for b in packet.books if b.id==target.ref_id),None)
                        if book is None:raise ValueError('Unknown book record')
                        if not (book.frame_ref==ref or any(s.record_id==book.id and s.frame_ref==ref for s in packet.observation_sources)):
                            if not request.confirm_book_frame_links:raise ValueError('Confirm the marked spine belongs to the selected book record')
                            packet.observation_sources.append(ObservationSource(record_id=book.id,basis='visual',frame_ref=ref,
                                observed_text=book.title,note='User-confirmed physical record link for manually marked planar spine boundary.',association='associated'))
                if ref not in {f.ref for f in packet.frames}:packet.frames.append(frame)
            packet=estimate(packet,request,sizes)
            packet.measurement_estimate['created_at']=utc_now()
            packet.measurement_estimate['source_hashes']={f.ref:f.sha256 for f in packet.frames if f.ref in sizes}
            packet.review_queue=provisional_review(packet)
            db.execute('UPDATE sweeps SET revision=?,packet=? WHERE id=?',(revision+1,packet.model_dump_json(),sid))
        return self.state(sid)

    def record_telemetry(self, sid, event):
        # Independent of inventory revisions; usage cannot invalidate an in-flight edit.
        with self.connect() as db:
            db.execute('INSERT INTO telemetry VALUES (?, ?)', (sid, json.dumps(event, allow_nan=False)))

    def telemetry_events(self, sid):
        with self.connect() as db:
            return [json.loads(r[0]) for r in db.execute('SELECT event FROM telemetry WHERE sweep_id=? ORDER BY rowid', (sid,))]
