# Evaluation protocol v1.0 — defined before real evaluation

This protocol is implemented by `library_claim.evaluate.PROTOCOL`. It is fixed before
real scoring or tuning. No real-library evaluation result has been generated as part
of implementation. Tests use synthetic temporary directories, never `../ground_truth`.

## Freeze and physically match

Collect the real ground truth independently, reconcile its counts, and freeze a copy
before tuning. Retain collection dates, permission and evidence of the freeze. The
evaluator reads the CSVs but never writes to them or uses them to populate predictions.
It records SHA-256 for read inputs, the evaluated packet and protocol version. Hashes
support reproducibility but do not prove that collection preceded tuning: that chronology
still needs human documentation.

Export and extract the actual packet ZIP. Create `matches.csv` outside ground truth
using `templates/matches.template.csv`. Each observed ground-truth book/item requires
one row: `kind` = `book` or `item`, `ground_truth_id`, `prediction_id`. Match physical
copies by reviewed images/location, **not by title similarity**. Leave `prediction_id`
empty for a missed physical object. Prediction IDs may occur at most once per kind;
unknown IDs and duplicate mappings are rejected. Unmapped predictions are extra
candidates. An incomplete matching file makes correspondence-dependent metrics
`not_evaluable`. Do not merge predictions or change GT to improve the score.

Empty preallocated collection slots are ignored. Observed book rows have a legibility
declaration or title; observed non-book rows have category or description. Observed
IDs must be unique. Exactly one completed session with an independent `true_book_count`
is required. The complete book list must reconcile with that count. Session eligibility
checks permission, enclosed room, at least 60 books, 2 shelving units and 8 non-books.
Those checks rely on recorded declarations and do not independently verify the room.

## Fixed scoring definitions

All relative errors are `abs(prediction - truth) / truth`; truth must be positive.
Boundary values pass. No prediction is substituted for an unknown value. No rounding
is applied to the score before comparing against a threshold.

| Pass bar | Sample / denominator | Error / rule |
| --- | --- | --- |
| Book count within 5% | One independent session count; denominator = true physical book count | Count **all** predicted book lines, including unresolved duplicates/appraisal records. Relative count error ≤0.05. Supplied packet totals are recomputed. |
| ≥70% legible spines identified | Every human-legible GT physical spine; denominator = their count | Exact normalized title equality on one-to-one physical matches. Recall ≥0.70; missing titles/matches are incorrect. |
| ≤3% confidently wrong | Sample size = confident title claims; denominator = **all human-legible GT physical spines** | “Confident” means `id_confidence >= 0.90`. Numerator = wrong titles on mapped legible spines **plus unmatched confident title claims**, including extra copies. Rate ≤0.03. |
| Spine dimensions within 15% | At least 20 distinct measured book IDs; sample denominator = recorded measured spines | Both height and thickness must have relative error ≤0.15 for **every** sample. Report per-dimension errors and maximum; a mean cannot hide an outlier. |
| Book prices within 25% | At least 15 distinct sampled book IDs; denominator = recorded price checks | Every supported price comparison must have relative error ≤0.25, with comparable source type, value type, edition, locale, currency and checkout basis. Report each error and maximum. |
| ≥80% non-book items found with correct category | Complete non-book list matching session count; denominator = all GT non-book items | One-to-one physical match and exact normalized category; recall ≥0.80. Missing/miscategorized objects fail. Extra candidates are not true positives. |
| Floor area within 10% | Recorded total or disjoint measured area segments; denominator = true area in m² | Relative area error ≤0.10. |
| Wall area within 15% | Recorded gross wall total or disjoint measured wall segments; denominator = true area in m² | Relative area error ≤0.15, using gross wall-envelope convention. |

Normalization is Unicode NFKC + casefold + collapsed whitespace. No fuzzy title/category
matching, synonym model, edition guessing or language-model scoring is used. An adjudicated
alias policy could be a future protocol version, but must not be chosen after inspecting
scores. Titles are a work-identification score, not an edition-verification score.

