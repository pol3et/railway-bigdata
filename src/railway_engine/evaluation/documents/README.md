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

The headless lane stops for a real reviewer assignment/return and upstream
publication. `freeze`, combined coverage reporting and the real qualification
system driver are deferred until that stop is lifted; no empty or synthetic
return can close the ten-page gate. `selection-candidates.json` is only an
inventory if it names unregistered previews or missing slots. Do not issue it.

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
