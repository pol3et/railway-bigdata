# B1 typed planning research — 2026-11-17

Local sources: binding agentic-common.md and agentic-design.md sections 0–2,
4–7, 8 and B1; Catalogue.select_binding/coverage; calculations Source/Executor;
statistics_snapshot/scoped readers; skills registry/version pinning; contracts generator.

The existing Catalogue uses a frozen observation manifest and deterministic native
binding policies. Reuse it; do not call its keyword search from compile. Existing
RequestScope remains on the old route during wave 1. Pipeline execution receives
the same frozen catalogue and checks each requested cell independently of text.

Implementation sequence: (1) red compile/rule/operation/view tests; (2) closed ask/2
schema and typed Pipeline, reference-table interface; (3) compile and validated
repair patches; (4) frozen-source execution and CLI; (5) generated bindings/pins,
scope regression checks and handoff. No source moves/import relocation planned.
Parallel ownership: calculations, rules, views; parent owns compile/execution.

Library reference: Context7 queried python-jsonschema/jsonschema v4.25.1,
https://github.com/python-jsonschema/jsonschema/blob/v4.25.1/docs/referencing.rst .
Draft202012Validator accepts a local referencing.Registry; reuse the repository's
calculations.contracts.validator instead of a network schema resolver.
Ref search unavailable: “Not enough credits. Visit https://ref.tools/account to upgrade.”

A1 owns territory/set tables. B1 tests inject the same code/names territory shape;
production loading is an isolated adapter, without hand-written aliases or fuzzy
matching. Synthetic demo fixtures prove count/shape/lineage, not live data values.

Verification: AP 97, RL 157, RR 79, LU 138, U 64, BE 37, VW 67, P 140, EA 134, W 383, TE 11, K 47, V 81, BT 88, TW 49, contracts 64; U typecheck passed.
Final matrix uses explicit PYTHONPATH because the shared venv editable install points at eng-int.
