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

# Native parsing and electrification — latest status, 17 November 2026

## Latest executed Linux checkpoint

**Statistics: 135 passed. Native/PDF publication: E 203 passed. Capture/storage:
R 75 passed.** All eleven native fixtures used actual bounded Linux reading and
real PostgreSQL publication; quotation replay, retries and rollback passed. The
captured DOCX job also passed. Parser-container peaks: 355.79 MiB for A and a
1,264.07 MiB lifetime high-water mark for E/R, excluding the VM/build/database.
Both isolated database runs stopped cleanly. Sealed receipts each matched their
built-image hashes (1,206 for A; 1,208 for E/R).

Fixed the initial empty-page refusal with a new **native-publication** wire
contract and narrow publisher validation hook. The PDF port and doc-model remain
unchanged. Generated bindings were refreshed with the owner tool. Local contract
and publication check: 92 passed. Original Linux failures are preserved.

The Eurostat profile has passed its isolated DB/import/source-window checks;
catalogue acceptance and production scheduling remain held. Native routes remain
default-off pending final N/F/touched-scope, numeric-serving and viewer acceptance.

Legacy conversion is now installed locally behind its default-off gate. Three
real round trips, five prototype safeguards and three prototype DB checks pass;
148 current local engine checks pass. Installed queued-path Linux acceptance is
pending, as are fallback publication and final related gates. Existing failed
reports are retained. [Legacy status](LEGACY_PARSER_STATUS.md). One final PR
follows all handoff tasks.

Receipts: output/evidence/electrification-profile-2026-11-17/linux/verification.json;
output/evidence/native-formats-2026-11-17/linux-second/verification.json.

The detailed checkpoint below is historical where it says these checks are pending.

---

# Native parsing and electrification — 17 November 2026

Status: implementation in progress on integration **63d382d**. Native routing is
**disabled by default**; no PR has been opened. This folder is an archive-derived
working copy, not a Git checkout. The user requests one PR after all tasks.

Eleven retained synthetic fixtures cover DOCX, XLSX, PPTX, ODT, ODS, ODP,
HTML/XHTML, Markdown, CSV and EPUB. Explicit model-free Docling backends,
MIME/package admission, bounded archive/XML checks and original text replay work
locally. No page or geometry is invented. Source maps retain package members,
elements, code-point spans, exact quote/context, typed spreadsheet caches and
unevaluated formulas. Markdown uses lossless source syntax, not rendered fidelity.

Word/PowerPoint/OpenDocument/HTML and literal Markdown table grids now retain
original cells, explicit headers and supported spans. Compound cells replay an
explicit paragraph join; they do not acquire a fabricated office selector or
numeric value. Nested tables, unqualified vertical/covered merges, repeated ODF
table rows and complex Markdown syntax refuse or remain source prose. Spreadsheet
and CSV cells retain their native addresses. Q's existing decimal/symbol policy
can normalize verified native cells, associating headers from the original source.
Unknown locale/unit/year or missing grounding keeps numeric strength weak.

The native publisher recomputes normalization, checks text/grid/rights bindings,
retains source-map/projection attachments in input manifests, and prepares
canonical unpaginated tables/cells. Passage evidence certifies original text;
numeric qualification remains a separate check. Current database serving still
requires accepted PDF pages for verified numbers; native numeric eligibility is
not enabled or claimed. The source viewer also needs native inspection acceptance.

Native dispatch reuses **doc.parse@1 / doc.parse_on_request@1**, as saved news does.
The installed acquisition manifest permits those continuations; a separate native
pair would require a coordinated acquisition version change. No installed job
manifest was modified. Trusted RAIL_NATIVE_FORMATS_ENABLED=1 is the deployment
gate; leave it unset until acceptance. Only PDFs schedule page images. Existing
HTML capture continues through WARC/news; raw HTML/XHTML imports can use the native
reader. New reading recipes retain native code/backend identity. PDF/news payloads
and source policies are preserved.

The Linux child limits CPU/address space/output/time and uses a minimal offline
environment. Local boundary tests are simulated on Windows. Eleven real Linux/DB
tests now cover bounded reading, publication, replay, retry and transaction rollback;
they are collected but not executed. A real R capture -> J job -> native publication
test is staged as well. Actual resource/isolation/role/search acceptance is pending.

Executed local checks: **208 parser/routing/table checks** (one actual external
Docker/Tesseract test explicitly deselected), **64 contract checks**, and **99
statistics unit checks**. C initially detected stale generated digest headers after
the hand-maintained ownership entry; contracts/generate.py regenerated them and C
then passed. No wire schema or applied migration was edited. No embedding weights,
Docker/WSL services or paid calls were started by this agent for these checks.

Task 3: the user selected Eurostat **rail_if_line_tr** first. The manual CSV profile,
recipe, proposed catalogue and independently authored saved-capture oracle contain
**210 annual HU/AT records, 1990–2024**, across total/electrified/non-electrified line
lengths. Twenty-one AT records retain Eurostat's `i` imputation flag and definition;
the generic publisher-flags/2 protocol transports it as estimated_publisher without
weakening frozen v1 policies. These are stocks, not annual construction; exact annual
reference-day methodology remains under review. Printed KM and base scale 1000 are
explicit. No DB import, live schedule or catalogue acceptance is claimed. Details:
[profile and precise sources](../config/statistics/rail_if_line_tr/README.md).

Next required gates: the prepared statistics-only database check; current-base
Linux/DB native/news/PDF and touched-scope checks; native numeric/viewer qualification;
isolated legacy DOC/XLS/PPT conversion with real fixtures and both artifact hashes.
LibreOffice is absent here and no qualifying converter image has been built. Its
configuration was researched, not implemented or declared safe. Full handoff work
and the one final combined PR remain unfinished.

Current receipt: output/evidence/native-formats-2026-11-17/current-checkpoint.json.
Original 34b4387 Task 1 Linux receipts and the old 207-pass checkpoint are preserved
as historical evidence. Both immutable study snapshots were rechecked unchanged.
