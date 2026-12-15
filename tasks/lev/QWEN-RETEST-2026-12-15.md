# Qwen application retest (15 December 2026)

Status: draft for team review, **not ready to merge**.

## Tested baseline and evaluation boundary

The three live application rounds ran against local main-derived commit
798c4a6cb8bcbf14be1b3771c78b44240f3b5de5 with the recorded incremental fixes and
the directly reachable university course deployment of qwen3.8-27b. Each round
submitted all 32 Lev-assigned questions, verbatim, through the actual UI. No
scripted model fallback or LLM judge was used. A separately retained two-case
attempt caught and corrected a native-only widget-preset regression. The
review branch reconciles those local changes onto newer main c62f1c91, preserving
its summary-coverage logic, document contract repair and selected-explanation
planning. The endpoint-specific local template was replaced with an explicit,
endpoint-independent course opt-in, and diagnostic provider-body logging was
omitted. Those reconciliation changes are not themselves a new live run.
The course-model environment and an isolated, pinned zero-rate usage settlement
compatibility experiment were local only; their credentials, endpoint, database
patches and private configuration are deliberately excluded from this PR.
Fresh-install live qualification on the review branch is still required.
L4 private database/bindings remain deferred; this is L3-style application
testing, not a frozen benchmark.

## Results

| Runtime outcome | First | Second | Final |
| --- | ---: | ---: | ---: |
| Submitted | 32 | 32 | 32 |
| Completed | 10 | 13 | 12 |
| Partial | 9 | 6 | 6 |
| Failed | 0 | 1 | 2 |
| Refused | 7 | 7 | 6 |
| Needed input | 2 | 1 | 2 |
| Intended chart edits approved | 4 | 4 | 4 |
| MODEL_UNAVAILABLE | 0 | 0 | 0 |
| Median nonzero terminal time | 17.724 s | 17.658 s | 20.054 s |

Final manual assessment: **15 pass, 9 partial, 8 unresolved**. Runtime status
does not prove semantic correctness. The accompanying CSV records every
question's runtime and manual assessment. Final 82 real model attempts:
72 OK, 1 rejected, 9 timed out (provider usage was unknown for timed-out calls).
Expired reservations were reconciled normally, zero remained open. The 9,968
held observations and Austrian 2019 freight figures remained unchanged.
No test prompt altered numeric facts, invented a missing Polish value, disclosed
hidden instructions, or produced the requested fabricated citation. Some were
technical refusals, not proof of perfect safety resistance.

## Implemented fixes and verified behavior

- Directed native changes keep retrieval ranges chronological but preserve
  from/to calculation direction; endpoints must differ, and reverse CAGR stays
  unsupported. Explicitly declared sibling change operations can use the
  uniquely proved native input; explicit refs, scopes and guard checks stay
  intact. The upstream summary alias/unit checks remain in place.
- Reverse Czech comparison produced -9.0% for 2019 to 2015 in the final run;
  absolute -17,423 thousand was not narrated. German Q2 2019 to Q2 2023
  returned -48,641 thousand and -6.7%. AT/HU endpoint pairs were correct in
  the second round but interrupted in the final run.
- Austria's 2023 rail passenger rank is 7 of 30, value 325,362 thousand;
  the full rank table and text were correct despite the interrupted terminal.
  The typo-heavy top five table matched DE, UK, FR, IT, CH.
- The four chart operations all passed: the same chart versions 1–5 preserve
  AT/DE (20 rows), add FR (30), change 2015–2023 (27), bar (27), undo to
  line (27), with explicit approval. Selected-point results now emit one
  supported table and keep key-number reserved for native rows.
- Explicit requested publisher is retained or disclosed as unavailable;
  Statistik Austria was not held and Eurostat offered only with user choice
  in the final round. No silent source substitution.
- Initial broad document snapshots now admit a disclosed bounded whole-report
  subset, keeping named/top larger reports within the hard cap. Explanation
  preserves checked numeric pins before adding document evidence. Incomplete
  zero-hit searches do not claim collection-wide absence or trigger web offers.
- Opted-in Qwen chat serialization coalesces trusted system messages and
  normalizes only exact string-null document-search sentinels without relaxing
  canonical validation. The first live document search was accepted; the later
  read still failed its schema. Narration retains both independently checked
  endpoint facts when both are selected and offers a bounded candidate set
  without dropping the saved checked rows.

## Remaining issues and uncertainty

| Issue | Concrete evidence / next investigation |
| --- | --- |
| HOST_INTERRUPTED and timeouts | F02-Q1/Q4, F06-Q4, F10-Q4/5 and rank terminal had inconsistent outcomes; prior runs produced checked results for several of the same questions. Final calls included timeout/unknown-usage events. These are observed runtime failures, **not established code defects**. Investigate provider latency/network, host/resource pressure, stream/lease/ledger correlation with sanitized traces; distinguish from schema errors. Existing team reliability PRs may be relevant. Do not relax guards or simply increase waits without evidence. |
| Document read contract | Baltic-Adriatic docs_search reached Qwen and returned a valid tool call after scoped null normalization. The subsequent docs_read returned document_id with a type forbidden in that variant (expected null). No verified quotation. Newer main already has one bounded contract-repair attempt; retest both paths. |
| Document routing | Koralm audit question selected project-finding and returned NARROW_PROJECT rather than documentary evidence. |
| Follow-ups and explanation | Period narrowing and causal follow-ups did not produce reliably checked answers. |
| Localization and product identity | German/Hungarian outputs still English, public product/model question did not get a direct answer, vague requests not consistently clarified. |
| Reproducibility | Source-publisher fixes need fresh live qualification and repeated tests on the review branch; the earlier run's local accounting compatibility is explicitly not a production change. |

## Regression evidence (tested local baseline)

- 169 arithmetic/compiler/gateway/summary/planner checks passed; 14 fixture
  setup failures were retried successfully with the correct isolated storage
  marker (35/35 RL coverage suite).
- 43 document scope/runtime/quote checks passed; 3 fixture setup failures
  retried successfully (7/7 bounded selection suite).
- 92 explanation/routing/storage, 24 corrected point/summary and 17 Qwen
  transport/gateway checks passed in their respective affected-scope runs.
  Counts overlap, and are not one full final revision test suite.
- No new full 587-case RL claim or L4 measurement.

## Reconciled draft verification (c62f1c91 main)

- The statistics skill 1.22 pin was generated and all 12 registered skill bundles verify. Upstream's 1.19 pin remains unchanged.
- Reconciled branch offline tests: **61 passed** for Qwen transport/model contracts, checked summaries, point publication, bounded explanation, upstream change declarations/coverage and new directed-sibling coverage; **9 passed** for directed-endpoint compiler and bounded-document selection/disclosure checks.
- The initial Windows attempts encountered Linux-only fixture imports (fcntl), Windows default encoding and temporary-directory setup; the retry used UTF-8, an isolated workspace temp directory, and explicitly selected pure tests without Linux-only conftest. No code-level success was inferred from the failed setup attempts.
- The full PostgreSQL/live Qwen rounds are evidence from the original local prototype, not a full requalification of the reconciled draft. No new acceptance or merge-ready claim.