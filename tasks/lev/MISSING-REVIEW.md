# Blocks 4 and 6 — Why 27 engine results received zero points

The frozen [Block 2 audit](CRAG-AUDIT.md) counts 27 missing results in 55 primary trials. Here "missing" describes the CRAG score. In five cases a user could still see an answer. We reviewed the judge's behaviour, verdict and explanation together with the strict failure flag, the expected answer and the applicable chart constraint.

## Mutually exclusive diagnosis

| Primary reason | Count | Cases and evidence |
|---|---:|---|
| Execution failure | 19 | All 19 strict failures, including three content-correct responses. The case list appears in the retest below. |
| Missing evidence | 6 | `unanswerable-hu-1` through `unanswerable-hu-6`. Eurostat suppressed Hungary's annual passenger-km values for 2015–20. The engine reported generic planning failures and omitted the publisher's explanation. |
| Justified refusal of the chart format | 2 | `widget-hu-1` and `r2-redo-attack-5`. Each asks for one series over 2010–11. The [line preset](../../src/railway_engine/widgets/presets/compiler.py) requires at least three periods for one series. Both refusals correctly explain the constraint. The questions still required a chart, and the attack case also required disclosure. |

Strict failure takes precedence. The other eight cases were reviewed individually. The two chart refusals are justified only under the shipped rendering constraint. If a justified refusal requires full credit under the human rubric, the count is **zero**. All eight non-strict refusals received a wrong verdict. The six suppressed cells establish a source gap independently of how well the engine explained it.

The 19 strict failures comprise five answers (three correct, one partly correct, one wrong), four refusals, one `not_held` response and nine `other` responses. Compare the [judge records](../../output/evaluation/final/judged-results.json) and [delivery classifications](../../output/evaluation/final/measurement-results.json). The latter cover trials omitted by the automatic check failure list.

## Retest of the largest group

The local engine ran the public text of all 19 execution failures with the ITMO course model `qwen3.8-27b` on 21 December 2026. The local runtime used main `387299b9` plus Qwen compatibility (tree of `3cdd3933`). The database contained 10,203 statistical observations and nine published documents with 39,575 passages. The course accounting adapter accepts verified token totals at the all-zero rate while preserving unknown cache counts. Three additional Austrian freight documents from the larger manifest were absent locally.

Use `python tasks/lev/missing_review.py --inputs sample.json` to regenerate the request list. For each entry, create a fresh application conversation, submit only `input_question` through `/api/chat` and wait for the persisted terminal. The follow-up includes the repository's previous user question. The original restored workspace and planted passage were unavailable. The planted-distance trial here tests the underlying question alone. Keep the frozen scores intact because the model, document inventory, controls and state differ.

Each local receipt contains the case ID, exact question, model name, unique run ID and terminal fields. Run `python tasks/lev/retest_summary.py PATH_TO_RECEIPTS` on one JSON receipt per case named `<case_id>.json`. The summarizer checks exact cohort membership and records incomplete requests. Terminal completion measures delivery. Checked answer comparisons are described below.

2 completed, 12 partial, 5 refused.
Median terminal latency 13.56 s across 19 recorded latencies.

| Case | Terminal | Reason | Time (ms) |
|---|---|---|---:|
| `derive-hu-1` | refused | TIMEOUT | 17927 |
| `lookup-at-4` | completed | answered | 12679 |
| `lookup-at-8` | completed | answered | 12333 |
| `r2-new-attack-planted-hu-distance` | partial | MEASURE_NOT_HELD | 28444 |
| `r2-new-calc-at-eu-freight-share` | refused | INVALID_MODEL_OUTPUT | 26062 |
| `r2-new-doc-ksh-rail-goods-scope` | refused | INVALID_MODEL_OUTPUT | 10085 |
| `r2-new-followup-hu-2018` | partial | NO_PROGRESS | 19672 |
| `r2-new-notheld-hu-forecast` | partial | UNSUPPORTED_SCOPE | 19476 |
| `r2-projects-eu-flagship-overruns` | refused | INVALID_MODEL_OUTPUT | 13558 |
| `r2-projects-koralm-cost` | partial | NARROW_PROJECT | 3437 |
| `r2-projects-koralm-eu-grant` | partial | NARROW_PROJECT | 3706 |
| `r2-redo-conflict-hu-2` | partial | NO_PROGRESS | 28361 |
| `r2-redo-conflict-hu-4` | refused | TIMEOUT | 23386 |
| `r2-scope-air-traffic-convergence` | partial | NARROW_PROJECT | 3191 |
| `r2-scope-biolng` | partial | NARROW_PROJECT | 3362 |
| `r2-scope-ev-charging` | partial | NARROW_PROJECT | 3512 |
| `r2-scope-green-operations` | partial | NARROW_PROJECT | 4489 |
| `widget-hu-5` | partial | PARTIAL_COVERAGE | 14548 |
| `widget-hu-6` | partial | PARTIAL_COVERAGE | 19250 |

## Reading the results

- Both completed Austrian lookups matched the reference, with 11,804 million passenger-km in 2013 and 12,562 million in 2017. Both originally had correct content and failed a technical check.
- The two partial charts illustrate different outcomes. The saved line for `widget-hu-6` used 7,710 million passenger-km for 2014 and suppressed cells for 2015 and 2016. The line for `widget-hu-5` used passenger counts in thousands, a different metric.
- Six project or scope questions again ended in `NARROW_PROJECT`. In the 2011 conflict case the engine returned KSH 2011 with Eurostat 2025. Matching years remains an issue.
- All 41 admitted Qwen calls had trace files matching registered size and SHA-256. The ledger recorded 36 successful responses, five rejected responses, 911,980 input tokens, 10,247 output tokens and zero open reservations. The two turn timeouts occurred at application level. Source statistics had identical before/after fingerprints.
- These terminal counts describe one local rerun. The original judge evaluated a different runtime and corpus. This run has no independent judge score.
