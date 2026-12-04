# Results sheet

## Third-party bookshelf image evaluation

Fixed before inference: 3 images, 85 annotated book instances; 3/3 completed,
0 missing image predictions. Score images independently, not as unique physical books.

| Image | Predicted / annotated | Absolute count error | Exact titles / all annotated books |
| --- | --- | --- | --- |
| 20221128_100257_0.jpg | 25 / 24 | 1 | 17 / 24 |
| 20221128_100257_1.jpg | 30 / 30 | 0 | 24 / 30 |
| 20221128_100324_1.jpg | 31 / 31 | 0 | 15 / 31 |
| Total | 86 / 85 | **1/85 = 1.18%** | **56/85 = 65.88%** |

**Title denominator: all 85 annotated books.** Human legibility was not independently
labelled before predictions. Exact normalized multiset overlap is not physical-instance
identity accuracy or the assignment's >=70% human-legible title metric. 83/86 predictions
had nonempty titles; 3 were blank. Selected images share no catalog identities; physical
cross-view deduplication was not scored. Dataset images have no verified metric scale,
calibrated depth or independent measurement truth. No full-sweep performance is inferred.

## Small live demo (separate user-owned evidence)

The [Loom recording](https://www.loom.com/share/481b140a6a1b45379036b82c82e4d147) is
user-reported 3:25 and paired by the user with the [unchanged demo ZIP supplied separately](evidence/final_live_demo/README.md).
ZIP timer: 5:46.881; recorded Live session: 182.0819 seconds. These are different
intervals, not reconciled by rewriting evidence. Playback/access is unverified.

Bottle admitted r2; three books admitted r4. Repeat views r8/r10/r11 associate all three
without new book records. Dream Fossil excluded by voice r9; title corrected by voice
r16. Final r17: **3 retained books, 2 active, 1 excluded, 1 bottle, 2 voice amendments**.
Eight unresolved item sightings remain. 113 saved frames passed hash/reference checks.
Frozen locale is blank and all prices/dimensions remain unknown. Counts are provisional.

## Remaining requirements and instrumentation

| Requirement | Status | Outcome / remaining work |
| --- | --- | --- |
| Full-room collection and ground truth | Incomplete | Not measured; >=60 books; >=2 shelving units; >=8 non-books. True count, legible titles, 20 spines, 15 prices, items and room tape measurements incomplete |
| Human-legible title recall | Unevaluated | Unknown denominator; >=70%. All-annotated 56/85 cannot substitute |
| Confidently wrong | Unevaluated | Unknown denominator; <=3%. Defined denominator: all human-legible GT spines; confidence threshold >=0.90 |
| Spine dimensions | Incomplete / unevaluated | 0 accepted estimates; 20 samples within 15%. No numerical accuracy result; work stopped |
| Book price accuracy | Unevaluated | No prices retrieved; 15 prices within 25% against same source type. Supplemental manual-ISBN check blocked; excluded from claim totals |
| Same ten books in second country | Unevaluated | No prices retrieved; 10 matched books in second country. No provider access |
| Non-book category recall | Unevaluated | Unknown recall denominator; >=80%. 8 unresolved item sightings; not 8 verified physical objects |
| Room floor area | Incomplete / unevaluated | Unknown; Within 10%. Full-room sweep incomplete; work stopped |
| Room wall area | Incomplete / unevaluated | Unknown; Within 15%. Room height/shelving coverage/non-rectangular evidence incomplete |
| Public inference usage | Demonstrated | 1 validation error; 29575 SDK tokens; No estimated monetary cost. V2 latencies 61.928s / 49.990s / 40.262s; v1 49.444s |
| Demo model latency | Demonstrated | Median 12251.982 ms; range 7055.818-20037.823 ms; Not speech-response latency. Live setup 349.571ms; snapshots may overlap; cost unavailable |

[Machine-readable sheet](RESULTS.csv), [public evidence](evidence/public_image_v2/RESULTS.md), [demo audit](evidence/final_live_demo/summary.json), [complete requirement map](SUBMISSION_EVIDENCE.md).
