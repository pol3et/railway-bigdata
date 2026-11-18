# Parser handoff — reconciled checkout, 18 November 2026

Implementation is on `codex/parser-handoff`, based on genuine integration commit
`defc84e88d005f6dfaa50e0b33a0afd0be2558fb`. The archive implementation and original
study snapshots remain intact. The single combined PR is pending final checks.

## Implemented

- WARC news uses the existing reader/publisher through a closed ParseResult
  adapter. PDF keeps its reader and page-image path. Browser fetch v2 retains its
  zero-vision policy and empty parser continuation graph for news and native files.
- Eleven native formats use bounded readers, original-member Unicode offsets,
  exact quotation replay and unpaginated publication. Native and legacy intake
  stay off by default. Search uses retained source-mapped projections.
- DOC/XLS/PPT conversion is an explicit isolated operator action. Jobs consume
  retained packets; they never start Docker or LibreOffice. Native-reader failure
  is required and recorded before PDF fallback. Both artifact hashes are retained.
  Converted passages remain weak transcriptions and converted numbers stay held.
- The generic Eurostat `rail_if_line_tr` profile covers 210 annual HU/AT network
  stocks, 1990–2024, with explicit units and 21 Austrian imputation flags. The
  catalogue is proposed only; no production import or schedule was enabled.

Upstream claim source-page metadata, exact PDF quotation checks, v2 policy,
independent PDF geometry oracles and default OCR-helper lifecycle are preserved.
Applied migrations, installed processor manifests and `doc-model/1` are unchanged.
Current bindings were regenerated from canonical contracts. Every upstream locked
package entry keeps its version/source; only `odfdo==3.27.3` was added.

## Latest Linux checkpoint and correction

The first current-checkout run completed with **1,051 passed, four JS setup errors**,
three model checks deselected and one retained-T9-only skip. Its test database
stopped. [Original receipt](../output/evidence/reconciliation-2026-11-18/linux-first/verification.json).
This is not an all-green run; full F did not start.

Eleven existing transitive tool contracts had Windows-preparation line-ending
changes, invalidating two published skill pins. Their original committed bytes
are restored and protected; published pins remain unchanged. All 12 skill bundles
validate. A new regression first failed, then **109 related local checks passed**.
[Byte restoration](../output/evidence/reconciliation-2026-11-18/contract-byte-restoration.json),
[successful checks](../output/evidence/reconciliation-2026-11-18/pinned-registry-fixed-second.txt).
Retry E/JS/C and full F with `scripts/check-handoff-retry.cmd`. No parser runtime
or schema semantics changed. The unaffected passing scopes will retain their
original receipts, with explicit proof of the formatting-only input differences.

## Executed on this checkout

- **375 local checks passed; four real Linux-child checks skipped on Windows.**
- **71 contract/source-metadata checks passed**, including generated Python and
  TypeScript bindings and frozen migration/source-byte verification.
- Tests first: four v2 graph regressions failed before the merge fix, then passed.
  Initial source-intake failures and intermediate environment failures are retained.

Evidence: [local results](../output/evidence/reconciliation-2026-11-18/local-final.txt),
[contracts](../output/evidence/reconciliation-2026-11-18/contracts-second.txt),
[v2 failures](../output/evidence/reconciliation-2026-11-18/v2-graph-red.txt),
[v2 correction](../output/evidence/reconciliation-2026-11-18/v2-graph-fixed.txt),
[lock comparison](../output/evidence/reconciliation-2026-11-18/locked-dependencies.json).
The contract run is a separate check, not added to the 375 as a unique-test total.

## Historical executed qualification

The archive implementation passed 804 affected-scope checks across two images,
including real native/PDF children, publication transactions and pinned Hungarian
OCR. Its maximum measured parser memory was 1,283.14 MiB inside a 2 GiB cap; test
databases stopped. These receipts qualify their recorded hashes, not this newer
checkout automatically. Three real embedding checks were excluded there.

Three actual isolated legacy PDF exports passed exact PDF-span replay and an
independent multilingual text oracle. The test deliberately injected native-reader
failure; it is not a naturally failing publisher corpus. Five isolation controls
passed, including an owned positive macro marker and blocked-macro control.
Stored text/offsets were never repaired; only the reference comparison tolerates
layout whitespace. Earlier failed runs remain preserved and are not relabelled.

Retained immutable receipts: [scopes](../output/evidence/legacy-integration-2026-11-18/linux-fallback-first/verification.json),
[OCR retry](../output/evidence/legacy-integration-2026-11-18/linux-fallback-ocr/verification.json),
[converter controls](../output/evidence/legacy-integration-2026-11-18/installed-converter-final/verification.json).

## Remaining gates

- Run affected Linux/PostgreSQL scopes on this reconciled checkout, then full F
  against the existing verified offline cache. Docker access is denied to this
  agent process; a normal desktop launcher is prepared. Normal parser/DB limits
  are 2 GiB/512 MiB; the separate embedding phase allows 6 GiB/512 MiB. Checks run
  sequentially and stop their test database. No model downloads/provider calls.
- Native numeric serving and visual inspection need their owners' support for
  unpaginated evidence. Keep numbers held and gates off until separately qualified.
  Production catalogue acceptance remains the lead's audited action.
- Open one combined PR into `engine/integration` after applicable checks pass.
  No push, PR, merge, production service or deployment has occurred.
