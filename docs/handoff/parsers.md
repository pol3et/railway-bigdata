# Parser work: handoff for the coding teammate

You own parsers and source intake. This page gives you three tasks in order, how to run the checks, and the rules every change follows. The first task is small, so you can learn the codebase on it.

## The system in five lines

1. Sources are captured byte-for-byte onto an external raw store. Each capture is named by its SHA-256 and is never changed (`raw.artifact`, `raw.fetch`).
2. A parser turns one capture into a **reading**: a versioned parse. The canonical writer publishes that reading into one canonical form per kind of fact:
   - statistics: `stats.series` and `stats.observation`
   - documents: `doc.document`, `doc.passage`, `doc.doc_table` and `doc.table_cell`
   - entities and facts
3. Every published row points to an **evidence** record (`raw.evidence`). That record says where in the original bytes the row came from: a CSV cell, a PDF page and box, or an HTML element path plus character offsets. The answer UI opens that exact place.
4. Documents are split into passages, then chunks. Chunks are indexed by keyword and by vector for search.
5. The question-answering runtime reads only published, evidence-backed rows. The model never computes numbers; calculation code does.

The design pages explain each layer: overview, system, pipelines, data model, runtime, interface, and agent behaviour. Ask the lead for `railway-prd.zip`. Read `prd2a-pipelines.html` first, then `prd2b-data-model.html`.

## Setup and checks

```sh
uv sync --python 3.12.15 --frozen
./scripts/shared up                                   # one local PostgreSQL for tests
export RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres
./scripts/check --list                                # every test scope
./scripts/check E                                     # one scope (tests/engine/E plus its SQL checks)
./scripts/check-contracts                             # contract and generated-binding checks
```

- Do not set `RAIL_TEST_POSTGRES_PORT`. Use only `RAIL_TEST_DATABASE_URL`.
- Tests never use the network. Use the captured fixtures under `tests/fixtures/`.
- Document tests (E, F, Q) need the locked optional extras, such as Docling and sentence-transformers. Install them from `uv.lock`, never by hand.
- `./scripts/reap-test-dbs --older-than-hours 1` removes leftover test databases.

## Rules for every change

- **Tests first.** Write a failing test, then the fix. Every scope you touch must pass, plus `check-contracts`.
- **Migrations are append-only.** Never edit an applied migration. Add a new file and append it at the tail of the migration manifest.
- **Generated contract files are regenerated, never hand-edited:** `contracts/digest.json`, `src/railway_engine/contracts/generated.py`, `ports.py`, and `web/src/generated/*`. The exception is `contracts/ownership.json`, which is maintained by hand.
- **Evidence must replay.** Every locator you produce must resolve back to the exact quote in the original bytes. Never invent page numbers or geometry for formats that have no pages.
- **Raw bytes stay untouched.** Parsers read captures and never modify them.
- **No per-source `if` branches.** A new source is configuration. Code changes only when a new format or protocol needs them, and that code must stay generic.
- **No secrets** in code, tests or logs.
- **Pull requests go into `engine/integration`.** The lead's orchestrator reviews them, runs every scope and merges. Main is updated from integration after verification.

## Task 1 (start here): route saved news pages to the HTML reader

**Now.** The capture handler (`src/railway_engine/acquisition/gateway/handlers.py`, around lines 161–190) sends both `application/pdf` and `application/warc` captures to `doc.parse@1`. That job's reader handles PDF only: `documents/parse/readers.py` configures just `InputFormat.PDF`. So every captured news page is refused.

The news reader already exists in `src/railway_engine/documents/news/` (read its README):
- `read_warc` extracts text and blocks;
- `NewsParser.parse_structure` returns a complete `doc-model/1`;
- `NewsPublisher.publish` writes it through the canonical writer.

It is tested in scope N, but no job calls it.

**Do.** Add format routing so that WARC/HTML captures are parsed by `NewsParser` and published by `NewsPublisher`. Either `doc.parse@1` dispatches by media type, or a new processor is registered the same way as the others (`processors.json` plus `jobs.py`). Choose one and say why in the PR.
- PDFs keep their current path, including the page-image job.
- Claim extraction may stay held: its model role is not qualified yet.

**Done when:**
- A fixture WARC goes from capture through the job to a published `doc.document` with `doc_type='news_article'`, plus passages whose HTML locators replay to the exact quote.
- Rerunning the job appends nothing.
- The PDF path is unchanged.
- E, N, F and `check-contracts` pass.

## Task 2: read Word, Excel, PowerPoint, OpenDocument, Markdown and EPUB natively

**Now.** Docling, which we already use, reads these formats natively ([supported formats](https://docling-project.github.io/docling/usage/supported_formats/)). Our parse path is PDF-only: `documents/parse/readers.py`, `structure.py`, `service.py`, `publication.py` and `jobs.py`.

**Do.**
- **Formats.** Add explicit format options and backends for DOCX, XLSX, PPTX, ODT, ODS, ODP, HTML/XHTML, Markdown, CSV and EPUB.
  - Admit files by MIME type and file signature.
  - Run page-image jobs only for paginated formats.
  - Keep `doc-model/1` unchanged.
- **Evidence without pages.**
  - Store `pages=[]` and leave page and box empty.
  - Store the package member plus element path, Unicode code-point offsets `[start,end)`, the exact quote with prefix and suffix, and the parser version.
  - For formats that need it, store a deterministic XHTML projection with a source map back to the original member and element. Evidence stays bound to the original bytes. If the mapping cannot be verified, keep the weaker strength label.
  - Office selectors use the existing `office`/`office_paragraph` and `sheet`/`sheet_cell` kinds.
- **Legacy DOC, XLS and PPT.** Convert them in an isolated headless LibreOffice (no network, no macros, time and memory limits), then read them natively. Store the hashes of both the original and the converted file.
- **PDF conversion** is a fallback only when the native reader fails, and the reason is recorded.
- **Unchanged:** rights, display and safety flags, table normalisation, and search indexing. A changed reader produces a new reading version; it never rewrites an old one.

**Done when:**
- There is one small local fixture per enabled format, and each publishes passages whose locators replay.
- Every PDF test still passes.
- `check-contracts` passes.

Split this into two PRs: native formats first, LibreOffice second.

## Task 3 (after the generic statistics decoder lands): add datasets as configuration

The statistics decoder is being made generic: one decoder per format (SDMX, JSON-stat, CSV/XLSX), with one declarative profile per dataset. Frozen output oracles already exist in `tests/fixtures/A/oracles/`. Once it lands, each new dataset is:
- a profile;
- a catalogue proposal (metric, semantics, binding and terms, stored as `proposed` until the lead accepts it);
- an oracle test against its saved capture.

Candidates from the design's use cases:
- network electrification: Eurostat `rail_if_line_tr`
- railway safety: the EU railway agency's Common Safety Indicators
- rail and road investment: OECD/ITF

The lead will confirm the order when this task opens.

## How to hand work back

Open a PR into `engine/integration`. The PR states:
- what changed and why;
- the test you wrote first and its failing output;
- the scopes you ran with their counts;
- anything you chose between alternatives.

Keep commit messages plain. Ask the lead when the design is unclear rather than guessing.
