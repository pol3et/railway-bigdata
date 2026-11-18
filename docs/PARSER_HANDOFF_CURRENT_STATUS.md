# Parser handoff — verified implementation, 18 November 2026

The implementation is ready for one combined PR into `engine/integration`.
Branch `codex/parser-handoff` is based on genuine integration `defc84e`. The original
archive implementation, study snapshots and demo remain intact. No PR or merge yet.

## Implemented

- Saved WARC news dispatches through the existing news reader/publisher and a
  closed ParseResult adapter. PDF keeps its reader/page-image path. Browser fetch
  v2 keeps zero vision and no enrichment continuations for news/native inputs.
- Eleven native formats have bounded readers, original-member Unicode offsets,
  exact quote replay, unpaginated publication and retained source-mapped search
  projections. No pages, geometry, dates or publisher captures are invented.
- DOC/XLS/PPT conversion is an explicit isolated operator action. Jobs consume
  retained packets and never launch Docker/LibreOffice. Native-reader failure is
  required and recorded before PDF fallback. Both hashes are retained. Converted
  passages remain weak transcriptions; converted numeric cells remain held.
- Generic `publisher-flags/2` and a declarative Eurostat `rail_if_line_tr` profile
  cover 210 annual HU/AT network stocks, 1990–2024, with units and 21 Austrian
  receiving-agency imputation flags. Catalogue entries are proposed only.
- The contract generator explicitly reads UTF-8 and writes UTF-8/LF, preserving
  byte-based published skill pins on Windows. Frozen inputs retain their bytes.

Upstream source-page metadata, exact PDF quotes, independent geometry oracles and
default OCR-helper lifecycle are preserved. Applied migrations, installed processor
manifests and `doc-model/1` are unchanged. Current canonical bindings are generated.
Every upstream locked package entry keeps its version/source; only odfdo 3.27.3
was added. Existing source metadata is never silently rewritten by seeding.

## Executed validation

| Scope | Passing checks |
|---|---:|
| A statistics | 134 |
| E parsers/publication/queue | 386 |
| N news | 57 |
| F full search, including all three real-model cases | 34 |
| R capture/storage | 76 |
| C contracts | 71 |
| J jobs | 46 |
| JS scheduling/fetch offers | 55 |
| Q tables/real pinned Hungarian OCR | 58 |
| TF statistics tools | 65 |
| K catalogue | 78 |

**1,060 passing scope checks across retained runs, not one all-green invocation.**
One TF case explicitly requires retained original T9 data and remains skipped.
The first current-checkout run retained four JS setup errors. Windows generation
had written CRLF into eleven existing LF contracts, invalidating two skill pins.
Original LF bytes were restored; the generator was fixed rather than replacing
published pins. E/JS/C passed on retry, followed by all 34 F tests with existing
verified offline weights. Both retry phases used the same 1,801 recorded inputs.

The successful unaffected scopes are retained with explicit compatibility proof:
sixteen prior input differences are line endings only; the other differences are
checkout attributes, the generator's encoding keywords and two regression tests/
their launcher. AST checks confirm no existing resource assertions were weakened
and no generator behavior changed beyond text encoding. Production runtime/parser
code is unchanged; four generated Python files differ only in line endings.

- [Sealed final receipt and compatibility proof](../output/evidence/reconciliation-2026-11-18/final-linux/verification.json)
- [Original run, including four setup errors](../output/evidence/reconciliation-2026-11-18/linux-first/verification.json)
- [Generator byte regression — failing](../output/evidence/reconciliation-2026-11-18/generator-byte-red.txt)
- [110 related local checks — passing](../output/evidence/reconciliation-2026-11-18/generator-byte-fixed.txt)
- [Normal generator check without Python UTF-8 mode](../output/evidence/reconciliation-2026-11-18/generator-default-locale-check.txt)

Earlier isolated converter qualification passed three actual PDF exports/replays
and five safeguards. All 37 recorded converter/safeguard source inputs still match.
The native-reader failure is deliberately injected in the owned PDF control, not a
naturally failing publisher corpus. Quote replay remains exact; only the independent
text-presence oracle tolerates layout whitespace. This is not exhaustive hostile
Office corpus qualification. [Converter receipts](../output/evidence/legacy-integration-2026-11-18/installed-converter-final/verification.json),
[current source matching](../output/evidence/reconciliation-2026-11-18/converter-source-compatibility.json).

## Resources and release boundaries

Runtime limits remain 2 GiB parser / 512 MiB DB for light checks and 6 GiB / 512 MiB
for the separate full-search phase. Measured parser peaks were 1,371.14 MiB on the
retry and 2,550.11 MiB on full F; both DB stops are verified. The original first run
peaked at 1,512.32 MiB. Cgroup peaks include file cache and exclude Docker VM/builds.
No model weights were downloaded, provider called, production import scheduled,
service deployed or unrelated WSL workload stopped.

Native/legacy gates remain off. Native numeric serving and visual source inspection
still need their owners' support for unpaginated evidence. Converted numbers stay
held. Production catalogue acceptance remains the lead's audited action. Previously
seeded press rows retain their old classification and require review before rollout.
The lead's orchestrator reviews the combined PR, runs release checks and merges.


## 2026-11-18 - Carry tested source bytes into the PR

After successful checks, Git storage was aligned with the exact tested working
bytes. The new global byte-preservation attribute prevents automatic newline
conversion of source/recipe/evidence identities. No executable input changed;
all 1,800 other recorded inputs remain byte-identical to the successful run.
Only .gitattributes changed after testing, as a checkout/storage policy. The
publication proof records its old/new hashes and verifies all tracked working
bytes match staged Git blobs. All 55 stored differences are EOL-only except that
attribute policy. No untouched upstream file was altered and no tests repeated.
Proof: output/evidence/reconciliation-2026-11-18/git-byte-publication.json.
Native/legacy/canonical held-data boundaries remain unchanged. One PR pending.
