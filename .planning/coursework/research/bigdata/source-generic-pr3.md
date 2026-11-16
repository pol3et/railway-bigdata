# Source-generic PR 3 research — 2026-11-17

Scope: acquisition recipes, immutable profile/job binding, media policy,
registry evidence dispatch and generic manifest import. Approved design:
`<home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/b-source-generic/a2/plan.md`.

Local findings: PR 2 provides locked profiles, lexical decoders and full oracles.
Jobs/publication were v1-only; source windows guessed datasets from raw text.
`raw.manifest` already provides immutable content identity, dependency retention
and a publication fence, so it can retain profile and recipe snapshots without
a new registry table. The grouping lane already binds metadata receipts and is
left unchanged. KSH's profile is present-only but its historical writer uses a
complete publication scope; preserve that compatibility exception.

External verification used Context7 (`/psycopg/psycopg`). Psycopg transaction
blocks nest as savepoints when a transaction already exists; the caller retains
the outer transaction. Source: https://github.com/psycopg/psycopg/blob/master/docs/basic/transactions.rst.
Retained SDMX metadata, including exact DSD versions and concept/codelist refs,
was inspected locally from the PR 1 hash-verified fixtures. No network datasets,
new format adapters, proposal generation or document routes were introduced.

Executed checks and the final source snapshot are recorded in
`<home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/b-sg-pr3/a1/`.
