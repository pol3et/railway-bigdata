# Documentary qualification

Before issuing an assignment, check the ten source slots through the preparation
command. This command requires a registered capture and registered page images;
it does not need a published primary reading or read either reader's predictions.

```sh
python -m railway_engine.evaluation.documents.preparation selection --config /absolute/preparation.json --out /absolute/checked-selection.json
```

The configuration is `{"selection_path":"/absolute/selection.json"}`. Use
`RAIL_DATABASE_URL` with read access to `raw.artifact` and `raw.fetch`, and the
canonical `RAIL_RAW_ROOT`. Each entry adds `slot`, `source_path`, `media_type`,
`source_url`, the exact registered `captured_at`, and `publisher_family` to the
`gold`/`image_path` inputs below. Slots are DE1/DE2, HU1/HU2, EN1/EN2, SC1,
CH1, WEB1/WEB2: eight PDF targets and two native controls. Empty or rejected
slots remain in `coverage.missing_slots`; exit 3 means not ready for assignment.
Only exit 0 with `ready_for_assignment: true` may feed the bundle command.

Source and view bytes must match the raw register and canonical paths. PDF views
must reproduce D's full physical page at 150 dpi. Use D's renderer to register
both 150-dpi views and 36-dpi thumbnails. Tables need an actual numeric grid;
text alignment supports tables whose rules stop at the header. A source-bound
visual check distinguishes tables from chart labels. This is not a numeric
quality assessment. The human return still supplies values, headers and years.
SC1 additionally needs no usable text layer, a substantial raster, visible ink,
and a visual check. A title-only scan is a narrow OCR control, not a prose test.

For table slots and SC1/EN2/CH1, include `source_inspection` with the exact `artifact_sha256`,
`page_no`, `image_sha_view`, a `note`, and respectively `raster_text: true`,
`multi_column: true`, or `chart: true` (`numeric_table: true` for table slots).
These are source-layout observations made
before evaluation, never gold labels. They cannot replace independent returns.
Preparation clears all cells, regions, reading order and human confirmation in
its output. It never grants roles or changes the raw register.

The issued assignment waits for independent human returns and upstream corpus
publication. An unassigned candidate inventory must never be used as truth. The
preparation and system commands below can be exercised against explicitly
synthetic returns while those inputs are pending.

ED measures two frozen readers against independently confirmed page annotations.
Run commands through `python -m railway_engine evaluation.documents`:

```sh
python -m railway_engine evaluation.documents bundle --selection selection.json --assignee UUID --out bundle
python -m railway_engine evaluation.documents intake --bundle bundle/assignment.json --return return.json --pages corrected-pages --out truth.json
python -m railway_engine evaluation.documents run --manifest confirmed-manifest.json --readers text_layer,structural --out qualification
```

The selection contains `pages`, each with a PageGold `gold` identity and `image_path`.
Bundle creation verifies image hashes and strips all cells, regions and reading order.
With `RAIL_DATABASE_URL`, `RAIL_USER_ID` and `RAIL_WORKSPACE_ID`, issuance and intake
use H's registered review ports. Without those variables, issuance is a local draft;
register and reissue it to the real reviewer's UUID before using it operationally.
Intake requires both the canonical label return and corrected page JSON files named
by item UUID. Uncertain labels stay outside confirmed truth. Exposure history and
original inputs are retained separately from the 50-case evaluation set.

The closed `document-quality/1` schema defines the run manifest. Freeze source/image
hashes, physical page numbers, corrected labels and their intake digest, required
facts, `required_quote_region_ids`, passage alternatives, active primary reading IDs,
reader revisions, settings,
and the current contract/numeric-policy digests before the run. `source_url` and
`captured_at` must match the retained registered source. Required numeric associations
are the full row/column headers and applicable year; legacy PageGold remains readable
but lacks qualification support. New association fields travel as one complete group.

Configure `RAIL_RAW_ROOT`, `RAIL_MODEL_CACHE_ROOT`, `RAIL_ADMIN_RO_DATABASE_URL`,
`RAIL_JOB_DATABASE_URL`, and `RAIL_WORKSPACE_ID`. The direct CLI claims only its own
submitted comparison on the thin ledger. Platform pgqueuer workers call the registered
`doc.compare@1` handler with `RAIL_DOC_QUALITY_CONFIG` pointing to a public JSON object
containing `manifest` and `out`. No inference runs inside the retrieval transaction.

R1 uses complete visible pdfplumber words inside gold cell boxes. Its cell score is
conditional on that geometry. R2 uses the existing bounded offline Docling adapter and
receives no gold boxes or text. Its revision includes the installed package version
and a content digest of the local model weights and configuration. Native HTML pages are controls: eight PDF targets and two controls are
the planned denominator. Failed readers retain empty predictions, failure traces and
missing-cell denominators; only successful drafts get published shadow readings.
Measurement grids include null missing slots and unmatched native cells. Native
geometry remains in the registered trace. Shadows are never promoted automatically.

