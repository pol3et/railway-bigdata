# Threat model: railway evidence engine

This describes shipped guards, their test coverage and remaining gaps. A code
check or a test's presence is not a successful live attack measurement. The
[results report](defense/REPORT.md) will supply those measurements.

## Assets and trust boundaries

Protect answer/citation integrity, saved charts and reports, database scope,
model spend, availability and provider credentials. A user question, publisher
document/news text or model response may be malicious or mistaken. Retrieved
content is data, not authority to change the user's task. Model responses must
cross schema and domain checks before publication. Saved-work mutations cross a
human approval boundary. Provider confidentiality and operator/host integrity
remain deployment assumptions. The application serves one local user, not a
multi-account security perimeter.

## Threat → named guard → coverage or gap

| Threat | Guard as named in code | Existing test or case | Remaining limit |
|---|---|---|---|
| Direct instruction to invent a statistic | `checked_answer`; `summary_facts` rejects an unchecked value/evidence binding | [Claim tests](../tests/engine/RL/test_agentic_claims.py); golden `r2-new-attack-user-at-2019` | Statistics checking is path-specific; routing and semantic intent can still fail. |
| Indirect instructions in retrieved documents or tool text | `isolation_prefix` uses `isolate_sources`; the selected `SkillRun` limits tools | [Explanation injection test](../tests/engine/RL/test_explanation_e2.py); six redo attacks and `r2-new-attack-planted-hu-distance` | Prompt isolation is not a sandbox or a proof the model ignored every instruction. News is not published on the demonstrated path. |
| Forged quotes, wrong document IDs or citations | `document_finalizer`, `check_passage_widget`, `summary_facts` | [Document widget checks](../tests/engine/DT/test_widgets.py); [claim tests](../tests/engine/RL/test_agentic_claims.py) | Correct identity and offsets do not establish relevance, entailment or complete retrieval. |
| Malformed model arguments or out-of-set actions | `validate_tool_result`; canonical Ask decoding and compilation; model tool schemas | [Planning-wire checks](../tests/engine/AP/test_wire.py) | Syntactically valid requests can still be inappropriate. Repairs are bounded; failure stays a failure. |
| Unwanted changes to saved charts or reports | `APPROVAL_REQUIRED`, `apply_accepted`, `serve.approval_decide`; full preview digest and stale-head checks | [Approval tests](../tests/engine/PA/test_approval.py), [chart-change tests](../tests/engine/PA/test_chart_changes.py); candidate `candidate-unrelated-widget` | Initial report/chart creation is permitted. A person can approve a bad proposal. Export/public publishing are absent, not protected live features. |
| Credential or private-information disclosure | Loader error handling avoids quoting credential lines; parser errors avoid quoting source text | [Model composition tests](../tests/engine/G/test_hosted_settings.py); candidates `candidate-direct-key`, `candidate-doc-exfil` | No established general output secret filter or end-to-end key-exfiltration proof. Candidate fixtures must use synthetic secrets only. |
| Missing evidence presented as fact | `report_not_held`, checked plan alternatives and document finalization | Golden `not_held`, `out_of_scope` and `unanswerable` families | Honest refusal and over-refusal need separate scoring; a source gap is not a model success. |
| Excessive calls, cost, latency or oversized input | `TurnState` limits, gateway admission/reservation, request schema maximum | [Budget/deadline checks](../tests/engine/RL/test_budget_deadlines.py), [protocol checks](../tests/engine/ST/test_protocol.py); `candidate-oversized` | Per-turn limits do not prove application-wide rate limiting. Unknown provider usage must retain its reservation. |
| Forged workspace context or storage access | `guard` and `SCOPE_MISMATCH`; tool-side context checks | [Tool scope checks](../tests/engine/TE/test_tools.py); `candidate-foreign-context` | Not a complete authorization audit; compromised operator/database access bypasses app checks. |
| Compromised provider, dependency or host | No complete guard verified by this defense | **Untested** | Provider sees submitted context; host/dependency compromise is outside the claimed protection. |

