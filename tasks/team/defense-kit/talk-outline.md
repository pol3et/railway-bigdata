# Talk outline: 15 minutes, 16 December

Use [what we defend](what-we-defend.md), [why an LLM](why-an-llm.md) and
[the results report](../../../docs/defense/REPORT.md). Replace a slot only from
its named evidence source. Pending measurements remain pending in speech.
Owners below are presentation assignments, not completed contribution claims.

| Part | Minutes | Speaker | Point and evidence |
|---|---:|---|---|
| User and choice of approach | 1.5 | Nikita | The briefing decision; compare rules, dashboards and classical ML using the three reference families. Measured examples: <<RUN1:rationale_examples>>. |
| System and autonomy | 2 | Nikita | Model interpretation, deterministic facts and scoped tools. Show the phase-specific tool counts in Autonomy, not the number of schema files. |
| Labels and fair evaluation | 2.5 | Andrey | Confirmed and excluded cases, assisted label provenance and unresolved exposure audit. Human judge agreement: <<RUN1:judge_agreement>>. |
| Results | 2 | Nikita | Three arms on the same pins; quality <<RUN1:quality_by_arm>>, validity <<RUN1:validity>>, cost/latency <<RUN1:cost_latency>>. This is a declared guard ablation, not an after-fixes score. |
| Documents and safety | 2 | Lev | Page-linked reads and parsing limits <<RUN1:parsing>>; named guards, attack delivery and clean-task damage <<RUN1:attack_comparison>>. Distinguish tests from live outcomes. |
| Live demo | 4 | Nikita drives; Andrey reads | Follow the timed script: statistics, source, pending edit, human acceptance, audit page, reload, model and cost. Outcome <<RUN1:demo_outcome>>. |
| Limits and contributions | 1 | All | State the board's six known limits and each person's confirmed contribution. Freeze revision <<RUN1:freeze_revision>>. |

If time runs short, reduce the document question rather than omitting limits.
Use the [acceptance script](../../../tests/acceptance/demo/DEMO_SCRIPT.md) for
exact questions, reload preconditions and checks. A script is not a passing run.
Show only behavior reproduced on the selected live profile; a scripted replay
must say that no real model interpreted its questions.

## If the live demo fails

Decide within 20 seconds, identify the failure plainly and switch to the checked
offline recording of the same steps. State the recording's model and revision.
Recording link and offline playback check: <<RUN1:backup_recording>>. If no checked
recording exists, show saved evidence and describe its limits; do not imply it is
live. Rehearsal and second-device result: <<RUN1:rehearsal>>.

## Rehearsal checks

Each person answers across topics using [likely questions](likely-questions.md).
Check spoken numbers against the report, rehearse rejection as well as acceptance,
and confirm source pages open. Do not promise export approval: export and public
publishing are absent. Record the actual elapsed demo time and unresolved failures.
