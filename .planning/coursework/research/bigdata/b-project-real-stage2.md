# T72 stage 2: retained Koralmbahn evidence

Date: 2026-11-17. Base: `32b2fb5` (origin/engine/integration, merged locally).
Authority: lane PLAN.md, stage2-common.md and stage2-brief.md under
`<home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/`.

## Local research before changes

- `documents/load/service.py` now publishes registered inputs and document
  families; it uses R1 text-layer fallback, with no model calls.
- `tools/evidence/DOCUMENTS.md` requires exact passage-relative code-point spans.
- `project_real/selection.py` still has the stage-one dependency gate. Its
  approved selector requires both sentences in one verified, accepted passage.
- The docs lane's retained `loaded.json` points to doc-model SHA
  `13ef434e8f92d06960714776b648d1141a090840b596c7e7dbc6f1e54fbd6c1c`.
  Inspecting those bytes on T9 shows page 42 is `needs_review`; the chosen
  paragraph is four separate line passages. This is a hypothesis to reproduce
  using this lane's own current loader and database, not a successful selection.
- The project config still has `REPLACE_WITH_EXISTING_REVIEWER_UUID`.
  No reviewer identity or return will be invented.
- `documents/news/service.py::configured_service` manually builds a Profile,
  omitting the current shared resolver's reasoning-effort and budget-cap wiring.
  Activation must address that before any live call. No hosted call authorized
  for malformed/split source input; the lane cap remains USD 0.50.

## External API check

MCP STATUS: Context7 available; Ref returned “Not enough credits.” No other
provider was needed. Context7 confirmed transaction-level advisory locks release
at transaction end: https://www.postgresql.org/docs/current/explicit-locking.html
and https://www.postgresql.org/docs/current/functions-admin.html .

## Stage 2 ledger

1. Integration fast-forwarded from stage-one `269c6b2` to `32b2fb5`.
2. T9 marker verified. Mac disk already 55% used; reuse existing images, keep
   raw data/media and database data on T9. No worktree created.
3. Reproduce source selection before identity/claim/review writes. The plan
   explicitly says to reject split or unqualified selections; do not locally
   concatenate lines or promote page strength.

## Executed result and remaining dependency

Fresh current-loader publication in `b-project-real-database-1` (55489, 4 GiB)
reproduced 124 pages and 3,790 passages. `select` now calls that single loader and
locks/reads the registered current passage family, preserving capture time and
registered input IDs. The real selection refused with:
`Selected paragraph is split across passages; re-publication required`.
The four individual lines are `text_layer_verified`; pages 42 and 43 are
`needs_review`. This does not allege that the publisher PDF is incorrect.

Root cause: `documents/parse/structure.py::_plain_items` returns one item per
`extract_text_lines()` line. The R1 loader always selects that fallback.
`parse_structure` marks pages `needs_review` when the structural reader is absent;
the real pages additionally report a quote match/uniqueness flag. A caller-side
join or forced acceptance would violate PLAN.md. Route the repair to docs and
re-publish through its shared registered families; any changed selection contract
requires an orchestrator ruling. No second importer was introduced.

Tests: new selector gate failed first, then passed against a synthetic PDF with
an explicitly synthetic available layout dependency. It proves retry stability,
current-family reselection after reparse, retained capture identity, split refusal
and unqualified-page refusal; it is not real source qualification.

Final Docker checks: PR 40, AR 61, H 46, N 52, DL 16, DV 54, contracts 64 and
synthetic smoke 28 passed. Contract regeneration produced no diff. Broker job
`fd0c4b303e513aaa9206` passed with unchanged source fingerprint
`90dad3f5c28ffe1ddbe4da88c2d2993c9af7026c9b1d01d4da34ec130bb3ff34`.
Only this research/progress prose was appended after those code checks.

The own database's model ledger is empty (USD 0.00); no project, claim, authentic
bundle or real acceptance was created. S4 exits 78 because the reviewer UUID is
still a placeholder. S5 full app stack and S6–S8 full project journeys remain
unproven; the authorized human stop still forbids fabricating S7.

Evidence directory:
`<home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/b-project-real/a3-stage2/`.
It contains publication, source inventory, blocker rows/page metadata, ledger,
checks, source-probe script/log and cleanup records. The bilingual note is in
the adjacent `handoff/stage2.md`. All own containers/network/database data were
removed; retained source artifacts remain on T9. Shared/demo lifecycle untouched.