**Confidence cannot silently disappear from the denominator.** Any nonempty predicted
title with null confidence makes the confidently-wrong bar `not_evaluable`. A confident
claim on a GT-illegible spine is also unjudgeable and blocks that bar. Such records are
reported explicitly. The current visual pipeline deliberately does not invent confidence,
so a real run may be unevaluable for this bar until an evidence-based confidence policy
is implemented and fixed before evaluation. The evaluator never assigns confidence.

Missing predictions fail an otherwise evaluable sample; incomplete/invalid GT or missing
physical matching makes the metric unevaluable. Invalid duplicate sample IDs are rejected.
All recorded sample rows participate; do not discard difficult samples. Minimum counts
are not prefilled with targets or synthetic observations. `error: null` means no numeric
error is available, not zero; status/reason must be inspected alongside aggregates.

## CSV conventions

- `spine_measurements.csv`: both `spine_height_cm` and `spine_thickness_cm` must be
  positive for every observed sample, with a unique `measurement_id` and real `book_id`.
- `price_checks.csv`: `value_type` is exactly `replacement_cost` or `used_value`.
  `source_type` must equal the predicted provenance source type (current eBay adapter:
  `marketplace_asking_price`). This is not comparable to a completed-sale or catalog
  list price. Source URL and retrieval time are required. Use `converted_amount` with
  `target_currency` only if an independently documented conversion exists; otherwise
  use `original_amount`/`original_currency`. The evaluator never obtains FX rates.
  Supplied `matched_isbn` must match the predicted edition ISBN (valid ISBN-10/13
  equivalence supported); supplied edition and condition must match. Sweep country
  must equal the GT session country. For the current merchandise-only source basis,
  `shipping_included` must be `no`/`false`/`0`; `tax_included` must be
  `source_amount_only` or `no_additional_tax` to explicitly document that no checkout
  taxes were added (the source may already include VAT). Basis/source mismatches fail
  the sample rather than being removed. Ambiguous basis must be resolved from source
  evidence, not relabelled to force a pass. Check source dates/availability manually;
  the evaluator has no live price access or fixed temporal-comparability tolerance.
- `room_measurements.csv`: use `measurement_type` `floor_area`/`floor_area_m2` or
  `wall_area`/`wall_area_m2`, and `unit` `m2`, `m^2` or `m²`. Floor `area_convention`
  is `floor_footprint` or `floor_area`; wall convention is `gross_wall_envelope` or
  `gross`. Multiple rows require unique nonempty `segment_id` and independently
  confirmed disjoint segments. Use either a total or its segments, never both. Net
  paintable wall areas are not comparable. Length/width/height tape rows alone do not
  establish floor area: no rectangle is silently assumed for an irregular room.

Room length/width/height and shelving coverage have no numeric accuracy pass bars in
the supplied brief; their completeness, measurement evidence and method limitations
remain manual deliverable checks. The same ten-book second-country comparison is also
a deliverable check, not a substituted primary-country price score.

## Run (after the real dataset and matches exist)

From `app/`, with the venv installed:

```powershell
.\.venv\Scripts\python.exe -m library_claim.evaluate --packet data\review\claim_packet.json --ground-truth ..\ground_truth --matches data\review\matches.csv --output data\review\evaluation.json --dataset-label real
```

Paths above are intended destinations, not supplied results. Output cannot overwrite
ground truth, the prediction packet or matches file. `--dataset-label` is mandatory;
use `synthetic` for fixtures. The result includes every pass bar, threshold, sample size,
denominator, error, per-sample diagnostics, eligibility, input hashes and manual checks.
`overall_pass` requires every eligibility condition and bar to pass. A synthetic pass
is labelled `not_real_world_accuracy: true`; it is never an assignment accuracy result.

Run offline regression tests with outbound connections blocked:

```powershell
.\.venv\Scripts\python.exe tests/run_offline.py
```

The Windows asyncio internal socket pair is allowed; external connections are blocked.
HTTP/SDK tests use mocked responses or in-process ASGI clients. No API credits are needed.
