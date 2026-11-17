# Skills foundation E1 — 2026-11-17

Local research only; no external library/API facts required and no hosted model calls.

- Binding design: `<home>/work/railway-bigdata/.ship/orchestration/railway-design/design/specs/agent-skills.md`, §10 steps 1–4; M18/M24 decisions and explain design E1/card.
- Baseline 875b7d4: `runtime/loop/service.py` dispatches pending answer (except document choice)/undo, capability, sources, E0 explanation refusal, edit, document, project, statistics fallback, in that order.
- `runtime/loop/edit.py` keeps route_decision and a 15000ms active budget. Statistics keeps record_get; splitting tools/instructions belongs to step 6.
- `runtime/loop/document.py` is live; its four tools differ from the older spec draft. Preserve actual descriptions and instructions.
- `db/migrations/0018b_app_writes.sql` allows route_plans only on terminal transition; prompt profiles are immutable. Existing-column write functions need an appended migration to persist selection before runtime setup and survive cancellation.
- `models/composition.py` and `evaluation/checkpoint/freeze.py` pin prompts; both must include config/skills after moving prompt bytes.
- Archived router/final prompts still have readers in RR tests (and router_messages); retain them.

Plan/evidence directory: `<home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/b-skills-e1/a1`.

Implementation findings:

- Twenty deterministic boundary replays captured before edits compare events, port call order and initial messages/tool-schema hashes. Timing fields alone are normalized. Existing integration suites exercise completed journeys; the replay fixture is not claimed as a complete success-trace corpus.
- Selection survives setup failure/cancellation because stream admission and metadata recording share a transaction. Direct loops and evaluation admission use the same scoped writer. Terminal finalization supplies outcome and actual tool sequence ranges.
- The metadata-only SQL migration is necessary because the prior guard rejected updates to a running run. Initial attribution supports untagged legacy runs with prior host work; later changes permit only pre-model statistics-to-lookup refinement.
- Review regressions cover identical terminal retries, narrowed project tool budgets, non-renewing deadlines and missing pinned bundles. Unsupported E1 preset/write/first-tool config changes fail closed.
- G's full integrated inventory audit exposed an existing omission: migration 0041a created `ops.refresh_schedule`, but shared table keys/writer columns still listed 89 tables. Registering that existing table brings inventory to 90, without changing SQL or refresh runtime. C/G/S/RF verification covers the alignment.
- S's acquisition grant test predated integration migration 0043a's explicit `SELECT(payload)` grant for statistics input groups. Updated the positive column check and retained a negative full-row read check; no privilege changed.
- EA validator spies now observe the registered routing-module functions, rather than obsolete loop-local aliases. All outcome, poison rejection and quotation assertions remain intact.
- Terminal enrichment applies only to E1 selection entries. A red/green regression verifies that existing valid legacy route-plan payloads retain identical terminal retry behavior.
