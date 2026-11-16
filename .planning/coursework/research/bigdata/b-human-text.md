# b-human-text: chart summaries and derived titles

Local research, 2026-11-17. Base: e2a8310 (PR #84). Attempt evidence:
`<home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/b-human-text/a1/`.

- `widgets/presets/compiler.py` builds summary annotations from V's exact decimal
  results. `ExecutionRow.values` already supports string/number/null fields; no
  schema expansion is needed for additive `_vw_` summary fields.
- `web/src/widgets/format.ts` has duplicate display dictionaries. Move unit words
  into `contracts/display-labels.json`; generate Python and TypeScript tables.
  Generate geography labels from the existing reviewed
  `config/catalogue/geographies.json` (first English name), including that input
  in the generation digest. Unknown codes remain unchanged.
- `runtime/routing/checks.py::derived_title` creates titles;
  `check_widget` and `runtime/loop/statistics_scope.py::check_chart` compare them.
  New titles use country names; both checks must recognize exact legacy derived
  titles without rewriting stored specs. No changes to routing decisions.
- `tools/workspace/rendering.py` renders a copy of an immutable spec. W hashes
  specs separately from VW presentation hashes. Test actual persistence/read and
  rendering with an old title, checking spec, version and replay hashes.
- V refuses same-period comparisons. A one-period presentation needs endpoint
  metadata and coverage, with unavailable change, without invoking comparison.

Plan: write failing summary/title/web tests and a frozen-store regression; then
implement generated labels, structured summary display and narrow title checks.
Run VW, W, N, RR, TW, RL (owner), C/check-contracts, U, widget tests and typecheck
using the shared venv and disposable PostgreSQL databases on 55430. No hosted
calls, GitHub, fetch/push, or demo-stack operations.

The workstation path lookup returned `unknown repository for this machine`.
No lane or worktree was created; the supplied existing worktree and main-checkout
LANE.txt identify the attempt directory.

## Result and verification

Implemented generated unit/geography tables, additive summary fields, exact-string
display with signed one-decimal percentages, single-period read-side summaries,
and new/legacy title validation. Original result codes and persisted specs remain
unchanged. No wire schema expansion or migration was required; all generated
outputs were refreshed with `python contracts/generate.py`.

Tests first: title and web regressions failed on old output; single-point failed
on absent summaries. Initial summary fixtures lacked lineage and used a two-point
line (which VW correctly rejects). After fixing the fixtures, the committed
compiler was loaded in isolation by the scratch `baseline_summary.py`; all seven
summary tests failed on the old fields/text. The targeted final run passed 15.
The frozen-store test preserves the spec hash on read/render, replay/inverse,
and persisted undo. Both title checks accept exact old/new titles and reject a
different country.

Final executed checks (shared eng-demo venv; `PYTHONPATH=src`;
`RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres`):

- `./scripts/check VW -q`: 57 passed; W: 383; N: 52; RR: 23; TW: 43;
  RL (runtime-loop owner): 35; C (contract owner): 64.
- `./scripts/check-contracts -q`: 62 passed.
- `./scripts/check U`: 45 web tests passed and `tsc --noEmit` passed.
- In web: `node --import tsx --test src/widgets/__tests__/*.test.tsx
  src/evidence/source-window.test.tsx`: 37 passed.
- `python contracts/generate.py --check` and `git diff --check`: passed.

Initial VW failure was the old shortened EU aggregate label assertion; it now
uses the reviewed composition-specific name. N initially had 21 import failures
because the shared venv lacks lxml. The final N command adds the already-cached,
locked lxml 6.1.3 CPython 3.12 package to `PYTHONPATH`:
`src:<home>/.cache/uv/archive-v0/2-DlNDzOHdLDS8RF`. No install or shared-venv
modification was needed. All initial and final logs are retained in the attempt.
