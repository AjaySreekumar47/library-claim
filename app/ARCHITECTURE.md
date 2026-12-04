# Architecture note - independent library claim prototype

**Purpose and boundary.** A local, single-user contents-claim assistant records a
camera sweep and voice corrections into an evidence-linked provisional inventory.
The reference was run first but is not imported. This is a functional prototype,
not a completed room-scale valuation or measurement system.

**Data flow.** Browser microphone PCM and sampled JPEGs reach a loopback FastAPI
server. `live.py` uses Gemini Live for guidance and structured actions. Frames are
saved and hashed before `vision.py` submits selected frames for separate analysis.
An interval and single-flight scheduling limit model calls. Unknown identities,
prices, confidence and geometry stay empty/null rather than being fabricated.

**Physical records and corrections.** SQLite `store.py` is authoritative for the UI,
spoken count and exports. `continuity.py`/`reconcile.py` associate supported repeat
views using visual/spatial continuity, group context and text history, including
excluded records. Titles alone never prove a shared physical copy. Uncertain sightings
remain outside active counts until reviewed. Book/item admission is separate so a
bottle cannot block the first book group. Voice exclusions and corrections use quoted
transcript sources, revision-checked mutations and persisted amendments before
acknowledgement. Excluded records retain their evidence and history.

**Independent stages.** Open Library retrieval in `catalog.py` records provenance;
weak work matches cannot invent an edition/ISBN. `pricing.py` retrieves edition- and
condition-matched eBay offers, with country/currency, source and FX provenance;
appraisal cases are excluded from automatic pricing. `tester_pricing.py` isolates
manual-ISBN experiments from recognition and claim totals. Production access was
unavailable for submission. Planar geometry uses explicit human marks and a metric
reference, never language-model visual guesses. Real calibration attempts produced
no accepted estimate; spine/room measurement work is stopped and incomplete.

**Export and evaluation.** `packet.py` computes eligible totals with Decimal arithmetic;
`outputs.py` emits JSON numbers, escaped HTML and relative evidence links. The frozen
demo ZIP preserves the original packet rather than regenerating it with newer code.
`public_image_eval.py` freezes selection before inference, excludes annotation/ISBN
inputs, and scores each image independently. `evaluate.py` is a separate ground-truth
comparator; synthetic tests are not accuracy evidence.

**Observed evidence and tradeoffs.** Three public images: count error 1/85 (1.18%),
exact titles 56/85 (all annotated books). The later small-demo export retains three
books, two active after exclusion, one bottle and two voice amendments; eight
unresolved item sightings remain. Small text, occlusion, latency and conservative
admission still limit performance. Full-room correctness is unevaluated.

**Operations.** Credentials stay in environment variables; captures/SQLite stay local.
No production authentication or hosted deployment is supplied. Telemetry records
observed stage latency and SDK usage; monetary cost is unavailable. Live usage snapshots
may overlap and are not summed. Offline tests forbid external calls. See RESULTS.md,
FAILURES.md and evidence/final_live_demo/summary.json for measured scope and limitations.
