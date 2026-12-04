# Assignment coverage at submission

Evidence is separated into the fixed third-party image benchmark, user-owned small
live demo, software tests and incomplete real-room evaluation. The original demo
packet is supplied separately and unchanged. [Results](RESULTS.md) give denominators;
[README](README.md) gives setup and reviewer links.

| Requirement / pass bar | Status | Evidence / remaining work |
| --- | --- | --- |
| Reference run before independent work | Demonstrated by user report | Reference was run; app does not import it |
| Permissioned enclosed room, >=60 books, >=2 shelving units, >=8 non-books | Incomplete | Not substituted by public images or the three-book demo |
| Independent ground truth before tuning | Incomplete for real room | No completed count/title/20-spine/15-price/item/tape-room truth; public selection/scoring frozen before model runs |
| Voice/camera guidance, provisional inventory, saved-frame evidence | Demonstrated in small-demo export; video user-designated | 113 saved frames; three retained books; one bottle; original ZIP supplied separately |
| Voice amendment persistence | Demonstrated at small scale | Dream Fossil exclusion r9; title correction r16; two voice amendments in final r17 |
| Repeat-view reconciliation / distinct copies | Partially demonstrated | Later live repeats r8/r10/r11 create no new books; portable identical-title-copy regressions; full-room tracking unevaluated |
| Book count error <=5% | Partially demonstrated | Third-party still images: 1/85 summed absolute count error = 1.18%; not full-sweep physical accuracy |
| >=70% human-legible title identification | Unevaluated | Separate all-annotated-title result 56/85 = 65.88%; no pre-prediction legibility labels |
| <=3% confidently wrong | Unevaluated | Protocol threshold >=0.90, denominator all human-legible GT spines; independent truth/confidence absent |
| Catalog verification | Partially demonstrated | Live catalog results include one verified work, one ambiguous and one not found; edition identity not established |
| Twenty spine samples within 15% | Incomplete / unevaluated | Calibration attempted on real frames; zero accepted estimates. Work stopped |
| New/used prices, offer/source/condition/country/currency provenance | Implemented, live supplemental check blocked | Existing eBay adapter lacks accessible production token; values remain unknown; no new integration |
| Fifteen independently checked prices within 25% | Unevaluated | Zero verified comparison offers; no pricing accuracy result |
| Same ten books in a second country | Unevaluated | Interface exists; zero retrieved country comparisons |
| Non-book category recall >=80% | Unevaluated | One bottle in small demo; eight unresolved item sightings; no exhaustive >=8-item ground truth |
| Rare/signed/antiquarian/high-value/art appraisal | Implemented / offline tested | Human appraisal gates; real accuracy/demo coverage incomplete |
| Room length/width/height, floor area within 10%, wall area within 15% | Incomplete / unevaluated | No accepted room measurements or independent truth; measurement work stopped |
| Shelving wall area / non-rectangular rooms | Incomplete / unevaluated | Deterministic geometry exists, synthetic checks only; no observed complete geometry |
| Required packet fields, JSON numbers, deterministic totals | Demonstrated as export/software behavior | Frozen JSON/HTML/frames supplied; Decimal arithmetic, null unknowns; unchanged blank locale/duration preserved |
| HTML inventory/evidence/price-source/review report | Demonstrated as export | Extract matching ZIP and open report.html; unsupported prices/geometry stay unknown |
| Actual latency, usage, cost | Partially demonstrated | Public 4 calls / 1 error / 29,575 tokens; demo stage latencies recorded; monetary cost unavailable, Live snapshots not summed |
| Architecture / failure log / offline tests | Demonstrated documentation and software checks | One-page PDFs + source notes; 100 development tests; clean bundle may skip optional older original-ZIP replay |

## Submission boundary

Source ZIP/private repository contains app, tests, setup, environment example and
image-free evaluation evidence. The matching demo ZIP is a separate attachment, not
part of the repository. No third-party images/annotation CSVs, credentials, local
databases, virtual environments or browser profiles are included. No real-room pass
bar is claimed complete. [Pricing blocker](evidence/supplemental_pricing/status.json).
