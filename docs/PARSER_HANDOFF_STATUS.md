> Historical implementation notes. The reconciled checkout and current acceptance
> state are recorded in [PARSER_HANDOFF_CURRENT_STATUS.md](PARSER_HANDOFF_CURRENT_STATUS.md).

> Current consolidated status: [PARSER_HANDOFF_CURRENT_STATUS.md](PARSER_HANDOFF_CURRENT_STATUS.md). Actual installed PDF replay and all five safeguards pass; upstream checkout/reconciliation and current full-F remain pending. Historical checkpoints below are preserved.

> **Latest 18 November:** the real local OCR retry passes Q41/C64, all
> 398 production sources match the earlier installed run, and the DB stopped.
> Source hashes/peak: 1,430 matched / 944.14 MiB. PDF exports exist, but two replay
> harness failures are retained; per-format content diagnostics/reuse are pending
> desktop execution. Twenty-two local harness/setup checks pass. No full handoff,
> current full-F or PR acceptance. OCR receipt: `output/evidence/legacy-integration-2026-11-18/linux-fallback-ocr/`.

> **18 November installed fallback checkpoint:** E358/N56/light-F31/R75/C64/
> J46/JS25/Q40/TF65/K43 passed; Q has one OCR environment failure, TF one retained-
> data skip, F three model tests deselected. 1,404 hashes matched, DB stopped,
> parser peak 1,283.14 MiB. Actual PDF child/publication/queue cases now pass.
> The explicit local-OCR test setup has 16 local launcher checks; Q/C and the
> unreached converter/security phases are being retried. No full acceptance or PR.
> Receipt: `output/evidence/legacy-integration-2026-11-18/linux-fallback-first/`.

> **18 November latest local state:** retained PDF fallback and v2 native-reader
> failure packets are installed behind the off-by-default gate. 212 local checks
> pass; four Linux-only checks skipped. Current Linux/DB/converter qualification
> is requested, not yet verified. The sealed 437-pass checkpoint below predates
> the binary guards and PDF fallback. Browser access works at fc60e39, but the
> working copy is still the 63d382d archive base; no current checkout or PR.
> See [fallback research](../.planning/coursework/research/bigdata/legacy-pdf-fallback-2026-11-18.md).

> **18 November installed Linux checkpoint:** E 286, N 56, light F 31 and
> contracts 64 pass; three real model checks excluded. 1,383 image hashes match;
> DB stopped, parser peak 1,277.61 MiB. Legacy queued intake/reader/publication,
> rollback/retry and expanded native lexical reads pass. Later BIFF/PPT guards
> have 68 related local checks but await their DB rerun; PDF fallback remains
> separate and unqualified. All tasks precede one PR. Receipt:
> `output/evidence/legacy-integration-2026-11-18/linux-first/verification.json`.

> Latest verified Linux checks (17 November): **A 135, E 203, R 75 passed**.
> Native publication now has its own closed zero-page contract; the PDF contract
> remains unchanged. Three real legacy Office round trips pass in a separate
> prototype; integration/database and final safeguards acceptance remain pending.
> All tasks and final checks precede one PR. [Current status](NATIVE_PARSER_STATUS.md).

> Current checkpoint (17 November, 63d382d): 208 local parser/routing/table,
> 99 statistics and 64 contract checks pass. One external OCR test is deselected;
> native/database/current full acceptance remains pending. Eurostat electrification
> profile/oracle/proposal is ready for its isolated DB check. Native routing remains
> off; legacy conversion remains unfinished. [Status](NATIVE_PARSER_STATUS.md).

# Parser handoff — Task 1 verified, 17 November 2026

Delivery update: the user requests **one final combined PR after all handoff tasks**.
Earlier separate-PR recommendations are superseded. Checkpoints and future commits
remain logically separated; conversion isolation and all technical gates still apply.

Later tooling update: the default check launcher is now light; use `--full` or
`scripts/check-parsers-full.cmd` for complete model validation. New limits and
validation are documented in [PARSER_CHECK_RESOURCES.md](PARSER_CHECK_RESOURCES.md).
The 271-pass receipts below are preserved historical runtime acceptance; the
tighter test budgets have not yet been exercised in Linux.

Task 1 is implemented and passes its required scopes. The review patch is ready;
a GitHub PR has not been opened. Tasks 2 (native formats), legacy conversion and
3 (dataset profiles) remain pending. Task 3 requires the generic decoder and the
lead's dataset priorities.

Base: `engine/integration` archive at
`34b43876ce84d32a23a553acf1c6c6a5da7f3b00`. This isolated source copy is not a
Git checkout: the agent cannot access the Windows Git credential store, and a
17 November GitHub connector retry returns 404 for this private repository. Apply
the prepared patch on a genuine `codex/` branch based on integration before the
PR. No fabricated upstream ancestry, push or merge was made.

## Verified checks

| Scope | Passed | What it covers |
| --- | ---: | --- |
| E | 49 | PDF parsing/publication and WARC dispatch/job boundary |
| N | 55 | News parsing, publication, claims, cached retries and rollback |
| F | 34 | Search/indexing, including the real pinned local BGE-M3 |
| R | 71 | Storage/capture and actual HTML capture through the queued news job |
| Contracts | 62 | Closed schemas, generated bindings and TypeScript compilation |
| Total | 271 | Synthetic conformance inputs; real PostgreSQL and local embeddings |

