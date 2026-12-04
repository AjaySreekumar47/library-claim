# Library contents claim agent

Independent local voice-and-camera prototype. The required reference app was run
before implementation; it is not imported or required to run this app.

## Reviewer entry points

- [3:25 live recording (Loom)](https://www.loom.com/share/481b140a6a1b45379036b82c82e4d147)
- [Matching demo packet details](evidence/final_live_demo/README.md): the ZIP is supplied separately; extract it,
  then open `report.html` and `claim_packet.json`. Relative frame links require extraction.
- [Results sheet](RESULTS.md) / [CSV](RESULTS.csv)
- [One-page architecture](ARCHITECTURE.pdf) / [text](ARCHITECTURE.md)
- [One-page failure log](FAILURE_LOG.pdf) / [text](FAILURES.md) / [detailed history](FAILURE_LOG.csv)
- [Requirement coverage](SUBMISSION_EVIDENCE.md)
- [Supplemental pricing status](evidence/supplemental_pricing/status.json)

The recording/ZIP pairing is user-designated. The video duration is user-reported
3:25; the ZIP's creation-to-freeze timer is 346.881 seconds (5:46.881), and its recorded
Live session is 182.0819 seconds. These measure different intervals; the video was
not independently viewed to establish exact coverage. The original ZIP is unchanged.
Its SHA-256 is `ea85976f017fd76f082737ded5552c6c2534a8304e70fde880797010c67438b2`.
Loom access could not be confirmed by the link checker; grant reviewer viewing access.

## Demonstrated results and limits

**Third-party bookshelf image evaluation:** fixed sample of 3 independent images,
85 annotated books, all images completed. Summed absolute count error **1/85 = 1.18%**;
exact normalized title matches **56/85 = 65.88%**. The title denominator is **all
annotated books**, not human-legible spines. This is not a full-room accuracy result.
See [protocol and limitations](PUBLIC_IMAGE_EVALUATION.md) and [raw prediction evidence](evidence/public_image_v2/RESULTS.md).

**Small live demo:** three retained physical book records; two active, Dream Fossil
excluded; one bottle; two saved voice amendments (exclusion and title correction).
Repeat book views associate with the existing records. Eight unresolved non-book
sightings remain for review. The frozen packet has blank locale, unknown pricing and
measurements; newer capabilities were not backfilled into it.

**Incomplete:** permissioned full-room sweep (60 books, 2 shelving units, 8 items),
independent ground truth, human-legible-title/confidently-wrong evaluation, 20 spine
accuracy checks, 15 price checks, ten-book second-country comparison, non-book recall,
and room-area accuracy. Real-frame spine calibration was attempted; no estimate
passed validation. Measurement work is stopped. Production pricing is blocked by
unavailable credentials; no supplemental offers are claimed.

## Setup and run

Python 3.12 is required. From this `app/` directory in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[test]'
```

[.env.example](.env.example) lists settings only. This app does **not** load `.env`.
Set credentials in the server process environment. Never copy the reference's `.env`.
Use a masked prompt in the same terminal that starts the server:

```powershell
$librarySecret = Read-Host 'Google API key' -AsSecureString
$librarySecretPtr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($librarySecret)
try {
    $env:GOOGLE_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($librarySecretPtr)
} finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($librarySecretPtr)
    $librarySecret.Dispose()
}
.\.venv\Scripts\python.exe -m uvicorn library_claim.server:create_app --factory --host 127.0.0.1 --port 4180
```

Open **http://127.0.0.1:4180** in Chrome/Edge and allow microphone/camera access.
Start a fresh sweep, Start voice, confirm country/currency, and Show camera. Hold
shelf groups steady; sampled analysis updates the provisional inventory. Speak a
correction or exclusion and check the saved amendment. Stop voice and camera before
export. Export reads the stored inventory and deterministic totals, not a model summary.
After stopping the server, clear the credential with `Remove-Item Env:GOOGLE_API_KEY`.

The configured defaults are `gemini-3.8-live` and `gemini-3.8-flash`, as used by this
prototype. Model access/billing must be available to the reviewer's account; overrides
are in `.env.example`. Local viewing of the supplied JSON/HTML/ZIP needs no credentials.

## Separate stages and optional pricing

Capture/live guidance, frame analysis, physical reconciliation, catalog retrieval,
pricing, measurements and review have separate interfaces. Credentials remain on the
server. SQLite and saved frames are under ignored `data/`; no production auth is provided.

The separate `/tester?sweep=<id>` page accepts a manually verified printed ISBN after
capture. It requires a production eBay Browse application token in
`LIBRARY_EBAY_ACCESS_TOKEN`; Gemini billing does not provide eBay access. Edition,
condition, currency and retrieved offer evidence must match. This page's results are
separate from claim prices/totals. No access was available for the supplemental check;
do not modify the frozen demo to add it. No new pricing integration is required.

## Offline checks (no API credits)

```powershell
.\.venv\Scripts\python.exe tests/run_offline.py
node tests/annotation_ui.mjs
```

Node is optional for the UI-handler check. The Python runner blocks outbound sockets.
The full development workspace passed 100 tests. In the clean bundle, one optional
historical original-ZIP replay may skip because that older private export is excluded;
portable bottle-first, long-hold, amendment and reconciliation regressions remain.
Synthetic fixtures verify software behavior, not real-world accuracy.

The supplied public results are frozen. Do not rerun `pilot`/`batch` unless intentionally
spending API credits. Third-party images and annotation CSVs are excluded because
redistribution permission is not established. Stored predictions, sample IDs/hashes,
protocol and usage evidence are included. The [independent evaluator protocol](EVALUATION_PROTOCOL.md)
defines ground-truth matching, denominators and confidence threshold; real-room inputs
were not collected or used for tuning.

## Main code

`server.py` serves the UI/API; `live.py` handles live turns/tools; `vision.py` samples
analysis; `store.py`, `continuity.py`, `reconcile.py` preserve physical records and
amendments; `catalog.py` retrieves catalog evidence; `pricing.py` and `tester_pricing.py`
retrieve offers; `measurement.py`/`planar.py` retain incomplete measurement capability;
`packet.py`/`outputs.py` compute and export totals; `evaluate.py` and
`public_image_eval.py` keep scoring separate from inference.