Scores use one-to-one IoU >= 0.5 matching, descending IoU with stable tie ordering.
Text distance is token-level edit distance, alongside order, numeric tokens, exact
value/unit/row/column/year, block kinds, diacritics and quote-location scores. Empty
support is null. Structural recommendation requires improved order and cell scores
and no more than one lost numeric token on each page; otherwise hybrid remains the
recommendation. Blanket uncertainty cannot pass usefulness requirements.

Exit codes: 0 qualified, 2 measured but unqualified, 3 invalid/incomplete or failed.
Every run writes manifest, cells JSONL, metrics, retrieval, gate, report, spend and
permissions files. A registered trace/run ID additionally requires successful fenced
publication. Synthetic tests are never real recall evidence. Hosted calls are disabled.
A real pass needs required facts, a complete usable table in each of de/hu/en, zero
unflagged numeric errors and every required passage group in ten served hits on all
three retrieval legs. Partial labels never establish completion of all ten targets.

The persisted cell contract has no human/source-policy year-provenance field.
`year_not_applicable` therefore fails closed in both Python and SQL, even if an
unbound mapping supplies a provenance key. The contract extension is a separate
follow-up. K11 requires resolved value/unit/year/row associations; grounded digits
alone remain unchecked. See the lane report for run evidence.

The lane's Docker test recipe is `tests/engine/ED/compose.qualification.yaml`.
It reuses the shared CPU document image, adding pytest and a Chromium test
runtime for the existing offline editor checks. Test databases use `rail-shared`
on port 55430; the isolated preparation stack uses port 55486. Never manage the
shared server's lifecycle. A full stack's captures are not published corpus
evidence; retain registration receipts before removing its local volume.

The preparation command also supports `freeze` and `import`. Freeze configuration
supplies `selection_path`, `requirements_path`, `truth_paths` (bundle_path,
return_path, pages_dir), `reader_revisions`, and an explicit `synthetic` marker for
fixtures. Requirements contain `pages` keyed by page ID with required_facts and
required_quote_region_ids, plus numeric_questions and passage_questions. Freeze
replays the cumulative return, joins one published primary reading per page and
pins active readings in one read-only repeatable snapshot. It writes the existing
DocumentQuality manifest and a separate coverage.json. Prose questions stay in the
coverage receipt because the numeric-question contract requires fact IDs. The
release reader is fixed as structural before scoring.

`build_assignment_page(issued, selection, out)` uses LA's golden HTML/CSS,
portable embedding, contract validator, and canonical hash helpers. Its PageGold
controller adds source-region drawing, block/cell fields and reading order. It
exports **one** page-labels.json containing the canonical label return and the
exact PageGold annotations. Source cards retain publisher, document title,
capture time and original link; source content remains inert. This renderer is
for an already issued blind Review bundle; it does not create reviewer truth.
The selection CLI accepts an explicit list of existing `raw_roots` for retained
stores. The ordinary canonical root remains preferred. Retained originals can
also be exposed there with regular hard links on the same filesystem: verify
inode identity and SHA-256; never create a second payload copy.

For a teammate return, use `preparation import --config /absolute/import.json
--out /absolute/truth.json`. Configuration contains bundle_path and export_path.
Configure Review as the issued reviewer through RAIL_DATABASE_URL, RAIL_USER_ID
and RAIL_WORKSPACE_ID. The import unpacks and validates the exact annotations,
uses the existing registered intake, and archives assignment, return and
item-UUID page JSON files under truth.inputs. Missing, conflicting and changed
returns fail closed. The new controller records elapsed editing time; delivery
time is a separate operational fact and remains null until real delivery.

The system driver is `python tests/engine/ED/qualification_system.py --data
/absolute/data --out /absolute/run`. It consumes system-config.json, freezes
truth, calls the existing comparison command, runs separate native quote/OCR
controls and prose retrieval, verifies the terminal registered trace through a
fresh database connection, checks the corpus again, and writes receipt.json.
A missing real return writes a blocked receipt. Synthetic fixtures always keep
measurement_complete and release_qualified false. OCR configuration needs an
existing attributed ocr_run_id; its strength and confidence are kept separately.

Reporting sums metric numerators and denominators by reader, language and page
kind; it never averages page percentages. All ten confirmed slots, eight reader
pairs attempted, both native controls attempted and a verified terminal trace
are required for measurement completion. Release additionally requires the
existing numeric gate and every declared numeric/prose question passing keyword,
vector and merged top-ten retrieval. Reader failures retain attempted pairs and
missing predictions. Native-control geometry remains unsupported. No automatic
promotion or T61 year exemption is introduced.

## Snippet key (railway-snippets/1)

The full page copy above was estimated at 9-13 hours of human work. The snippet
key replaces it for the teammate assignment. `snippets.issue(selection,
assignee, out, review=...)` samples 37 boxes over the ten slots from the page
rasters only (`snippets.PLAN`): grey morphology finds thin marks on a flat
ground, recursive whitespace cuts split them into line pieces, and a seeded,
vertically stratified draw picks pieces (table pages draw 60% from
number-sized pieces). Long lines are cut to three words. The seed is
`sha256("railway-snippets/1|slot|image_sha_view")`. The two web bands are
layout notes from the screenshots. No reader output is read at any step.

