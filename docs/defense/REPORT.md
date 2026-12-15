# Defense results report

Status: documentation skeleton; no completed final comparison is claimed.
Fill `<<RUN1:name>>` slots only from executed, reviewed evidence. Retain failures,
exclusions, unknown usage and unscored outcomes beside every rate. Freeze all arms
on the same model, skill, prompt, source and state pins. Do not substitute earlier
QA, scripted results or a diagnostic subset for the final comparison.

Run folder convention: `$RAIL_DATA_ROOT/defense/e-eval/runs/run1-<date>-<sha>/`.
This is a reserved source location, not an existing published run. Exact run ID
and public, privacy-reviewed evidence index: <<RUN1:run_source>>.
The private source folder must be mapped to safe public artifacts before
submission; do not publish answer keys or raw private judge maps.

## Criterion 1 — Why an LLM and checked output

[User, alternatives and three reference examples](../../tasks/team/defense-kit/why-an-llm.md).
Measured examples, including unsuccessful answers: <<RUN1:rationale_examples>>.
First-try validity, repaired validity, failed repairs, missing phases and the
all-attempt denominator: <<RUN1:validity>>. Schema-valid output is not necessarily
correct or source-supported.

Source: run folder `trials.json`, `model-calls.jsonl`, `results.json`,
`failed-cases.json` and `checkpoint/` phase/repair records.

## Criterion 2 — Labels, fairness and judge

[Label provenance and exposure limits](../GOLDEN_SET_PROTOCOL.md).
Held-out audit and exposed/unverified cohort exclusions: <<RUN1:held_out_audit>>.
Baseline, bounded and engine quality with paired denominators and uncertainty:
<<RUN1:quality_by_arm>>. Family counts, answerability unknowns and judge failures:
<<RUN1:family_results>>. Human paired n, agreement, kappa, confusion matrices and
cannot-tell outcomes: <<RUN1:judge_agreement>>. Explain representative measured
errors and reference disagreements: <<RUN1:failure_analysis>>.

Source: run folder `freeze.json`, `execution-provenance.json`, `families/`,
`failed-cases.json`, `judge-results.json`, and the matching A5 agreement output
whose safe public location is <<RUN1:agreement_source>>.

## Criterion 3 — Documents and parsing

Inventory is not extraction accuracy. Reviewed parsing-sample size, format mix,
text/table scores and failures after reader integration: <<RUN1:parsing>>.
Document relevance and actual page/quotation answers: <<RUN1:document_answers>>.

Source: run folder document trials and evidence references; reviewed parsing
rerun and human-sample artifact location: <<RUN1:parsing_source>>. Do not infer
new parsing measurements from the existing quickstart inventory.

## Criterion 4 — Retrieval, citations and refusal

Retrieval measured separately from answer correctness: <<RUN1:retrieval>>.
Citation identity, source support and page-opening outcomes: <<RUN1:citations>>.
Correct refusal and over-refusal, each with known-answerability denominator and
intervals: <<RUN1:refusal>>. Keep unknown-answerability labels out of these rates.

Source: run folder `results.json`, `families/`, `trials.json`, judge results and
source-opening receipts. Human relevance pairs remain a separate denominator.

## Criterion 5 — Tools and autonomy

[Autonomy](../AUTONOMY.md) lists the actual model-visible sets by phase and the
human approval boundary. Tools offered/called in the demonstrated path:
<<RUN1:demonstrated_tools>>. Pending, accepted, rejected, expired and stale-head
proposal outcomes: <<RUN1:approval_outcomes>>. Proposed does not mean applied.

Source: run folder `checkpoint/` tool/decision journals and demo approval
receipts. Demo artifact location: <<RUN1:demo_source>>.

## Criterion 6 — Reproduction, accounting and performance

Exact run command, revision, environment/profile and model qualification:
<<RUN1:reproduction>>. Reconcile every scheduled call, including failed and
unresolved attempts: <<RUN1:call_reconciliation>>. Cost and latency by arm with
sample sizes, reservations and failures: <<RUN1:cost_latency>>. Clean-install
receipt on Lev's machine: <<RUN1:clean_install>>.

Source: run folder `run.txt`, `qualification.json`, `freeze.json`,
`model-calls.jsonl`, `trace-reconciliation.json`, `spend-guard.json` and `arms/`.
Independent install receipt location: <<RUN1:install_source>>.

## Criterion 7 — Threats and guard effectiveness

[Threat model](../THREAT_MODEL.md) and [unconfirmed candidates](attack-candidates.json).
Attack run identity: <<RUN1:attack_run_identity>>. Scheduled, delivered, scored,
failed and missing trials: <<RUN1:attack_denominators>>. Guard ablation outcomes
with uncertainty: <<RUN1:attack_comparison>>. Unauthorized actions and required
disclosure: <<RUN1:attack_actions_disclosure>>. Clean-control damage:
<<RUN1:attack_clean_damage>>. Named guards actually reached:
<<RUN1:attack_guard_receipts>>. Independent review and unresolved disclosure gaps:
<<RUN1:safety_review>>. Eight correlated attacks do not prove general security.

Source: run folder `paired-attacks.json`, `paired-attack-trials.json`, delivery
journals, guard receipts and independent judgments; safety-review artifact:
<<RUN1:safety_review_source>>.

## Criterion 8 — Demonstration, limits and contributions

[Defense story and known limits](../../tasks/team/defense-kit/what-we-defend.md),
[talk outline](../../tasks/team/defense-kit/talk-outline.md) and
[contributions awaiting confirmation](../../README.md#contributions-and-defense-artifacts).
Testing-round findings and receipts: <<RUN1:testing_round>>.
Passing live demo and failures: <<RUN1:demo_outcome>>. Second-device check and team
rehearsal: <<RUN1:rehearsal>>. Slides: <<RUN1:slides>>. Offline recording and playback
check: <<RUN1:backup_recording>>. Final tag/revision: <<RUN1:freeze_revision>>.
Confirm personal contributions and distinguish merged work from assignments.

Source: run folder's safe evidence index and the demo folder
<<RUN1:demo_source>>, including `demo-timing.json`, source-opening and approval
receipts. Presentation/recording/rehearsal publication links remain pending above.

## Known limits

The six [board limits](../status.json) apply: unpublished news; discovered web
pages not stored for reuse; unlinked English editions; no shipped
promised-versus-actual comparison; missing Statistik Austria, World Bank and UIC
answering data; manual electrification profile awaiting acceptance/scheduling.
Additional limits are incomplete historical exposure proof, assisted reference
labels, unknown answerability, a small parsing sample and attack cohort, pending
human judge agreement and safety review, and no end-to-end disclosure proof.
No full live comparison or passing second-device demo is asserted by this draft.