The full Linux run passed E/F/R/contracts. Its two remaining N retry failures
were fixed with explicit Gateway response reuse, then all 55 N tests passed in a
focused rerun. The change also has a saved failing unit regression before its fix.
The final N report matches all 92 recorded source/test files in this workspace.
Exact commands, counts, source hashes and log digests are in
`output/evidence/parser-handoff/task1/verification.json`.

This is parser/job conformance evidence. It is not a human golden set, live corpus
accuracy, a completed news-answer journey or production/T9 readiness evidence.
There were no paid provider calls or live news/statistics collection.

## Implementation

- Existing `doc.parse@1` / `doc.parse_on_request@1` dispatch WARC before PDF
  services are constructed. HTTP HTML/XHTML is already wrapped as WARC by capture.
  Direct native HTML and other file formats belong to Task 2.
- `NewsParser` prepares the verified article once outside J's publication fence.
  `NewsPublisher` reuses it, preserves exact original HTML locators and publishes
  a `news_article` with passages through T's canonical SQL API.
- The complete closed `ParseResult` is persisted during initial publication.
  Replays return that exact result. JSON telemetry uses the same T JSON API as
  E; canonical numeric validation is preserved. No statistics numbers are rewritten.
- Canonical publication, job completion and bounded search/claim continuations
  share J's fence. Claim batches contain at most ten non-generated blocks with
  the original input digest and published reading ID. Claim roles remain subject
  to the existing qualification/budget gate.
- Claims explicitly request G's saved-response reuse, so repeated extraction or
  a failed publication does not make another paid request for identical input.
- HTML has `pages=[]`, no invented geometry and no page-image job. Page selection
  is refused for HTML; PDF keeps its current reader/render/publication path.
- The two reviewed press seeds declare `source_kind: news`; generic registration
  respects that configuration without URL-specific code or changes to old rows.

Installed processor manifests, shared/generated contracts, migration history and
frozen dependencies are unchanged. Two test prerequisites were corrected:
N now uses the integrated migration manifest (its old subset lacked G's current
reconciliation functions), and the unembedded-Helvetica PDF fixture allows 0.1 pt
for platform glyph-metric variation (Linux differed by about 0.05 pt). Page size,
rotation/crop anchors, source text and normalized-coordinate checks remain. No
PDF parsing/geometry code or PDF fixture was changed.

`raw.source` is append-only. Existing incorrectly typed press sources need a
reviewed new source identity and recapture. Neither old sources nor capture rights
are updated; incompatible rights still fail closed.

## Reproduction and environment

Windows full acceptance: run `scripts/check-parsers-full.cmd`. The project Python launcher retains
errors and keeps the window open without changing PowerShell's execution policy.
Full mode automatically finds the verified test-only cache in
`../parser-model-assets`; alternatively pass `--model-cache PATH`.

Focused news check: `scripts/check-news.cmd`, or:

```powershell
.\.venv\Scripts\python.exe scripts/launch_parser_checks.py --scope N
```

Full Linux commands executed inside the isolated image:

```sh
./scripts/check E -q
./scripts/check N -q
./scripts/check F -q
./scripts/check R -q
./scripts/check-contracts -q
```

The runner invokes the equivalent Python entry points. It uses frozen Python
3.12.15/document dependencies, the repository's pinned Linux base images and
TypeScript 5.9.3. The BGE-M3 cache is the exact pinned public revision
`5617a9f61b028005a4858fdac845db406aefb181`, checked against file sizes/LFS hashes
and inventoried with actual SHA-256 values. It is mounted read-only; no Docling
weights or complete production model-cache readiness are claimed.

The user's desktop session launched Docker successfully; agent Docker access
remains denied. Tests use an internal network with isolated PostgreSQL, no host
ports, production services or credentials, and an explicitly labelled disposable
synthetic raw store. Storage mount guards remain enabled. The launcher stops only
its `rail-parser-tests` database, preserving logs/volume; it never sets
`RAIL_TEST_POSTGRES_PORT` or touches `rail-shared`.

## Evidence and next work

All evidence is under `output/evidence/parser-handoff/task1/`:

- `red*.txt`: failing tests before fixes; `linux-first/` and `linux-second/` retain
  the initial integration failures, including numeric telemetry and cached retries.
- `linux-second/`: successful E/F/R/contracts run and its source hashes.
- `linux/N.txt`, `linux/results-N.json`: successful final N rerun and source hashes.
- `verification.json`: combined acceptance receipts with exact counts/digests.
- `embedding.txt`, `model-assets.json`: local embedding checks and real asset inventory.
- Earlier Windows setup errors remain recorded; they are superseded by Linux results.

Next: implement native formats and isolated LibreOffice conversion, then dataset
profiles after the generic decoder and priorities are available. Keep each change
group separately testable and prepare one final PR into `engine/integration` only
after all handoff tasks and checks are complete. Git access must be resolved before
publication, but does not block independent local implementation. The lead reviews
and merges the final PR. No additional formats/datasets are enabled by Task 1.
