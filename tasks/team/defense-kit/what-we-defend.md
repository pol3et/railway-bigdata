# What we defend on 16 December

A researcher preparing a European railway briefing asks whether a statistic or
project statement has enough evidence to include. We return held evidence with
checked numbers or quotations, or explain what is missing. Read
[why an LLM](why-an-llm.md) for the alternatives and reference examples.

## What ships

```mermaid
flowchart LR
    RAW[Unchanged captures] --> DB[(Postgres evidence)]
    DB --> TOOLS[Tools scoped to the selected skill]
    TOOLS --> LOOP[Bounded agent loop]
    LOOP --> ANS[Checked answer and source links]
    ANS --> WEB[Chat, saved charts and approval preview]
```

The model interprets language and chooses permitted tools. Code executes
statistics plans, arithmetic, quote checks and saved-work permissions. Raw
captures retain content hashes. Search can use keyword retrieval and available
vectors; do not claim vector coverage without the run's retrieval evidence.
The actual model-visible tools and approval boundary are in
[Autonomy](../../../docs/AUTONOMY.md).

Merged delivery includes saved-work approval (#7), comparison and blind judging
(#8, #10), document coverage (#9), label confirmation fixes (#11), chart sources
and the demo harness (#12), visible model/cost and guard names (#13), evaluation
alignment (#14), document-query and hosted-plan repairs (#15, #16), team boards
and the course-model task (#17, #18, #21), clean-start fixes (#19), and approved
country, period and chart-type edits (#20). These are implementation milestones,
not proof that every live question succeeds. PR links are in the
[README contributions](../../../README.md#contributions-and-defense-artifacts).

## Evidence and measurement

The engine answers from accepted Eurostat and KSH statistics and stored document
passages. The committed [quickstart receipt](../../../output/evidence/quickstart-2026-12-14.json)
records nine supported PDFs, 1,037 physical pages and 39,575 passages; the bundle's
eleven PDFs are not eleven successfully parsed reports. These are inventory
counts, not extraction accuracy or answer-quality scores.

The [protocol](../../../docs/GOLDEN_SET_PROTOCOL.md) records 55 confirmed cases,
five excluded records and a separate relevance pair. It also explains the
unresolved held-out audit. Eight attacks have eight derived clean controls.

[Evaluation](../../../docs/EVALUATION.md) compares `lexical` (keyword retrieval,
one structured model call and binding checks), `bounded` (declared guard
ablation) and `engine` (full declared guards). Statistics retains typed execution
in both agent arms. This is an ablation, not a before/after-fixes experiment.
The independent judge still needs a real A5 human-agreement result.

All measured defense claims come from [REPORT.md](../../../docs/defense/REPORT.md):
quality <<RUN1:quality_by_arm>>, first-try/repair validity <<RUN1:validity>>,
guard effectiveness <<RUN1:attack_comparison>>, human agreement
<<RUN1:judge_agreement>>, cost/latency <<RUN1:cost_latency>>. Unfilled slots are
pending evidence and must not be spoken as results. Scripted runs establish
mechanics only; earlier live QA is not the full frozen comparison.

## Demo story

Follow the [timed acceptance script](../../../tests/acceptance/demo/DEMO_SCRIPT.md):
show a comparison and its original cell; propose an index edit and accept its
preview; open a stored audit quotation and physical page; reload the report;
show the selected model and cost. Approval leaves saved work unchanged until a
person accepts. Broad chart edits shipped, but a passing second-device rehearsal
must be supplied separately. Demo outcome: <<RUN1:demo_outcome>>.

## Known limits

These match the [board limits](../../../docs/status.json); planned work is not shipped evidence.

- News is captured but not yet published for search; parser integration remains open.
- Search results replay, but discovered web pages are not captured for later reuse.
- English documents and language-aware search exist; publisher English editions are not linked or preferred.
- Checked quotes and project links exist; promised-versus-actual claim-to-statistic comparisons do not yet ship.
- Statistik Austria, World Bank and UIC collectors do not feed the answering catalogue.
- The Eurostat electrification profile is manual; acceptance and scheduling are pending.

Additional defense limits: parsing labels cover a small sample; no completed full
live comparison, human judge agreement or independent safety review is asserted
here. The application has one local user, no public export/publish feature and
no demonstrated end-to-end secret-exfiltration defense. Quote identity checks do
not prove entailment. See [the threat model](../../../docs/THREAT_MODEL.md).
