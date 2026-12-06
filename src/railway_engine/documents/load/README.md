# Retained document answering

`documents.load` imports selected **already retained PDF bytes** through the
registered input-manifest and document-family publishers. It verifies SHA-256 and
size before publication, preserves capture time, records the original fetch ID,
and never presents the import as a new network capture. A repeated identical
import returns the same document and generation. Originals remain immutable.

```
python -m railway_engine component documents.load inventory --config /absolute/config.json
python -m railway_engine component documents.load load --config /absolute/config.json
```

The load operation requires `RAIL_DOCUMENT_LOAD_DATABASE_URL` with operator
publication privileges, and the configured T9 marker/storage paths. The example
configuration is `config/documents/demo.json`; its paths may use `${RAIL_DATA_ROOT}`
(default `~/railway-data`). Do not expose this operator
connection to the browser or evidence reader. Set
`RAIL_POSTGRES_MEMORY_LIMIT=4g` before starting the database for the retained
124-page audit: its generation validation exhausted the default 1 GiB limit in
the stage-2 acceptance run. The 4 GiB run completed.

The loader uses the existing R1 text-layer parser, stored page images and builtin
keyword index. It makes no claim-model or OCR call. `loaded.json` records actual
page/passages counts, failed/text-unavailable pages, input and generation hashes,
and the index's embedding failures. It never labels unreadable content as ready.
Dense indexing remains the existing `documents.search index` operator job, with
pinned offline assets and compatible family dependencies. The evidence service
can reuse a bounded offline query encoder; absent or timed-out embeddings use
the disclosed builtin keyword fallback. No startup model download occurs.

Ask a question mentioning an audit, document, passage or quotation in the normal
question box. A single retained document is selected explicitly by the runtime;
multiple candidates require a report ID. The loop searches, reads an exact
window, creates a passage table, and resolves quote placeholders from server
text. Clicking the quote or its source opens the stored page and passage region.
Saved targets remain attached to their task's frozen generation after reloads
and newer publication. Quoted document numbers are not eligible arithmetic.

`GET /api/evidence/{evidence_id}?run_id=...` adds `documents` to the existing
inspection response. Each item contains a `DocumentTarget` and the existing
`EvidenceResolution`. The page endpoint accepts only the saved target and
`size=view`; hashes, page numbers and policy are checked before bytes are read.
`GET /api/lineage/{passage_id}:{start}:{end}` uses target fields as query
parameters and returns the frozen window, manifest handle, original SHA and
authorized page-image SHAs. These endpoints are private and uncached. Missing
bytes leave the saved quotation and publisher link usable.

`POST /api/fetch` delegates explicit user requests to the existing acquisition
service; it accepts exactly `conversation_id`, `request_id`, `link_id`, `purpose`
(`read_page` or `store_document`), `page_hint` and `reason`. Nullable fields must
be present. It accepts held link IDs, never arbitrary URLs, and checks the
conversation scope and configured browser origin. `GET /api/fetch/{request_id}`
requires `conversation_id`. `RAIL_FETCH_DATABASE_URL` must identify the existing
jobs service and `verify_fetch` must confirm the registered fetch/parse processors; otherwise the request
is explicitly refused. Runner verification, URL controls, quotas and deduplication
remain acquisition-owned. Fetch UI is outside this stored-document slice.

Acceptance driver: `tests/engine/DV/system.py`. Its dedicated stack uses the real
API, Loop, MCP services, PostgreSQL roles, retained audit and Chromium. Only the
model transport is scripted. A passing scripted journey establishes transport
and saved-source behavior, not real-model relevance or qualification.
