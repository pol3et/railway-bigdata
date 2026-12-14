# Why use an LLM?

The user is a researcher preparing a briefing about European railways. The
decision is whether a statistic or a project statement has enough held evidence
to include. The useful result is a checked number or quotation with its source,
a chart where appropriate, or a clear evidence gap.

Rules are enough for arithmetic, unit checks, publication flags and permissions;
we keep those in code. A dashboard is useful once the user knows the table,
measure and period. It does not interpret a new question across statistics and
reports. Classical machine learning can classify a fixed intent or forecast a
series, but needs a defined label space or forecasting target and training data.
It does not by itself turn an unfamiliar document question into a sourced answer.
An LLM supplies flexible language interpretation and tool selection. That is a
design rationale; the measured comparison must establish whether it helps here.

Three examples from the [golden set](../../../src/railway_engine/evaluation/golden/defense-v1.json):

| Family and example | Language work | What code must establish |
|---|---|---|
| Derivation: `derive-at-2`, percentage change in Austria passenger-km from 2010 to 2023 | Map the question to the stored measure, country, periods and operation. A dashboard requires those choices up front. | Retrieve the exact cells, retain their unit and definition, and compute the percentage. The model does not calculate it. |
| Document: `r2-new-doc-ksh-rail-goods-scope`, a question about KSH yearbook definitions | Find and select a relevant passage in source material. A fixed classifier cannot supply an arbitrary quotation. | Read the passage, check quote offsets and document identity, and attach the original page citation. |
| Follow-up: `r2-new-followup-hu-2018`, a short question using prior context | Resolve the short request against the held evidence and prior turn. Rules need explicit coverage of that phrasing and context. | Check the native measure's scope; do not silently treat interurban rail and urban transport as interchangeable. |

These are reference examples, not reported successful model answers. Measured
outcomes and failures: <<RUN1:rationale_examples>>, from
`$RAIL_DATA_ROOT/defense/e-eval/runs/run1-<date>-<sha>/failed-cases.json` and
`trials.json`. See [the report](../../../docs/defense/REPORT.md).

## Checked structured output

Tool arguments use model JSON schemas. The gateway's `validate_tool_result`
rejects out-of-set calls, wrong forced tools, invalid arguments and invalid
structured answers. Statistics plans decode to the canonical Ask schema and
compile through deterministic checks before execution. Planning feedback can
request a bounded repair; exhaustion or an invalid repair leaves a failure,
refusal or explicit recovery choice, not an unchecked answer.

Statistics publication checks value/evidence bindings, and `summary_draft` selects
checked facts with constrained sentence forms. Document finalization checks that
quotes match actual reads and permitted documents. Schema validity does not prove
semantic relevance, complete retrieval or a correct conclusion. Report first-try
validity, repairs and all-attempt failures separately in the results report.
