# Talk outline: 15 minutes, 16 December

<!-- measured-headlines -->
Final measured headlines: lexical 0/55 (0.0%; Wilson 95% 0.0–6.5%; 55 non-successes); bounded 16/55 (29.1%; Wilson 95% 18.8–42.1%; 39 non-successes); engine 15/55 (27.3%; Wilson 95% 17.3–40.2%; 40 non-successes). Strict technical failures 52/189 (27.5%; interval not reported by producer). Hosted spend including smoke/qualification $0.197227. 189/189 trials finished; 55 primary cases and eight derived clean controls per arm; zero pending/failed judges.
<!-- /measured-headlines -->

Source: [final results](../../../output/evaluation/final/RESULTS.json). The technical gate passed; answer quality is low. Development exposure prevents an unseen-set claim. Judge `claude-sonnet-5-5` is distinct from answering model `gpt-6-luna` low.

Use [what we defend](what-we-defend.md), [why an LLM](why-an-llm.md) and
[the results report](../../../docs/defense/REPORT.md). Replace a slot only from
its named evidence source. Pending measurements remain pending in speech.
Owners below are presentation assignments, not completed contribution claims.

| Part | Minutes | Speaker | Point and evidence |
|---|---:|---|---|
| User and choice of approach | 1.5 | Nikita | The briefing decision; compare rules, dashboards and classical ML using the three reference families. Measured examples: [rationale examples: measured reading and source](../../../output/evaluation/final/slot-summaries.md#rationale_examples). |
| System and autonomy | 2 | Nikita | Model interpretation, deterministic facts and scoped tools. Show the phase-specific tool counts in Autonomy, not the number of schema files. |
| Labels and fair evaluation | 2.5 | Andrey | Confirmed and excluded cases, assisted label provenance and unresolved exposure audit. A 30-item human check from the final run was issued to Andrey on 15 Dec; agreement is reported here only if his labels return; none is claimed. |
| Results | 2 | Nikita | Three arms on the same pins; quality lexical 0/55 (0.0%; Wilson 95% 0.0–6.5%; 55 non-successes); bounded 16/55 (29.1%; Wilson 95% 18.8–42.1%; 39 non-successes); engine 15/55 (27.3%; Wilson 95% 17.3–40.2%; 40 non-successes). Zero pending/failed judges per arm. End-to-end quality is low; engine content-only credit is 18/55, distinct from its 15/55 end-to-end score. [RESULTS.json](../../../output/evaluation/final/RESULTS.json), validity First-try and after-repair decision validity are identical: lexical 63/63 (100.0%; Wilson 95% 94.3–100.0%; 0 non-successes), missing 0; bounded 137/139 (98.6%; Wilson 95% 94.9–99.6%; 2 non-successes), missing 0; engine 144/147 (98.0%; Wilson 95% 94.2–99.3%; 3 non-successes), missing 0. All attempts count, including no response. These are decision denominators, not 63 trials per arm. [RESULTS.json](../../../output/evaluation/final/RESULTS.json), cost/latency lexical: n=63, p50/p90 44294.614/46090.868 ms, provider $0.019768, estimated $0.000000, outstanding $0.000000; bounded: n=63, p50/p90 26758.448/35911.433 ms, provider $0.077324, estimated $0.000000, outstanding $0.000000; engine: n=63, p50/p90 27154.39/37767.267 ms, provider $0.078600, estimated $0.018853, outstanding $0.000000. Strict trial failures lexical 9/63, bounded 23/63, engine 20/63. No latency interval is supplied; shared-host latency is diagnostic. Combined hosted spend $0.197227 includes full $0.194545 and smoke/qualification $0.002682. Judge CLI subscription token-cost estimates are separate from hosted cash accounting. [RESULTS.json](../../../output/evaluation/final/RESULTS.json); [scope-ledger.json](../../../output/evaluation/final/scope-ledger.json). This is a declared guard ablation, not an after-fixes score. |
| Documents and safety | 2 | Lev | Page-linked reads and parsing limits [parsing: measured reading and source](../../../output/evaluation/final/slot-summaries.md#parsing); named guards, attack delivery and clean-task damage [attack comparison: measured reading and source](../../../output/evaluation/final/slot-summaries.md#attack_comparison). Distinguish tests from live outcomes. |
| Live demo | 4 | Nikita drives; Andrey reads | Follow the five-step script: passenger chart and source, index and approval, undo, freight comparison, then freight ranking. Three whole runs qualified. The separate source attribution, cost per kilometre and quotation conversation did not qualify (1/3, 0/3, 0/3). Second-device access remains unmeasured. |
| Limits and contributions | 1 | All | State the board's six known limits and each person's confirmed contribution. Freeze revision [freeze revision: measured reading and source](../../../output/evaluation/final/slot-summaries.md#freeze_revision). |

Use the [acceptance script](../../../tests/acceptance/demo/DEMO_SCRIPT.md) for exact questions, clicks and expected values. Widen the conversation panel to about 660 pixels at 1920×1080 to avoid cut lines. Show only behavior reproduced on the selected live profile.

## If the live demo fails

Identify the failure plainly and switch to the checked five-step recording. State that it is a recording and name the model and frozen revision. Made on 16 Dec, it runs 3:32 at normal speed or 1:46 at double speed. The team keeps it outside the repository. The team rehearsal was scheduled for 15 Dec at 13:00 UTC; notes are not recorded here. Andrey's second-device check was issued; findings are pending.

## Rehearsal checks

Each person answers across topics using [likely questions](likely-questions.md).
Check spoken numbers against the report and confirm source citations open. Do not promise export approval: export and public
publishing are absent. Record the actual elapsed demo time and unresolved failures.
