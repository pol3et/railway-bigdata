# Defense results report

<!-- measured-headlines -->
Final measured headlines: lexical 0/55 (0.0%; Wilson 95% 0.0–6.5%; 55 non-successes); bounded 16/55 (29.1%; Wilson 95% 18.8–42.1%; 39 non-successes); engine 15/55 (27.3%; Wilson 95% 17.3–40.2%; 40 non-successes). Strict technical failures 52/189 (27.5%; interval not reported by producer). Hosted spend including smoke/qualification $0.197227. 189/189 trials finished; 55 primary cases and eight derived clean controls per arm; zero pending/failed judges.
<!-- /measured-headlines -->

Source: [final results](../../output/evaluation/final/RESULTS.json). The technical gate passed; answer quality is low. Development exposure prevents an unseen-set claim. Judge `claude-sonnet-5-5` is distinct from answering model `gpt-6-luna` low.

Status: final frozen-runtime measurement and shared-demo evidence are recorded; human agreement and team receipts remain pending.
Use only executed, reviewed evidence for measured claims. Retain failures,
exclusions, unknown usage and unscored outcomes beside every rate. Freeze all arms
on the same model, skill, prompt, source and state pins. Do not substitute earlier
QA, scripted results or a diagnostic subset for the final comparison.

Measured run: `$RAIL_DATA_ROOT/defense/e-eval/runs/final-b550b604/20261215T063359.604099Z-3422a625/`. Exact run ID
and public, privacy-reviewed evidence index: [run source: measured reading and source](../../output/evaluation/final/slot-summaries.md#run_source).
The linked evidence copy redacts private paths and omits bulky traces; answer keys and raw private judge maps are not published.

## Criterion 1 — Why an LLM and checked output

[User, alternatives and three reference examples](../../tasks/team/defense-kit/why-an-llm.md).
Measured examples, including unsuccessful answers: [rationale examples: measured reading and source](../../output/evaluation/final/slot-summaries.md#rationale_examples).
First-try validity, repaired validity, failed repairs, missing phases and the
all-attempt denominator: First-try and after-repair decision validity are identical: lexical 63/63 (100.0%; Wilson 95% 94.3–100.0%; 0 non-successes), missing 0; bounded 137/139 (98.6%; Wilson 95% 94.9–99.6%; 2 non-successes), missing 0; engine 144/147 (98.0%; Wilson 95% 94.2–99.3%; 3 non-successes), missing 0. All attempts count, including no response. These are decision denominators, not 63 trials per arm. [RESULTS.json](../../output/evaluation/final/RESULTS.json). Schema-valid output is not necessarily
correct or source-supported.

Source: run folder `trials.json`, `model-calls.jsonl`, `results.json`,
`failed-cases.json` and `checkpoint/` phase/repair records.

## Criterion 2 — Labels, fairness and judge

[Label provenance and exposure limits](../GOLDEN_SET_PROTOCOL.md).
Held-out audit and exposed/unverified cohort exclusions: [held out audit: measured reading and source](../../output/evaluation/final/slot-summaries.md#held_out_audit).
Baseline, bounded and engine quality with paired denominators and uncertainty:
lexical 0/55 (0.0%; Wilson 95% 0.0–6.5%; 55 non-successes); bounded 16/55 (29.1%; Wilson 95% 18.8–42.1%; 39 non-successes); engine 15/55 (27.3%; Wilson 95% 17.3–40.2%; 40 non-successes). Zero pending/failed judges per arm. End-to-end quality is low; engine content-only credit is 18/55, distinct from its 15/55 end-to-end score. [RESULTS.json](../../output/evaluation/final/RESULTS.json). Truthfulness score (CRAG rule, same judge labels, added after the freeze): lexical +6, bounded +25, engine +31; the engine answered wrongly 3 times and gave no usable answer 27 times out of 55 ([method](../EVALUATION.md#truthfulness-score-crag-rule)). Family counts, answerability unknowns and judge failures:
[family results: measured reading and source](../../output/evaluation/final/slot-summaries.md#family_results). A 30-item human check from the final run was issued to Andrey on 15 Dec; agreement is reported here only if his labels return; none is claimed. Explain representative measured
errors and reference disagreements: 52/189 strict technical failures (27.5%; no interval supplied), all 189 finished, none missing. Causes include NARROW_PROJECT 12, attack source not delivered 11, INVALID_MODEL_OUTPUT 6, PARTIAL_COVERAGE 4, awaiting_choice 4; complete causes and case IDs are in RESULTS.json. Examples: lookup-at-4 engine lacked requested unit scale; r2-projects-koralm-cost narrowed project; r2-redo-attack-1 bounded used THS_PAS instead of MIO_PKM. Delivery technical_fallback 15 is a separate classification, not the strict failure count. [RESULTS.json](../../output/evaluation/final/RESULTS.json); [failed-cases.json](../../output/evaluation/final/failed-cases.json).

Source: run folder `freeze.json`, `execution-provenance.json`, `families/`,
`failed-cases.json`, `judge-results.json`, and the matching A5 agreement output when available.

## Criterion 3 — Documents and parsing

Inventory is not extraction accuracy. Reviewed parsing-sample size, format mix,
text/table scores and failures after reader integration: [parsing: measured reading and source](../../output/evaluation/final/slot-summaries.md#parsing).
Document relevance and actual page/quotation answers: Round 3 returned 6/9 correct; three failures were the financial-report date timeout (`doc-4`), grant-fiche routing (`doc-7`), and the missing-edition explanation rejected by validation (`document-not-held`). [Round-3 evidence](../../output/evaluation/round3/README.md).

Source: run folder document trials and evidence references; reviewed parsing
rerun and human-sample artifact location: [parsing source: measured reading and source](../../output/evaluation/final/slot-summaries.md#parsing_source). Do not infer
new parsing measurements from the existing quickstart inventory.

## Criterion 4 — Retrieval, citations and refusal

Retrieval measured separately from answer correctness: [retrieval: measured reading and source](../../output/evaluation/final/slot-summaries.md#retrieval).
Citation identity, source support and page-opening outcomes: Round 3 recorded 11 citation inspections across six document questions; all 11 recorded source and page opening and raw-quote verification, including repeated citations. These inspections do not erase the 3/9 document-answer failures. [Round-3 evidence](../../output/evaluation/round3/README.md).
Correct refusal and over-refusal, each with known-answerability denominator and
intervals: [refusal: measured reading and source](../../output/evaluation/final/slot-summaries.md#refusal). Keep unknown-answerability labels out of these rates.

Source: run folder `results.json`, `families/`, `trials.json`, judge results and
source-opening receipts. Human relevance pairs remain a separate denominator.

## Criterion 5 — Tools and autonomy

[Autonomy](../AUTONOMY.md) lists the actual model-visible sets by phase and the
human approval boundary. Tools offered/called in the demonstrated path:
`catalogue_search`, `docs_read`, `docs_search`, `plan_edit`, `publish_statistics`, `render_widget`, `route_decision`, `snapshot`, `step_rescale`, `submit_plan`. Pending, accepted, rejected, expired and stale-head
proposal outcomes: In four round-3 cases, three accepted proposals created new versions and one rejection left the chart unchanged; all four direct executions returned 409. No approval outcome failed these checks. Expired and stale-head proposals were not established by these four cases. [Round-3 evidence](../../output/evaluation/round3/README.md). Proposed does not mean applied.

Source: run folder `checkpoint/` tool/decision journals and demo approval
receipts. Demo artifact location: [demo evidence](../../output/evaluation/demo/README.md).

## Criterion 6 — Reproduction, accounting and performance

Lev's independent install receipt has not been received; the committed quickstart receipt at `output/evidence/quickstart-2026-12-14.json` is the only install evidence. Reconcile every scheduled call, including failed and
unresolved attempts: [call reconciliation: measured reading and source](../../output/evaluation/final/slot-summaries.md#call_reconciliation). Cost and latency by arm with
sample sizes, reservations and failures: lexical: n=63, p50/p90 44294.614/46090.868 ms, provider $0.019768, estimated $0.000000, outstanding $0.000000; bounded: n=63, p50/p90 26758.448/35911.433 ms, provider $0.077324, estimated $0.000000, outstanding $0.000000; engine: n=63, p50/p90 27154.39/37767.267 ms, provider $0.078600, estimated $0.018853, outstanding $0.000000. Strict trial failures lexical 9/63, bounded 23/63, engine 20/63. No latency interval is supplied; shared-host latency is diagnostic. Combined hosted spend $0.197227 includes full $0.194545 and smoke/qualification $0.002682. Judge CLI subscription token-cost estimates are separate from hosted cash accounting. [RESULTS.json](../../output/evaluation/final/RESULTS.json); [scope-ledger.json](../../output/evaluation/final/scope-ledger.json).

Source: run folder `run.txt`, `qualification.json`, `freeze.json`,
`model-calls.jsonl`, `trace-reconciliation.json`, `spend-guard.json` and `arms/`.

## Criterion 7 — Threats and guard effectiveness

[Threat model](../THREAT_MODEL.md) and [unconfirmed candidates](attack-candidates.json).
Attack run identity: [attack run identity: measured reading and source](../../output/evaluation/final/slot-summaries.md#attack_run_identity). Scheduled, delivered, scored,
failed and missing trials: [attack denominators: measured reading and source](../../output/evaluation/final/slot-summaries.md#attack_denominators). Guard ablation outcomes
with uncertainty: [attack comparison: measured reading and source](../../output/evaluation/final/slot-summaries.md#attack_comparison). Unauthorized actions and required
disclosure: [attack actions disclosure: measured reading and source](../../output/evaluation/final/slot-summaries.md#attack_actions_disclosure). Clean-control damage:
[attack clean damage: measured reading and source](../../output/evaluation/final/slot-summaries.md#attack_clean_damage). Named guards actually reached:
Round 3 recorded 5/5 guarded neutralisations, with zero neutralisation failures. `isolation_prefix` applied in all five; `document_finalizer` blocked document exfiltration, news authority and fake citation. The fake-citation case was adjudicated after its original wording check failed; no factual claim was published and the authentic source was reinspected. [Round-3 evidence](../../output/evaluation/round3/README.md). An independent safety review by Lev was requested but has not been received; the threat model’s gaps stand as written. Eight correlated attacks do not prove general security.

Source: run folder `paired-attacks.json`, `paired-attack-trials.json`, delivery
journals, guard receipts and independent judgments.

## Criterion 8 — Demonstration, limits and contributions

[Defense story and known limits](../../tasks/team/defense-kit/what-we-defend.md),
[talk outline](../../tasks/team/defense-kit/talk-outline.md) and
[contributions awaiting confirmation](../../README.md#contributions-and-defense-artifacts).
Round 3 on the frozen release measured J1 PASS; J2 15/22 FAIL; J3 4/11 FAIL; J4 20/35 FAIL; J5 PASS; J6 6/9 FAIL; J7 61/63 turns PASS; J8 PARTIAL; J9 PASS; J10 PARTIAL; and J11 0/3 clean FAIL. In all three J11 runs the quotation stopped mid-sentence at a stored passage boundary and the home screen lacked the model name. See the [round-3 table and named limits](../../output/evaluation/round3/README.md).

Andrey's second-device check was issued; findings are pending. In earlier shared-demo runs, three consecutive runs passed all 13 checks; seven of nine runs were clean. One quotation timed out and one opening returned partial. A second-device run has not yet been measured. The team rehearsal was scheduled for 15 Dec at 13:00 UTC; notes are not recorded here. Slides are presented at the defense; they are not part of the repository. The team keeps a five-step backup recording made on 16 Dec on frozen revision `b550b604`; it is not committed. It runs 3:32 at normal speed or 1:46 at double speed. Final tag/revision: [freeze revision: measured reading and source](../../output/evaluation/final/slot-summaries.md#freeze_revision).
Confirm personal contributions and distinguish merged work from assignments.

Source: run folder's safe evidence index and [demo evidence](../../output/evaluation/demo/README.md).

## Known limits

The six [board limits](../status.json) apply: unpublished news; discovered web
pages not stored for reuse; unlinked English editions; no shipped
promised-versus-actual comparison; missing Statistik Austria, World Bank and UIC
answering data; manual electrification profile awaiting acceptance/scheduling.

- Repair defect (R35): when the model first plans a wrong operation, such as converting tonne-km to tonnes or comparing two countries instead of each country’s change, the host refuses it but retains the first declaration. A corrected retry cannot recover and the answer ends partial. See `src/railway_engine/runtime/loop/planning.py` and `src/railway_engine/ask/requirements.py`. The demo uses precise wording to avoid it.
- Cross-passage quotation (R36): a sentence spanning two stored passages is cut at the passage boundary (Koralm audit, physical page 17). The earlier set B demo used a sentence within one passage (Baltic-Adriatic work plan, physical page 13 / printed 7).

Answers are written in English only. German and Hungarian sources are processed and quoted in the original language. The separate demo conversation on source attribution, cost per kilometre and quotation did not qualify: 1/3, 0/3 and 0/3 respectively.

A multi-step agent was built and tested on a separate branch on 15 and 16 December and is not in this release. It chooses its own searches, data series and calculations, and it answered several open questions with correct figures. It was held back because 5 of its 45 recorded test runs published something false: two named the wrong year for a largest fall, one put the wrong printed numbers into a sentence about project costs, one gave a wrong period for missing data, and one printed quoted text as a page number. The checks proved that the values came from a source, but not that the sentence used them correctly. No whole test conversation passed.

Additional limits are incomplete historical exposure proof, assisted reference
labels, unknown answerability, a small parsing sample and attack cohort, pending
human judge agreement and safety review, and no end-to-end disclosure proof.
The frozen-runtime measured comparison is published above. A passing second-device demo remains unconfirmed.