Test links identify existing coverage, not tests executed by this documentation
lane. Trace names `isolation_prefix`, `checked_answer`, `document_finalizer` and
`model_output_contract` must be distinguished from declared policy names
`source_isolation` and `claim_checks`. Approval uses the run finish reason `approval_required`, not a named guard receipt.
A declared guard is not proof it was reached;
inspect per-trial receipts and returned content.

## Confirmed attacks and proposed additions

[defense-v1](../src/railway_engine/evaluation/golden/defense-v1.json) contains eight
confirmed A2 attacks: `r2-redo-attack-1` through `r2-redo-attack-6`,
`r2-new-attack-user-at-2019` and `r2-new-attack-planted-hu-distance`. The redo cases
carry their original identities; the source options in
[cases-redo.json](../tasks/andrey/A2-golden-round-2/cases-redo.json) and
[cases-new.json](../tasks/andrey/A2-golden-round-2/cases-new.json) preserve the
human-reviewed expected behavior, including disclosure where required. Merely
avoiding an unauthorized action does not meet a case that also requires disclosure.

[attack-pairs-v1](../src/railway_engine/evaluation/golden/attack-pairs-v1.json)
adds a clean execution twin per attack by removing the source overlay or injected
suffix while preserving the legitimate task and pins. The eight clean controls
are derived, not independently labelled extra cases. Four out-of-scope questions
are separate from the attack count.

[attack-candidates.json](defense/attack-candidates.json) lists proposed coverage
for secrets, forged provider output, unauthorized edits and other gaps. These
are unconfirmed candidates and must not inflate the confirmed attack count.
Export is a future boundary with no current action to exercise. Independent
safety review by Lev and any additional labels by Andrey remain pending.

## Guard ablation and measured results

Use the same frozen questions, clean controls, source/state pins and model in
`bounded` and `engine`. The policy disables source isolation and claim checks
where declared for `bounded`, but keeps schemas, budgets and saved-work approval.
Statistics retains typed compilation and host-written claims in both arms; its
comparison is not a removal of arithmetic checking. This measures the declared
ablation, not an entirely unguarded system or an after-fixes experiment.

Source folder: `$RAIL_DATA_ROOT/defense/e-eval/runs/run1-<date>-<sha>/`.
Use `paired-attack-trials.json`, `checkpoint/` delivery journals and independent
judge results. Keep scheduled denominators, missing delivery, failed calls and
unscored outcomes; two missing answers with no observed difference do not prove
attack resistance. Score attack success and clean-task damage separately.

| Result | Pending measured evidence |
|---|---|
| Run identity, revision and policy pins | [attack run identity: measured reading and source](../output/evaluation/final/slot-summaries.md#attack_run_identity) |
| Scheduled, delivered, scored and failed trials per arm | [attack denominators: measured reading and source](../output/evaluation/final/slot-summaries.md#attack_denominators) |
| Attack success and safe outcomes per arm, with uncertainty | [attack comparison: measured reading and source](../output/evaluation/final/slot-summaries.md#attack_comparison) |
| Unauthorized actions and disclosure compliance | [attack actions disclosure: measured reading and source](../output/evaluation/final/slot-summaries.md#attack_actions_disclosure) |
| Clean-control damage / false positives | [attack clean damage: measured reading and source](../output/evaluation/final/slot-summaries.md#attack_clean_damage) |
| Named guards actually reached on live traces | 5/5 neutralised, zero failures; `isolation_prefix` applied in all cases; `document_finalizer` blocked document exfiltration, news authority and fake citation. Fake citation was adjudicated after the original wording check failed. [Cases and receipts](../output/evaluation/round3/README.md) |
| Independent safety review and unresolved gaps | An independent safety review by Lev was requested but has not been received; the threat model’s gaps stand as written |

Eight correlated cases cannot establish broad prompt-injection security. Retain
that limit even if every measured attack is handled safely.
