# Explain-change E0 local research

2026-11-17. Base `2cd7213957a7258b2c932b75c464286bf7ffba70`.

The approved design is at
`<home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/b-explain-design/a1/design.md`.
M23/M24 authorize E0–E6; E0 performs no web search or model calls for explanations.

Local searches found selection-driven editing before statistic parsing in
`runtime/loop/service.py`; `routing/statistics.py` conflates absent country and coverage.
`loop/sources.py` reads current saved widgets and checks version/hash before resuming
source handles. `api/stream/store.py` additionally checks selected row membership.
Existing stream/report accessors check actor/workspace/conversation ownership.

Implementation plan/evidence:
`<home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/b-explain-e0/a1/implementation.md`.
External API/library changes are unnecessary; research is confined to local code and
the approved design. Exact arithmetic and evidence citations remain E2 work.

Executed verification: RL 69, RR 55, BT 87, BE 35, contracts 62 passed on the
test database at localhost:55430. Persisted-report tests use actual runtime role
compositions and assert no new model calls, tool calls or widget versions.
Independent review findings (ignored fixture, inherited trend grammar, explicit
frequency/publisher overrides) were fixed with RED-to-GREEN regressions. Logs
reside in the attempt directory linked above. Contract compilation needed the
existing TypeScript binary added to PATH; one bootstrap-lock timeout passed on
serial rerun. No generated contract or migration changes were necessary.
