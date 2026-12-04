"""Assignment packet contracts and deterministic totals, without model calls."""

from decimal import Decimal, localcontext
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Number = Annotated[Decimal, Field(ge=0, max_digits=24, decimal_places=8)]
TotalNumber = Annotated[Decimal, Field(ge=0)]
Confidence = Annotated[Decimal, Field(ge=0, le=1)]
Index = Annotated[int, Field(strict=True, ge=0)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class Sweep(Record):
    id: str = ""
    captured_at: str = ""
    device: str = ""
    duration_s: Number | None = None
    country: str = ""
    currency: str = ""


class Room(Record):
    length_m: Number | None = None
    width_m: Number | None = None
    height_m: Number | None = None
    floor_area_m2: Number | None = None
    wall_area_m2: Number | None = None
    shelved_wall_area_m2: Number | None = None
    scale_method: str = ""
    confidence: Confidence | None = None


class OfferEvidence(Record):
    url: str
    api_url: str
    retrieved_at: str
    country: str
    currency: str
    amount: Number
    condition: str
    source_type: str = "marketplace_asking_price"
    match_basis: str
    source_document: dict
    source_sha256: str
    conversion: dict = Field(default_factory=dict)
    excludes: str = "Shipping and additional checkout taxes/fees; not a completed-sale valuation."


class ReplacementCost(Record):
    amount: Number | None = None
    source: str = ""
    url: str = ""
    retrieved_at: str = ""
    converted: bool = False
    currency: str = ""
    provenance: list[OfferEvidence] = Field(default_factory=list)


class UsedValue(Record):
    amount: Number | None = None
    source: str = ""
    url: str = ""
    retrieved_at: str = ""
    condition_assumed: str = ""
    currency: str = ""
    provenance: list[OfferEvidence] = Field(default_factory=list)


class TesterPriceCheck(Record):
    record_id: str
    isbn: str
    manually_verified: Literal[True] = True
    verified_at: str
    label: str = 'Tester-supplied printed ISBN; separate pricing experiment, excluded from claim totals'
    country: str
    currency: str
    replacement_cost: ReplacementCost = Field(default_factory=ReplacementCost)
    used_value: UsedValue = Field(default_factory=UsedValue)
    reason: str = ''
    provider_usage: list[dict] = Field(default_factory=list)


class Book(Record):
    excluded: bool = False
    exclusion_reason: str = ""
    id: str = Field(min_length=1)
    shelf: str = ""
    position: Index | None = None
    frame_ref: str = ""
    status: Literal["identified", "unidentified", "needs_appraisal"] | None = None
    title: str = ""
    author: str = ""
    edition: str = ""
    isbn: str = ""
    appraisal_note: str = ""
    spine_height_cm: Number | None = None
    spine_thickness_cm: Number | None = None
    id_confidence: Confidence | None = None
    replacement_cost: ReplacementCost = Field(default_factory=ReplacementCost)
    used_value: UsedValue = Field(default_factory=UsedValue)


class Dimensions(Record):
    w: Number | None = None
    h: Number | None = None
    d: Number | None = None


class ItemCost(Record):
    low: Number | None = None
    high: Number | None = None
    source: str = ""
    url: str = ""
    retrieved_at: str = ""
    currency: str = ""
    provenance: list[OfferEvidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def ordered(self):
        if self.low is not None and self.high is not None and self.low > self.high:
            raise ValueError("replacement cost low must not exceed high")
        return self


class Item(Record):
    excluded: bool = False
    exclusion_reason: str = ""
    id: str = Field(min_length=1)
    category: str = ""
    description: str = ""
    brand_model: str = ""
    is_print: bool | None = None
    frame_ref: str = ""
    dimensions_cm: Dimensions = Field(default_factory=Dimensions)
    status: Literal["priced", "range", "needs_appraisal"] | None = None
    replacement_cost: ItemCost = Field(default_factory=ItemCost)
    confidence: Confidence | None = None


class Totals(Record):
    book_count: Index = 0
    books_identified: Index = 0
    books_unidentified: Index = 0
    shelf_run_m: TotalNumber | None = None
    books_replacement_cost: TotalNumber | None = None
    books_used_value: TotalNumber | None = None
    items_replacement_cost_low: TotalNumber | None = None
    items_replacement_cost_high: TotalNumber | None = None
    excluded_from_totals: Index = 0
    books_needs_appraisal: Index = 0
    books_status_unknown: Index = 0
    missing_spine_thickness_count: Index = 0
    missing_book_replacement_count: Index = 0
    missing_book_used_count: Index = 0
    missing_item_range_count: Index = 0


class ReviewEntry(Record):
    ref_id: str
    reason: str


class Frame(Record):
    ref: str = Field(min_length=1)
    saved_path: str = ""
    timestamp_s: Number | None = None
    captured_at: str = ""
    sha256: str = ""
    width_px: Index | None = None
    height_px: Index | None = None
    capture_session_id: str = Field(default='', max_length=100)
    capture_elapsed_s: Number | None = None

    @model_validator(mode="after")
    def has_locator(self):
        if not self.saved_path.strip() and self.timestamp_s is None:
            raise ValueError("frame requires a saved path or sweep timestamp")
        return self


class ObservationSource(Record):
    record_id: str
    basis: Literal["visual", "user"]
    note: str
    frame_ref: str = ""
    source_turn_id: str = ""
    shelf_context: str = ""
    appearance: str = ""
    bbox: list[float] = Field(default_factory=list)
    observed_text: str = ""
    observed_author: str = ""
    association: str = "unresolved"
    visual_signature: list[float] = Field(default_factory=list)


class UnresolvedObservation(Record):
    id: str
    frame_ref: str
    candidate: dict
    visual_signature: list[float] = Field(default_factory=list)
    possible_record_ids: list[str] = Field(default_factory=list)
    reason: str = "Repeat or distinct physical copy not established; omitted from active totals."
    resolved_record_id: str = ""


class CatalogCheck(Record):
    record_id: str
    source_url: str
    retrieved_at: str
    status: Literal["verified_work", "ambiguous", "not_found", "unavailable"]
    reason: str
    observed_title: str
    observed_author: str
    matches: list[dict] = Field(default_factory=list)


class Amendment(Record):
    revision: Index
    record_id: str
    captured_at: str
    actor: Literal["voice", "manual"]
    before: dict[str, str | bool | int | None]
    after: dict[str, str | bool | int | None]
    source_turn_id: str = ""
    quote: str = ""


class PricingCheck(Record):
    record_id: str
    country: str
    currency: str
    checked_at: str
    reason: str
    appraisal_evidence: list[OfferEvidence] = Field(default_factory=list)


class CountryComparison(Record):
    record_id: str
    country: str
    currency: str
    replacement_cost: ReplacementCost = Field(default_factory=ReplacementCost)
    used_value: UsedValue = Field(default_factory=UsedValue)
    reason: str = ""


class ScaleAnchor(Record):
    preset: Literal['US Letter (portrait)'] | None = None
    frame_ref: str = Field(min_length=1)
    description: str = Field(min_length=1, max_length=1000)
    width_m: Number = Field(gt=0)
    height_m: Number = Field(gt=0)
    dimension_source: str = Field(min_length=1, max_length=2000)
    # Optional human annotations: clockwise/counterclockwise normalized image corners.
    corners: list[tuple[Annotated[float, Field(ge=0, le=1)], Annotated[float, Field(ge=0, le=1)]]] = Field(default_factory=list, max_length=4)

    @model_validator(mode='after')
    def convex_corners(self):
        if self.preset and (self.width_m != Decimal('0.2159') or self.height_m != Decimal('0.2794')):
            raise ValueError('US Letter (portrait) requires 21.59 cm width and 27.94 cm height')
        if not self.corners:
            return self
        if len(self.corners) != 4:
            raise ValueError('Provide all four anchor corners or leave them unknown')
        crosses = []
        for i in range(4):
            a, b, c = (self.corners[(i+j) % 4] for j in range(3))
            crosses.append((b[0]-a[0])*(c[1]-b[1]) - (b[1]-a[1])*(c[0]-b[0]))
        if not (all(v > 1e-8 for v in crosses) or all(v < -1e-8 for v in crosses)):
            raise ValueError('Anchor corners must form a nondegenerate ordered convex quadrilateral')
        return self


class MeasurementAssessment(Record):
    status: Literal['unsupported_capture'] = 'unsupported_capture'
    assessed_at: str
    assessed_revision: Index
    proposed_method: str = 'calibrated multi-view reconstruction with an in-sweep rigid metric board'
    confidence: None = None
    anchor: ScaleAnchor | None = None
    room_shape: Literal['unknown', 'rectangular', 'non_rectangular'] = 'unknown'
    wall_coverage: Literal['unknown', 'incomplete', 'reported_complete'] = 'unknown'
    frame_refs: list[str] = Field(default_factory=list)
    issues: list[ReviewEntry] = Field(default_factory=list)


class ClaimPacket(Record):
    sweep: Sweep = Field(default_factory=Sweep)
    room: Room = Field(default_factory=Room)
    books: list[Book] = Field(default_factory=list)
    items: list[Item] = Field(default_factory=list)
    totals: Totals = Field(default_factory=Totals)
    review_queue: list[ReviewEntry] = Field(default_factory=list)
    frames: list[Frame] = Field(default_factory=list)
    observation_sources: list[ObservationSource] = Field(default_factory=list)
    unresolved_observations: list[UnresolvedObservation] = Field(default_factory=list)
    amendments: list[Amendment] = Field(default_factory=list)
    catalog_checks: list[CatalogCheck] = Field(default_factory=list)
    pricing_checks: list[PricingCheck] = Field(default_factory=list)
    tester_price_checks: list[TesterPriceCheck] = Field(default_factory=list)
    country_comparisons: list[CountryComparison] = Field(default_factory=list)
    pricing_usage: list[dict] = Field(default_factory=list)
    measurement_assessment: MeasurementAssessment | None = None
    measurement_estimate: dict | None = None

    @model_validator(mode="after")
    def unique_and_resolved(self):
        ids = [line.id for line in [*self.books, *self.items]]
        if len(ids) != len(set(ids)):
            raise ValueError("book and item IDs must be globally unique")
        refs = [frame.ref for frame in self.frames]
        if len(refs) != len(set(refs)):
            raise ValueError("frame references must be unique")
        for line in [*self.books, *self.items]:
            if line.frame_ref and line.frame_ref not in refs:
                raise ValueError("populated frame_ref must resolve in frames")
        for source in self.observation_sources:
            if source.record_id not in ids or (source.frame_ref and source.frame_ref not in refs):
                raise ValueError("Observation source must resolve to a record and saved frame")
        for sighting in self.unresolved_observations:
            if sighting.frame_ref not in refs or (sighting.resolved_record_id and sighting.resolved_record_id not in ids):
                raise ValueError('Unresolved observation must retain saved evidence and valid resolution')
        if self.measurement_assessment:
            assessment = self.measurement_assessment
            required_refs = set(assessment.frame_refs)
            if assessment.anchor:
                required_refs.add(assessment.anchor.frame_ref)
            if not required_refs <= set(refs):
                raise ValueError('Measurement evidence must resolve to packet frames')
        if self.measurement_estimate:
            for plane in self.measurement_estimate.get('request',{}).get('planes',[]):
                if plane.get('anchor',{}).get('frame_ref') not in refs:
                    raise ValueError('Planar measurement evidence must resolve to packet frames')
        return self


def compute_totals(packet: ClaimPacket) -> Totals:
    """Sum current physical-copy lines; supplied packet.totals is never trusted.

    A line needing appraisal is excluded from both monetary sums. Otherwise
    each available book value contributes independently; item ranges require
    both bounds and a priced/range status. Missing amounts are not invented.
    """
    # Revalidate in case callers mutated lists or nested values after creation.
    packet = ClaimPacket.model_validate(packet.model_dump())
    books = [b for b in packet.books if not b.excluded]
    items = [i for i in packet.items if not i.excluded]
    eligible_books = [b for b in books if b.status in {"identified", "unidentified"}]
    eligible_items = [i for i in items if i.status in {"priced", "range"}
                      and i.replacement_cost.low is not None
                      and i.replacement_cost.high is not None]
    replacement = [b.replacement_cost.amount for b in eligible_books
                   if b.replacement_cost.amount is not None]
    used = [b.used_value.amount for b in eligible_books if b.used_value.amount is not None]
    thicknesses = [b.spine_thickness_cm for b in books if b.spine_thickness_cm is not None]

    def subtotal(values, population):
        # Empty inventory has a zero sum; an entirely unvalued population is unknown.
        return sum(values, Decimal(0)) if values or not population else None

    with localcontext() as context:
        context.prec = 50
        shelf_cm = subtotal(thicknesses, books)
        return Totals(
            book_count=len(books),
            books_identified=sum(b.status == "identified" for b in books),
            books_unidentified=sum(b.status == "unidentified" for b in books),
            books_needs_appraisal=sum(b.status == "needs_appraisal" for b in books),
            books_status_unknown=sum(b.status is None for b in books),
            shelf_run_m=shelf_cm / Decimal(100) if shelf_cm is not None else None,
            books_replacement_cost=subtotal(replacement, books),
            books_used_value=subtotal(used, books),
            items_replacement_cost_low=subtotal([i.replacement_cost.low for i in eligible_items], items),
            items_replacement_cost_high=subtotal([i.replacement_cost.high for i in eligible_items], items),
            excluded_from_totals=sum(
                b.status not in {"identified", "unidentified"}
                or b.replacement_cost.amount is None or b.used_value.amount is None
                for b in books
            ) + len(items) - len(eligible_items) + sum(r.excluded for r in [*packet.books, *packet.items]),
            missing_spine_thickness_count=len(books) - len(thicknesses),
            missing_book_replacement_count=len(books) - len(replacement),
            missing_book_used_count=len(books) - len(used),
            missing_item_range_count=len(items) - len(eligible_items),
        )


def finalize_packet(packet: ClaimPacket) -> ClaimPacket:
    """Return a validated copy with freshly computed totals; do not mutate input."""
    data = packet.model_dump()
    data["totals"] = compute_totals(packet).model_dump()
    return ClaimPacket.model_validate(data)
