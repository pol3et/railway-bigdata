# C1 evaluation research and implementation plan

Local evidence: agentic-design sections 0–2, 4–7, 10; 45 + 55 draft cases;
`runtime/routing/statistics.py`; `models/gateway.py` and `ledger.py`;
`labelling/build_pages.py`, `portable.py`, golden bundle/return contracts.
The brief's `src/railway_engine/labelling/build_pages.py` is absent; the compiler
is at repository-root `labelling/build_pages.py`. Its golden contracts require
document corpus, evidence UUIDs and answer claims, which analytic reading labels
do not have. Reuse canonical hashing, safe script JSON and registry validation;
use dedicated analytic bundle and return formats without fake document evidence.

External docs: Context7 `/python-jsonschema/jsonschema`, checked
Draft202012Validator.check_schema and validate against the official source:
https://github.com/python-jsonschema/jsonschema/blob/main/docs/validate.rst

Plan (no existing files moved/imports rewritten):
1. Add AG tests first, watch them fail; add closed contracts and 100 draft cases
   in config/eval (runtime CLI and offline QA input, independent of tests).
2. Add hash-bound offline bilingual page and explicit human return intake;
   synthetic test returns remain draft and cannot establish release truth.
3. Add typed arm interface, deterministic scripted fixture arm, read-only grammar
   baseline, configured hosted adapter boundary and ledger metrics. No agent loop.
4. Generate contracts, run AG, LA, owners' regressions and contracts; build page
   on T9; run scripted and baseline reports; update logs and commit only.

No hosted smoke planned: optional, and wave 2 runtime is not present. Draft metrics
are diagnostic only. Missing fixtures/observations must remain unmeasured rather
than passing a release gate. Baseline measures parsing, not executed numeric answers.

Executed outcome: AG 19, LA 50, contracts 64, G 67, RL 157, EH 199 passed
(2 live/Docker opt-in skips), U 64 passed plus typecheck. Full baseline and scripted
reports contain 100 cases × 3 repeats; PR baseline contains 69 × 1. Grammar accepts
7 questions, matches 5 complete readings (L1, S2, C1, X8, AE10). Reading denominator
60; 73 answerable; 13 incomplete. No human labels or hosted calls. A real Chromium
download from a synthetic issuance was accepted with zero human-confirmed labels.

Implementation deviation: hosted policy version must be provisioned by the wave-2
host factory through the existing policy mechanism; this lane does not alter the
shared database policy. Credential files were never opened. The configured smoke
scope/run cap is USD 0.10; the existing campaign cap remains stricter than USD 10.
