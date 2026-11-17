# Readable explanation answers and board series

Local research, 2026-11-17, base abbd745.

- `runtime/loop/explanation.py` builds validated exact numeric claims, bounded held-document searches, and no widget events.
- `api/stream/explanation_display.py` revalidates numeric templates through `display.resolve_display`; display formatting can change here without changing evidence or exact claims.
- `contracts/display-labels.json` generates Python/TypeScript country and unit labels. `widgets/presets/summary.py` provides decimal-safe grouping and percentage rounding; web `widgets/format.ts` provides display helpers.
- `tools/evidence/explanation_snapshot.py` pins native observations and held documents. Open native bounds can retain all held years while exact endpoint queries remain scoped.
- `tools/workspace` and `widgets/presets` already compile saved line widgets and reference-line annotations. `api/stream/widget_actions.stream_widget` supplies normal board events.
- Existing E1 replays are `tests/fixtures/skills/replay.json`; E2 synthetic and PostgreSQL fixtures are in `tests/engine/RL/test_explanation_*`.

No external API or historical claims are needed. No hosted model calls are planned. Implementation plan and execution evidence are at `<home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/b-explain-text/a1/`.

Implemented and verified:

- E2 display reuses generated labels and the summary formatter, retains exact claims/cells/calculation receipts, and joins the numeric chips into a sentence. Coverage uses a collapsed native disclosure with unchanged outcome states.
- Unselected E2 queries the full frozen native range, checks it with the statistics scope compiler, and creates one normal line widget. The exact comparison still uses the question's two endpoints. PostgreSQL tests verify German input, available years, view eligibility, persisted replay and selected-widget nonmutation.
- The renderer accepts reference-line IR, but the production annotation boundary `widgets/versions/display.py:annotation_text` explicitly rejects notes and reference lines. The existing supported widget path therefore cannot mark the questioned period; that conditional enhancement is omitted without widening annotation authority.
- Final checks: RL 157, RR 79, LU 138, U 56 plus typecheck, BE 37, VW 57, P 140, EA 134, contracts 64; 862 tests passed, no skips. The 18 non-explanation E1 replay cases remain byte-identical.
- P initially hit its existing active-connection cleanup race; a serial rerun passed. The one database identified in this lane's log was removed using the existing safe cleanup function. No hosted calls, GitHub operations or container lifecycle changes.
