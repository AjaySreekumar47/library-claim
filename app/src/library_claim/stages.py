"""Explicit boundaries for methods that require evidence and later evaluation."""
from typing import Protocol

from .packet import Book, ClaimPacket, Item, Room, ReviewEntry


class IdentificationStage(Protocol):
    def identify(self, book: Book) -> Book: ...


class FrameObservationStage(Protocol):
    async def analyze(self, image: bytes): ...


class PricingStage(Protocol):
    async def search_book(self, book: Book, country: str): ...
    async def offer(self, item_id: str, country: str): ...
    async def convert(self, amount, source: str, target: str): ...


class RoomMeasurementStage(Protocol):
    def assess(self, packet: ClaimPacket, request) -> ClaimPacket: ...


class ReviewStage(Protocol):
    def inspect(self, packet: ClaimPacket) -> list[ReviewEntry]: ...


def provisional_review(packet: ClaimPacket) -> list[ReviewEntry]:
    """Report missing methods; never generate estimates or confidence scores."""
    entries = [ReviewEntry(ref_id=packet.sweep.id, reason="Metric results, if present, are conditional planar estimates; general 3-D reconstruction is not implemented. Packet is partial.")]
    for sighting in packet.unresolved_observations:
        if not sighting.resolved_record_id:
            entries.append(ReviewEntry(ref_id=sighting.id,reason=sighting.reason+' Frame: '+sighting.frame_ref))
    if packet.measurement_estimate:
        entries.extend(ReviewEntry.model_validate(i) for i in packet.measurement_estimate.get('issues',[]))
        for rid in packet.measurement_estimate.get('invalidated_book_ids',[]):
            entries.append(ReviewEntry(ref_id=rid,reason='Spine estimates invalidated by correction; re-annotate the physical record.'))
    elif packet.measurement_assessment:
        entries.extend(packet.measurement_assessment.issues)
    else:
        entries.append(ReviewEntry(ref_id=packet.sweep.id, reason='Measurement assessment pending: no verified metric anchor/calibration or reconstructed walls. Room dimensions, areas and confidence remain null.'))
    for book in packet.books:
        entries.append(ReviewEntry(ref_id=book.id, reason="Provisional observation: verify title/edition, physical-copy count, dimensions and sourced values."))
        if (book.spine_height_cm is None or book.spine_thickness_cm is None) and (not packet.measurement_assessment or not any(e.ref_id == book.id for e in packet.measurement_assessment.issues)):
            entries.append(ReviewEntry(ref_id=book.id, reason='Spine height/thickness unknown: no calibrated spine-plane boundary evidence.'))
    for item in packet.items:
        entries.append(ReviewEntry(ref_id=item.id, reason="Verify category/identity and comparable-offer suitability; dimensions remain unknown."))
    from .pricing import appraisal_reason
    for record in [*packet.books, *packet.items]:
        if record.excluded:
            entries.append(ReviewEntry(ref_id=record.id,reason='Excluded from active claim counts and valuation totals: '+record.exclusion_reason))
            continue
        check = next((c for c in packet.pricing_checks if c.record_id == record.id), None)
        reason = check.reason if check else appraisal_reason(record) or 'Sourced pricing pending; values unknown.'
        entries.append(ReviewEntry(ref_id=record.id, reason=reason))
    if len(packet.country_comparisons) != 10:
        entries.append(ReviewEntry(ref_id=packet.sweep.id, reason='Second-country comparison requires the same 10 selected books; not yet completed.'))
    for comparison in packet.country_comparisons:
        entries.append(ReviewEntry(ref_id=comparison.record_id, reason='Comparison ' + comparison.country + ': ' + comparison.reason))
    for source in packet.observation_sources:
        if source.note.startswith("Frame analysis candidate") and source.association != 'associated':
            entries.append(ReviewEntry(ref_id=source.record_id, reason="Unresolved possible overlapping-frame duplicate. Kept as a separate candidate; verify physical copies before using counts. " + source.note))
    for book in packet.books:
        check = next((c for c in packet.catalog_checks if c.record_id == book.id), None)
        if check is None:
            reason = 'Catalog verification pending or spine title unreadable.'
        elif (book.title, book.author) != (check.observed_title, check.observed_author):
            reason = 'Catalog result is stale after identity correction; re-verification required.'
        else:
            reason = 'Catalog: ' + check.status + '. ' + check.reason
        entries.append(ReviewEntry(ref_id=book.id, reason=reason))
    return entries


STAGE_STATUS = {
    "capture": "Live media and saved frames",
    "identification": "Conservative repeat-view association; Open Library work corroboration",
    "pricing": "Retrieved eBay offers; exact ISBNs and human-approved item comparables; appraisal gates",
    "room_measurement": "Conditional annotated planar estimates; general 3-D reconstruction unavailable",
    "review": "Missing-information checks; human review required",
}
