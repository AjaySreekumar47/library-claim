# Third-party bookshelf image evaluation

This is a separate third-party still-image evaluation, **not** the permissioned real
room assignment evaluation. No physical dimensions, room area, live correction, or
full-sweep performance is scored. Cross-photo repeats are never deduplicated.

## Verified access and fixed sample

Source: [llabres/library-dataset](https://github.com/llabres/library-dataset), commit
`24a16b1a93faaafab726e771143ba6f5a2c6c16c`.
The original and split archives were accessible through the README's SharePoint links
with `download=1`. Both returned ZIP content; byte-range checks returned HTTP 206.
Original archive size: 400,788,041 bytes; split archive size: 1,476,113,741 bytes.
Only ZIP directory ranges and selected image members were downloaded, not whole archives.
The web-page fetcher's failure did not establish that the archive itself was blocked.

There are **406 annotation image IDs**, all matched exactly by basename to members of
the split ZIP. The CSV contains 8,435 rows: 7,168 with `not_book=False`, 1,267 with
`not_book=True`, 402 with `not_in_db=True`, and 256 with `segmentation_merged_books=True`.
These flags overlap; the latter two counts are not disjoint totals. CSV rows are
segmentation/annotation records, not automatically unique physical books across images.
The README's original-image totals differ from this split-image CSV; they are not used
as the scoring denominator. The annotations have no legibility field or per-spine
image coordinates suitable for spatial prediction matching.

The frozen selection rule is: exact filename matches, exclude every image containing
any merged-book-region flag, require at least one book row, sort names lexicographically,
then take the shortest prefix reaching at least 60 `not_book=False` rows. There were
222 eligible images. The prefix is:

| Image ID | Book annotation rows | Excluded non-book rows | Book rows with catalog titles |
| --- | ---: | ---: | ---: |
| `20221128_100257_0.jpg` | 24 | 3 | 24 |
| `20221128_100257_1.jpg` | 30 | 0 | 30 |
| `20221128_100324_1.jpg` | 31 | 0 | 31 |
| Total image-level instances | **85** | **3** | **85** |

All selected book mask IDs are unique within their image; none of the selected book
rows are marked not-in-database. A visual preview shows bookshelf scenes consistent
with the labels, but no exhaustive human count/coverage audit is claimed. Count scores
compare against the annotated single-book regions, not proven exhaustive visibility.
Two selected images are crops sharing the same original-photo prefix; they are scored
separately, and the total 85 is not asserted to be 85 distinct physical copies.

The selected images, filenames, selection rule, hashes and timestamp are saved in
`data/third_party/library_dataset/selection.json`. `inference_manifest.json` freezes
the model, prompt/schema hashes and exact model-input hashes before the pilot. Inputs
are EXIF-transposed RGB JPEGs, width at most 960, quality 85, matching the default
browser's nominal frame size/quality. Pillow and browser JPEG encoders differ. The
source images are much wider; downsampling can make otherwise legible text unreadable.
No resolution or prompt tuning after inspecting predictions is permitted in this run.

## Label isolation and title denominators

Inference imports `GeminiFrameStage`, not LiveBridge, Store or the catalog adapter. It
passes only frozen image bytes and the existing `vision.PROMPT` to Gemini. It does not
pass annotation rows, inventory lists, OCR labels, counts or titles. The repository's
inventory CSV was not downloaded. Annotation files are read only by preparation and
scoring; they are never sent to a model or catalog service.

The dataset does not label legibility. Therefore the default title metric is explicitly
**all-annotated-title recall**, denominator **85** after all images complete (24/30/31
per image). Normalize Unicode NFKC, case and whitespace only. Count multiset overlap
within each image, so repeated titles cannot receive unlimited credit. No fuzzy
matching, subtitle dropping or post-hoc synonym rules. This is image-local title-set
retrieval, not spatial physical-instance title accuracy and not the assignment's ≥70%
human-legible-spine metric. Exact spelling/subtitle differences can lower this score.

To add the human-legible metric, hand-mark `legibility.template.csv` **before the pilot**:
copy it to `legibility.reviewed.csv`, inspect the source and model-input images without
viewing predictions, and fill `legible` as `yes`, `no` or `unknown`, `reviewer`, and useful
position notes. Mark yes only when the complete annotated title is actually readable
in the model input, without using the catalogue to complete unreadable text. The sheet
contains annotation titles for identification but no predictions: it is blind to model
output, not blind to ground truth. Unknown labels are reported, never invented. Freeze:

```powershell
.\.venv\Scripts\python.exe -m library_claim.public_image_eval freeze-legibility --legibility-csv data\third_party\library_dataset\legibility.reviewed.csv
```

The command requires one decision per annotated book row and refuses changes after an
inference attempt. If not completed, human-legible title accuracy stays **unevaluated**;
all-annotated-title recall remains a separately labelled fallback. No AI-generated
legibility judgments are presented as human markings.

## Pilot, then batch

A small synthetic scoring check was run during preparation, before any model call.
It checks duplicate-title multiplicity, book-versus-item counting and denominators.
Its receipt is `offline_check.json`; it is not a dataset accuracy result.

From `app/` in the existing credentialed PowerShell (no key in source or command text):

```powershell
# Exactly the first selected image; no automatic retries.
.\.venv\Scripts\python.exe -m library_claim.public_image_eval pilot
# Inspect pilot status. The batch refuses to start unless that pilot succeeded.
.\.venv\Scripts\python.exe -m library_claim.public_image_eval batch
# Offline scoring; no model or catalog calls.
.\.venv\Scripts\python.exe -m library_claim.public_image_eval score
```

Pilot is at most one `generate_content` invocation; batch is at most two additional
invocations. SDK retries are disabled. Existing attempts are retained, not silently
rerun, overwritten or cherry-picked. An interrupted attempt may have unknown provider
completion and is reported as such. Errors retain only safe exception category/status,
not credential-bearing SDK exception text. Raw model text is saved before parsing in
`predictions/*.raw.txt`; parsed candidates, usage and attempt status are saved separately.
Each prediction references the exact input hash. Billing cost stays unknown if the SDK
does not expose it. Human-legibility and protocol hashes are checked during scoring.

`RESULTS.md` and `results.json` show per-image predicted/annotated counts, signed and
absolute errors, exact title-match numerators/denominators, completion, API attempts and
errors. Failed/unrun images are not zero-count predictions; full-sample title recall is
null until all three succeed. Completed-image metrics are explicitly partial. Neither
pilot success nor batch completion implies accuracy success.

For reproduction in a fresh local cache only:

```powershell
.\.venv\Scripts\python.exe -m library_claim.public_image_fetch --root data\third_party\new_declared_run
.\.venv\Scripts\python.exe -m library_claim.public_image_eval prepare --root data\third_party\new_declared_run
```

This downloads public data, not model predictions. Existing frozen runs are never
overwritten. If archive access changes, verify a real filename mapping before any
fallback; the two renamed GitHub example JPEGs are not treated as exact CSV matches.

## Reuse and submission boundary

The repository includes an MIT license, copyright 2024 Llabrés. It is retained locally
as `LICENSE.source.txt`. The license text describes software and associated documents;
the README supplies no separate explicit image/archive reuse terms. This evaluation
does not resolve every underlying image/book-cover right. Third-party source images,
resized inputs, previews and annotations stay in ignored `app/data/third_party/`, outside
normal sweep databases and claim-packet exports. Do not add them to the submission ZIP.
Submit code, source attribution, image IDs/hashes and metric reports rather than images
unless redistribution terms are independently confirmed. No reference app or local
ground-truth observations are modified.
# Active run after pilot protocol failure

On 2026-12-03 the original pilot reached Gemini but failed local validation because
all 26 returned bounding boxes contained coordinates outside 0–1. It made one API
call; its raw response, usage and error remain unchanged in `data/third_party/library_dataset`.
The original request omitted numeric bounds. The corrected request explicitly bounds
coordinates and clarifies the range; it does not reinterpret or repair the old response.

The active run is `data/third_party/library_dataset_v2`, with the identical selected
images, preprocessing, scoring code and title policy. Add
`--root data/third_party/library_dataset_v2` to pilot/batch/score commands below.
It requires a new successful pilot. Existing v1 results are historical snapshots;
current code intentionally rejects their old prompt/schema hash when asked to rerun.
Report calls/errors across both attempts, not only the successful run if one follows.
No pre-prediction human legibility review was completed, so do not retroactively claim
that metric. The all-annotated-title metric remains separately labelled.

