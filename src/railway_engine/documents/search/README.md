# Search and passage reads (lane F)

`SearchService.index_reading(reading_id, config)` implements the frozen port:
`config={embedding_model, model_revision, keyword_engine}` and
`{chunks, embeddings, failures, keyword_engine}`. It only appends representations
through T's `doc.append_search`; it never changes readings, facts or clocks.
The caller owns the transaction. Autocommit publication requires an explicit
transaction. All revisions for a reading share one advisory transaction lock.
Deterministic chunk IDs, input hashes and revision-specific vector keys make
retries harmless. A changed chunk implementation requires a new text reading;
it cannot rewrite existing immutable chunk rows.

Chunks contain consecutive passages under one heading path and language. The
versioned token sizing heuristic counts words/punctuation, targeting at most
450 tokens; indivisible prose blocks may be longer. Small tables remain whole;
tables over 60 rows use row groups, repeating titles and row/column labels.
Numbers remain the publisher's stored text. Every chunk links every contributing
passage with code-point offsets into `search_text`. Heading prefixes, figure
captions, generated-description markers and citation IDs survive. Page furniture
and link-only/metadata-only text do not enter the index. Generated descriptions
are searchable but never returned as quotations.

`LocalEmbedder(RAIL_MODEL_CACHE_ROOT)` verifies the existing external inventory
and every BGE-M3 file hash, then lazily loads sentence-transformers 6.3.0 on CPU
with `local_files_only=True` and `trust_remote_code=False`. The sole production
model is `BAAI/bge-m3`, revision
`5617a9f61b028005a4858fdac845db406aefb181`, dimension 1024. No download, translation,
reranker, hosted model or billing-ledger entry is involved. The tokenizer checks
the model's input limit before inference; it never silently truncates. Invalid
or failed vectors leave keyword-searchable chunks and explicit failure entries.
The job makes one bounded local retry. A persistent failure requires an admin
reindex after repair; no failed vector row consumes the immutable key.

## Read service

Construct `SearchService(metadata_connection, embedder=embedder,
evidence_connection=evidence_connection, guard=guard)` with explicitly provided
connections. The metadata connection is `admin_ro`, consistent with E's internal
service metadata reads. The evidence connection has `rail_document_reader` and,
for project queries, `rail_record_reader` capabilities. S's current primary
reading selector and accepted assertion view determine eligibility. Metadata
queries bind all user values and never accept SQL identifiers from callers.
The service does not open connections or widen grants implicitly.

`search_passages(query, document_id=None, project_id=None, language=None,
doc_type=None, date_from=None, date_to=None, limit=20, cursor=None, as_of=None)`
returns C's closed `SearchResult`. Non-null public as-of and paging are explicitly
refused: TE/S own stored-result paging. Language, document, issue-date, retention
and display filters apply before ranking. Project scope requires a currently
accepted `about` assertion from a citable claim in that document; unreviewed and
reversed links do not qualify. H's public intake for passage-about links is
deferred; the integration test uses a synthetic persisted human decision with
the real status/view functions, not a substitute view. General entity-document
aliases are not guessed.

A frozen task can browse an explicit stored PDF page with `page=N`, an empty
`query`, a verified `document_id` and null filters. Results retain source order
and the same passage limit. This mode needs no keyword guess or search index;
each returned identity must still pass `docs_read` before quotation. A page
outside the frozen document cannot authorize a passage or a citation.

The frozen tool taxonomy differs from DB's stored document taxonomy.
`audit_report`, `news` (stored `news_article`), `procurement_notice` and `other`
(stored `transcription`) are supported. `annual_report`, `plan` and
`announcement` return `DOCUMENT_TYPE_UNAVAILABLE`, since stored `report` and
`web_page` cannot distinguish those labels. No shared schema was changed.
An empty project's `fetch_candidates` is currently empty: TE/R own source-registry
candidate selection, rather than F inventing URLs or source relationships.

`retrieval_lists(query, **filters)` returns keyword/vector/merged **chunk IDs**,
declared keyword engine, documents considered and query-embedding failures.
`passage_ids(chunk_ids)` expands the ordered, deduplicated passage IDs. ED/TE can
inspect these diagnostics before projecting the closed wire response. Search
uses DA's persisted extension probe: the checkpoint engine is `builtin`, with
language-specific `websearch_to_tsquery`/length-normalized `ts_rank_cd` plus the
simple unaccented identifier index. The qualified BM25 branch names DB's partial
indexes explicitly; it is not claimed tested on this image. RRF uses constant
60, top 50 per leg, deterministic ID tie-breaks, and at most 20 returned passages.
Vectors are always filtered by exact model, revision, dimension and ready state.

Frozen task searches also normalize query terms with each chunk's language and
combine their prefixes with OR (for example, an acronym also finds its plural). Extra question context therefore does not require every
word to occur in the same chunk. Document, language, retention, project, clock
and manifest filters still apply before retrieval. Within the retrieved chunks,
passages are ranked by distinct query-term coverage before the preview limit.
At equal positive scores, the first hit from each page precedes further hits
from that page, with earlier pages first within each round. Repeated contents
entries therefore cannot fill every preview slot. A matching line retains its following frozen
line on the same page, including across chunk/language boundaries, so a separate
label/value remains readable.
Each line keeps its own passage identity, exact text and quotation checks. Search
hits are candidates; the model must read and select evidence for the answer.

