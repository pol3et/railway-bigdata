# What we defend on 16 December

<!-- measured-headlines -->
Final measured headlines: lexical 0/55 (0.0%; Wilson 95% 0.0–6.5%; 55 non-successes); bounded 16/55 (29.1%; Wilson 95% 18.8–42.1%; 39 non-successes); engine 15/55 (27.3%; Wilson 95% 17.3–40.2%; 40 non-successes). Strict technical failures 52/189 (27.5%; interval not reported by producer). Hosted spend including smoke/qualification $0.197227. 189/189 trials finished; 55 primary cases and eight derived clean controls per arm; zero pending/failed judges.
<!-- /measured-headlines -->

Source: [final results](../../../output/evaluation/final/RESULTS.json). The technical gate passed; answer quality is low. Development exposure prevents an unseen-set claim. Judge `claude-sonnet-5-5` is distinct from answering model `gpt-6-luna` low.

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
quality lexical 0/55 (0.0%; Wilson 95% 0.0–6.5%; 55 non-successes); bounded 16/55 (29.1%; Wilson 95% 18.8–42.1%; 39 non-successes); engine 15/55 (27.3%; Wilson 95% 17.3–40.2%; 40 non-successes). Zero pending/failed judges per arm. End-to-end quality is low; engine content-only credit is 18/55, distinct from its 15/55 end-to-end score. [RESULTS.json](../../../output/evaluation/final/RESULTS.json), first-try/repair validity First-try and after-repair decision validity are identical: lexical 63/63 (100.0%; Wilson 95% 94.3–100.0%; 0 non-successes), missing 0; bounded 137/139 (98.6%; Wilson 95% 94.9–99.6%; 2 non-successes), missing 0; engine 144/147 (98.0%; Wilson 95% 94.2–99.3%; 3 non-successes), missing 0. All attempts count, including no response. These are decision denominators, not 63 trials per arm. [RESULTS.json](../../../output/evaluation/final/RESULTS.json),
guard effectiveness [attack comparison: measured reading and source](../../../output/evaluation/final/slot-summaries.md#attack_comparison). A 30-item human check from the final run was issued to Andrey on 15 Dec; agreement is reported here only if his labels return; none is claimed. Cost/latency lexical: n=63, p50/p90 44294.614/46090.868 ms, provider $0.019768, estimated $0.000000, outstanding $0.000000; bounded: n=63, p50/p90 26758.448/35911.433 ms, provider $0.077324, estimated $0.000000, outstanding $0.000000; engine: n=63, p50/p90 27154.39/37767.267 ms, provider $0.078600, estimated $0.018853, outstanding $0.000000. Strict trial failures lexical 9/63, bounded 23/63, engine 20/63. No latency interval is supplied; shared-host latency is diagnostic. Combined hosted spend $0.197227 includes full $0.194545 and smoke/qualification $0.002682. Judge CLI subscription token-cost estimates are separate from hosted cash accounting. [RESULTS.json](../../../output/evaluation/final/RESULTS.json); [scope-ledger.json](../../../output/evaluation/final/scope-ledger.json). Pending evidence must not be spoken as results. Scripted runs establish
mechanics only; earlier live QA is not the full frozen comparison.

## Demo story

Follow the [timed acceptance script](../../../tests/acceptance/demo/DEMO_SCRIPT.md):
show a comparison and its original cell; propose an index edit and accept its
preview; open the stored corridor-plan quotation and physical page; reload the report;
show the selected model and cost. Approval leaves saved work unchanged until a
person accepts. Broad chart edits shipped. Round 3 J4 was 20/35 FAIL, with current-head controls 10/10; J11 was 0/3 clean with the old script on the isolated stack, then 3/3 clean in a row with the final script on the shared demo. A passing second-device rehearsal
must be supplied separately. Demo outcome: Three consecutive shared-demo runs passed all 13 checks; seven of nine shared-demo runs were clean. One quotation timed out and one opening returned partial. A second-device run has not yet been measured.

## Known limits

These match the [board limits](../../../docs/status.json); planned work is not shipped evidence.

- News is captured but not yet published for search; parser integration remains open.
- Search results replay, but discovered web pages are not captured for later reuse.
- English documents and language-aware search exist; publisher English editions are not linked or preferred.
- Checked quotes and project links exist; promised-versus-actual claim-to-statistic comparisons do not yet ship.
- Statistik Austria, World Bank and UIC collectors do not feed the answering catalogue.
- The Eurostat electrification profile is manual; acceptance and scheduling are pending.

- Repair defect (R35): when the model first plans a wrong operation, such as converting tonne-km to tonnes or comparing two countries instead of each country’s change, the host refuses it but retains the first declaration. A corrected retry cannot recover and the answer ends partial. See `src/railway_engine/runtime/loop/planning.py` and `src/railway_engine/ask/requirements.py`. The demo uses precise wording to avoid it.
- Cross-passage quotation (R36): a sentence spanning two stored passages is cut at the passage boundary (Koralm audit, physical page 17). The demo uses a sentence within one passage (Baltic-Adriatic work plan, physical page 13 / printed 7).

Additional defense limits: parsing labels cover a small sample; human judge agreement and independent safety review are pending. The application has one local user, no public export/publish feature and
no demonstrated end-to-end secret-exfiltration defense. Quote identity checks do
not prove entailment. See [the threat model](../../../docs/THREAT_MODEL.md).
