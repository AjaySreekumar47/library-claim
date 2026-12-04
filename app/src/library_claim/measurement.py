"""Evidence-readiness gate, deliberately not a metric reconstruction solver.

No predictor accepts room dimensions, ground-truth files, model boxes or model estimates.
See MEASUREMENT_METHOD.md for the proposed method and missing prerequisites.
"""
from datetime import datetime, timezone
from typing import Literal
from pydantic import Field
from .packet import Record, ScaleAnchor, MeasurementAssessment, ReviewEntry, Room, finalize_packet


ROOM_FIELDS = ('length_m', 'width_m', 'height_m', 'floor_area_m2', 'wall_area_m2', 'shelved_wall_area_m2')


class MeasurementRequest(Record):
    expected_revision: int = Field(strict=True, ge=0)
    anchor: ScaleAnchor | None = None
    room_shape: Literal['unknown', 'rectangular', 'non_rectangular'] = 'unknown'
    wall_coverage: Literal['unknown', 'incomplete', 'reported_complete'] = 'unknown'
    wall_frame_refs: list[str] = Field(default_factory=list, max_length=100)


def assess_measurement(packet, request):
    """Record declared evidence, explicitly clear unsupported predictions, never guess."""
    result = packet.model_copy(deep=True)
    result.measurement_estimate = None
    issues = []
    def issue(reason, ref=None):
        issues.append(ReviewEntry(ref_id=ref or packet.sweep.id, reason=reason))
    if request.anchor is None:
        issue('Metric calibration missing: no known-size anchor registered from the sweep.')
    else:
        issue('Anchor specification recorded as user-declared evidence, not validated camera calibration or metric reconstruction.')
        if not request.anchor.corners:
            issue('Anchor pixel corners are unknown; even planar calibration inputs are incomplete.')
    issue('Capture lacks verified camera intrinsics/distortion, solved poses and a validated metric reconstruction. A scale marker alone cannot resolve scene depth.')
    if request.wall_coverage != 'reported_complete' or not request.wall_frame_refs:
        issue('Incomplete or unverified wall coverage: cannot close a floor boundary or compute whole-room wall/shelved-wall areas.')
    else:
        issue('Complete wall coverage is user-reported only; saved views do not establish a closed, reconstructed room boundary.')
    if request.room_shape == 'non_rectangular':
        issue('Non-rectangular room: requires an evidenced closed floor polygon and individual wall surfaces; do not substitute length × width or a bounding rectangle.')
    elif request.room_shape == 'unknown':
        issue('Room shape unknown; rectangular geometry must not be assumed.')
    for name in ROOM_FIELDS:
        issue(f'room.{name} is null: calibrated surface/endpoint evidence is unavailable.')
    issue('room.scale_method is empty and confidence is null: no scale solution or validated uncertainty method was applied.')
    for book in result.books:
        book.spine_height_cm = None
        book.spine_thickness_cm = None
        issue('spine_height_cm and spine_thickness_cm are null: no calibrated spine-plane boundaries; image boxes and a remote scale anchor are insufficient.', book.id)
    result.room = Room()
    refs = list(dict.fromkeys(([request.anchor.frame_ref] if request.anchor else []) + request.wall_frame_refs))
    result.measurement_assessment = MeasurementAssessment(assessed_at=datetime.now(timezone.utc).isoformat(),
        assessed_revision=request.expected_revision, anchor=request.anchor, room_shape=request.room_shape,
        wall_coverage=request.wall_coverage, frame_refs=refs, issues=issues)
    return finalize_packet(result)