`FusionGuard.from_measurements(keyword_engine=..., vector_found=...,
merged_found=..., total=...)` restricts the built-in leg to the simple identifier
index when measured merged recall is worse. ED/composition supply the measured
counts; no golden recall has been invented or measured here. With no measurement
the language leg remains enabled.

`read_passage(passage_id, offset=0, max_chars=1500)` returns C's closed
`DocumentRead`, exact Unicode code-point windows and next offsets, source strength,
display, evidence ID and the original selector plus page size/boxes. Page mode is
not implemented. Offset beyond the passage is refused; offset at its end returns
an empty terminal window. Link-only and generated text return `TEXT_UNAVAILABLE`.
R's registered removed-source state returns `DOCUMENT_NOT_STORED` and excludes
search hits. The physical-byte viewer still uses R's hash-checking open operation.
`projection.verification` derives the legacy marker only for verified strength
on an accepted page; C's closed read schema has no extra verification field.
Source URLs/page-image access remain in the evidence resolver keyed by evidence ID.

## Deployment and CLI

No F migration is reserved. `indexes.install_indexes` is an explicit,
idempotent deployment operation under `data_owner`, creating three partial
language GIN indexes, the simple unaccented passage GIN index and a partial HNSW
index for the pinned vector revision. DB's general GIN index remains available.

```sh
python -m railway_engine component documents.search install-indexes
python -m railway_engine component documents.search index --manifest output/checkpoint/documents.json
```

The first command uses `RAIL_MIGRATOR_DATABASE_URL`. Register
`jobs.processor_manifests()` through J during deployment (C/J's manifest encoding
differences are adapted locally). The second command uses `RAIL_JOB_DATABASE_URL`
and enqueues `doc.embed@1` on P's `embeddings` queue. It accepts an object with
`documents: [<frozen doc.embed payload>, ...]` and a trusted `context` containing
JobContext fields. `--wait SECONDS` optionally includes J's durable results.
E already emits this exact payload in its text-ready continuation. The plan's
older `documents index` spelling is expressed through P's existing component
loader; no central dispatcher was edited.

The worker uses `RAIL_MODEL_CACHE_ROOT`, `RAIL_ADMIN_RO_DATABASE_URL` and J's
publication connection. Deployment must provision that worker connection with
both job-runner and doc-writer capabilities, as E/Q already require. Successful
results and chunks/vectors commit within J's lease fence. Failed/cancelled/killed
publication commits none. Partial embedding failures are in result counters;
they are not canonical records (`record_count=0`).

**Outstanding integration provisioning:** S at `8ed8cca` does not grant
`USAGE ON SCHEMA public TO admin_ro`, which is required to resolve pgvector's
type/operators. F's role test first reproduced this denial; it then uses this
single explicit test-deployment grant and tests the actual read-only role and
doc_writer. S/integration must supply the durable grant; F changes no provider
migration. A search service also needs the reader capability connection above.
Package the component's processor JSON and C schemas. P's documents extra lacks
E's `lingua-language-detector==2.2.0`; tests installed that existing repository pin
locally without changing P's manifest. No E/Q fixture was edited.

## Verification and limits

The F and N fixture directories are under `RAIL_DATA_ROOT` (default
`~/railway-data`), which must already contain `README.md`. The F model tests
require a provisioned offline cache with `offline-assets.json` and the pinned
BGE-M3 files. The default is `$RAIL_DATA_ROOT/models/railway-17nov`; set
`RAIL_MODEL_CACHE_ROOT` to use a different directory. Assets are never fetched
during the checks.

```sh
uv sync --python 3.12 --frozen --extra documents
uv pip install --python .venv/bin/python lingua-language-detector==2.2.0
RAIL_TEST_POSTGRES_PORT=55455 docker compose --env-file /dev/null -p eng-f -f infra/containers/compose.test.yaml up -d --wait
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 ./scripts/check F -q -p no:cacheprovider --basetemp=~/.cache/agents/pytest/eng-f
RAIL_TEST_POSTGRES_PORT=55455 docker compose --env-file /dev/null -p eng-f -f infra/containers/compose.test.yaml down --volumes --remove-orphans
```

Tests use real C/P/DA/DB/DC/T/S/G/R/J/H/D/E/Q files. Synthetic PDFs/layout exports
and fixed vectors are named test inputs; final rank and multilingual checks also
run real pinned BGE-M3. Those examples establish conformance, not corpus or held-out
retrieval quality. ED owns gold recall denominators and language measurements.
No real captured document manifest, deployment run or production recall is claimed.

Research: [SentenceTransformer local-only loading and encoding](https://sbert.net/docs/package_reference/sentence_transformer/model.html),
[pgvector revision/dimension partial indexes](https://github.com/pgvector/pgvector#can-i-store-vectors-with-different-dimensions-in-the-same-column),
[pg_textsearch named partial-index queries](https://github.com/timescale/pg_textsearch/blob/main/README.md),
[pinned BGE-M3 model](https://huggingface.co/BAAI/bge-m3/tree/5617a9f61b028005a4858fdac845db406aefb181).
Ref reported insufficient credits; official sources and the local providers were
used. The model assets were already provisioned and were not downloaded again.