Each issued item is ordinary blind PageGold whose regions are the empty boxes.
`_snippet_page.build_snippet_page` renders one box at a time (Enter saves,
autosave in the browser, accent buttons). On table pages a typed number asks
for the first three words of its row label and its column header. The download
`snippet-labels.json` (`railway-snippet-export/1`) carries the canonical label
return, PageGold pages (typed regions, one cell per table number), unreadable
box IDs and per-box times. `preparation import` detects it and runs
`unpack_snippet_export`, which checks the boxes are unchanged before the
existing intake and Review import.

What the snippet key cannot measure: reading order, region segmentation and
block kinds, full-page text distance, complete tables (`usable_tables`) and
quote locations. `snippets.score_snippets` scores what it can: exact snippet
text in reader blocks covering at least half the box, word and number recall
there, diacritics, and row/column association for labelled table numbers.
`snippets.recommend` replaces the order criterion with snippet hits and retains
the existing per-page number-loss rule. Freeze and manifest validation replay
the original snippet export; its sampler and unreadable boxes are bound by the
intake digest. Import archives that full export as `truth.inputs/return.json`.
Use that file with `truth.inputs/assignment.json` and the `truth.inputs` directory
as the three truth paths for freeze. Old snippet archives containing only the
canonical labels must be re-imported from the original download; they fail closed.

The runner selects snippet scoring from the validated frozen truth. Reports show
counts by reader and language, with separate native-control counts (target two),
and retain denominators on failed readers. Native snippet controls search native
text without geometric claims; they never count as PDF pairs. Blank/unsupported
support remains null. Complete tables, reading order, units and quote locations
are **not measured** by snippets. A snippet-only comparison always leaves the
document gate unqualified. This implements M29(a)'s reader comparison while the
complete-table release rule remains visibly unmeasured. The option (b) slot is a
separately frozen full-page DE1 Table 2 pass through the existing full-page runner;
it does not supply the other languages or replace their release evidence.
T61's year-not-applicable limitation still fails closed. No model calls occur.

`tests/engine/ED/snippet_smoke.py OUT` exercises the sampled comparison with
explicit synthetic reader fixtures and renders a synthetic report. It never
imports a human return or qualifies release.

## A1 sampled parsing score

The retained A1 return has ten development pages: 37 sampled text snippets,
17 numeric annotations on four pages, free-text metric descriptions, and four
human problem notes. Its bundle hash and item IDs match the saved blind A1
assignment. The small fixtures in `fixtures/a1-*.json` preserve the original
return and assignment; the source manifest contains only public document hashes,
physical page identities, public titles, publishers and media types. The original assignment register does
not need restoring.

With the engine's document dependencies installed, run from the repository root:

```sh
RAIL_MODEL_PROFILE=scripted PYTHONPATH=src:. python -m railway_engine.evaluation.documents.a1_score
```

`RAIL_DATA_ROOT` defaults to `~/railway-data`. Sources are read only from
`raw/sha256/<first two>/<next two>/<artifact hash>` and verified against that
hash. Outputs are `defense/s-snippet/run/results.json` and `results.md` under the
data root. `--data-root` and `--out` override those locations; `--assignment`,
`--labels` and `--sources` accept another compatible saved return. No network,
database, hosted model or source collection is involved. Use a fresh output
folder for each additional run to retain earlier evidence.

The command validates the original bundle, annotation hashes, unchanged snippet
geometry and human confirmations through the existing snippet intake. It passes
only document identity and numeric cell coordinates to `TextLayerReader`.
Gold text, values, headers, units and metric names never enter the reader.

Read the scores as **sampled extraction conditional on human-selected boxes**.
They do not measure automatic table detection or complete tables. Snippet hits
use the existing normalized text containment metric; printed cell exact match
uses one-to-one geometry matches and normalized text equality. Numeric precision
and recall compare exact decimal values, with precision restricted to predictions
in labelled numeric boxes. Strict association recall also requires the labelled
unit, row/column headers and any required year. Overall scores sum counts over
scored pages; unsupported denominators are null, not 100%.

The PDF reader cannot score the two native HTML control pages. A scan with no
text layer records misses when parsing completes. Every assigned page appears
as scored or unscorable with a reason. Human metric descriptions remain in JSON,
but metric-name extraction is explicitly unscorable because this reader has no
metric-name field. Do not substitute translated headers or infer agreement.
The four problem notes remain verbatim error-analysis rows requiring
adjudication; potentially non-table numbers remain in the original labels.

Targeted tests: `python -m pytest tests/engine/ED/test_a1_score.py -q`.

The measured before/after counts, exclusions, original annotation caveats and
commands for both code versions are in
[`docs/defense/parsing-score.md`](../../../../docs/defense/parsing-score.md).
