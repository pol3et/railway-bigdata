# Document parsing and publication (lane E)

`DocumentParser.parse_structure(artifact_sha, hints, policy)` and
`DocumentPublisher.publish_document(draft, images, normalized_tables, reading_context)`
implement C's frozen internal ports. Dependencies are bound on construction, not
added to their wire requests. `ParseService` composes them under J's publication
fence. There is no E migration: T's canonical writer owns publication.

The complete `doc-model/1` JSON retains ordered blocks, heading parents/paths,
Unicode character spans, language shares, page signals, raw text, figure/caption
blocks, table grids, flags, rights and unavailable fields. A block is
`text_layer_verified` only when its NFC quote occurs once in pdfplumber's page
text, comparing runs of whitespace as one space, and its words lie inside the
cited regions. Numbers are never repaired. Publication repeats this comparison;
whitespace-only matches retain a region locator rather than raw text offsets.
Docling supplies structure with OCR and remote services disabled. Its PDFium
backend reports displayed-CropBox coordinates; E adapts reader conventions to
D's single conversion function. A failed page contributes metadata, not partial
passages. Missing structural weights give an explicit R1/needs-review fallback;
scans without Q remain needs-review/text-unavailable. Future rungs never call a
hosted model.

Q owns `normalize_tables` and `read_scan_page`. E preserves raw structural cells
and consumes their frozen results, including OCR confidence and word artifacts.
To enable Q's scan port, supply `ocr_config` (the frozen engine/version/languages/
dpi object) in public configuration. It is never called on text-layer pages.
Normalized table cells must equal the flattened cells/counts. Q's table selectors
use the draft reading ID and either the table's UUID or
`stable_id(draft.parse.parse_run_id, 'table', table.table_id)`; E remaps the reading
and table IDs at publication. Multi-page cells require an unambiguous selector.
Text/header cells remain in the lossless JSON; only canonical numeric/missing
cells enter DB's value-or-reason table.

Publication uses caller-owned transactions and stores its exact ParseResult in
reading counters for idempotent replay. It copies D's registered image hashes,
preserves source capture time, deduplicates evidence, and publishes the reading,
page/passages/tables/evidence together through `core.publish_reading`. No caller
commit is performed. Under J's fence, **R storage registration must use the same
connection**: a second connection blocks on the run-row foreign key. Files can
precede commit; R's orphan reconciliation handles abandoned files. F embedding
and N claim continuations are enqueued in that same fenced transaction. Claim
batches contain at most ten passages. E makes zero remote/model-ledger calls.

## Deployment boundary

P currently dispatches components as:

```sh
python -m railway_engine component documents.parse --manifest output/checkpoint/documents.json --wait 30
# Equivalent component entry point:
python -m railway_engine.documents.parse --manifest output/checkpoint/documents.json
```

The input is `{"documents": [<closed DocumentHandoff>, ...]}`. The CLI queues J
jobs; an existing worker executes them. It neither fetches documents nor starts
workers. `--wait` reports the actual queued/running/terminal state.

Supply `RAIL_RAW_ROOT`, `RAIL_DATABASE_URL` (storage access),
`RAIL_ADMIN_RO_DATABASE_URL` (explicit read-only metadata),
`RAIL_JOB_DATABASE_URL` (CLI), and `RAIL_PARSE_CONFIG` (public JSON path).
The public JSON has exactly these keys, plus optional `ocr_config`:

- `policy`: C's mode/max_rung/vision_token_budget/deadline_s object.
- `embedding`: actual `embedding_model`, pinned `model_revision`, `keyword_engine`.
- `claims`: actual gateway role model setting `model` and pinned `prompt_version`.
- `publisher_family`: Q's publisher-specific symbol family.
- `docling_artifacts_path`: P-provisioned, verified offline model directory.
- `output_dir`: documented small-output directory such as `output/checkpoint/parse`.

Use `register_processors(jobs, config)` with the same public config before
submission. A worker refuses configuration drift from the registered job identity.
The canonical `processors.json` conforms to C. Its adapter resolves local schema
URIs and translates backoff/test-reference fields to J's current registry format.
The C event-field enum and ParseResult have no common metadata keys, so the
manifest declares no extra event fields; counts remain in the durable run result.
Queues are `documents` (P's existing document queue) and `documents-express`
(on-request; composition must start this worker queue). J enforces the shared
one-heavy-operation limit. Identities include the config digest, page selection,
language/type hints and rights; no second result is published for the same identity.

Deployment must provision a worker login with both job_runner and doc_writer
capabilities. E switches to doc_writer only within canonical publication and
restores the preceding role before J completes the run. **Merged S/R currently
lack raw storage grants for doc_writer/job_runner**, as D's report also records.
E changes no grants; bootstrap integration tests are not proof of a fully deployed
runtime. F/N registration and Q's implementation are downstream integration work.
P must package the component JSON and canonical `contracts/` files, and include
`pypdf==7.1.0` and `lingua-language-detector==2.2.0` in the document-worker runtime.
Their existing development/legacy pins were used here; E does not edit P's lock.
Other document dependencies use P's pins: Docling 2.150.1, pdfplumber 0.11.10,
pypdfium2 5.15.2. Local inference uses a bounded child process with network denied,
wall/CPU limits and a Linux address-space limit; deployment container memory caps
remain P-owned. No weights are downloaded by this component.

Workers write `parse-measurements/1` manifests after successful publication:
source hash/URL, reader versions, characters, up to twenty exact quote/box-match
samples with counts, elapsed seconds, failed/unreadable counts and ParseResult.
These are samples from the actual parse, never an all-document accuracy claim.

## Verification

```sh
uv sync --python 3.12.15 --frozen
uv pip install --python .venv/bin/python 'pdfplumber==0.11.10' 'pypdfium2==5.15.2' 'lingua-language-detector==2.2.0' 'docling==2.150.1'
RAIL_TEST_POSTGRES_PORT=55445 docker compose --env-file /dev/null -p eng-e -f infra/containers/compose.test.yaml up -d --wait
./scripts/check E -q -p no:cacheprovider --basetemp=<home>/.cache/agents/pytest/eng-e
RAIL_TEST_POSTGRES_PORT=55445 docker compose --env-file /dev/null -p eng-e -f infra/containers/compose.test.yaml down -v
```

Tests apply real C/P/DA/DB/DC/T/S/R/J migrations via the manifest helper. Publication
uses real D rendering and R storage under a temporary T9 directory, removed after
each test. Unit parsing uses synthetic layout exports and a byte-source fixture;
these are not substitutes for provider acceptance. Tests also execute the installed
Docling text backend, including a rotated nonzero CropBox, without model weights.
Full trained-layout inference and live-corpus accuracy are not claimed. Source:
[Docling offline configuration](https://docling-project.github.io/docling/usage/advanced_options/)
(Ref lacked credits; official documentation was read through the fallback provider).
