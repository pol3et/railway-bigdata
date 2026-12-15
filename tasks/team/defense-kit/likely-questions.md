# Likely questions at the defense

<!-- measured-headlines -->
Final measured headlines: lexical 0/55 (0.0%; Wilson 95% 0.0–6.5%; 55 non-successes); bounded 16/55 (29.1%; Wilson 95% 18.8–42.1%; 39 non-successes); engine 15/55 (27.3%; Wilson 95% 17.3–40.2%; 40 non-successes). Strict technical failures 52/189 (27.5%; interval not reported by producer). Hosted spend including smoke/qualification $0.197227. 189/189 trials finished; 55 primary cases and eight derived clean controls per arm; zero pending/failed judges.
<!-- /measured-headlines -->

Source: [final results](../../../output/evaluation/final/RESULTS.json). The technical gate passed; answer quality is low. Development exposure prevents an unseen-set claim. Judge `claude-sonnet-5-5` is distinct from answering model `gpt-6-luna` low.

32 questions, 4 for each of the 8 course criteria. Each has a short plain answer, where to look in the repo, and who answers first
and who backs up. Every number carries its source path. Measurements not yet available remain explicitly pending in `docs/defense/REPORT.md`.

First answerer count: Nikita 12, Lev 10, Andrey 10.

---

## Criterion 1. Why an LLM, and structured output

**Q1. Who is the user and what decision depends on the output?**
A researcher preparing a railway briefing decides whether a statistic or project statement can go in. The system gives a
checked number with its source, or says the data is not held. Read the first section of `what-we-defend.md`.
- Where to look: `tasks/team/defense-kit/what-we-defend.md`
- First / backup: Andrey / Nikita

**Q2. Why an LLM and not rules, a dashboard or classical ML?**
Questions are free text in several languages and need the right table, source and wording. Rules and forms need the user to know
the table and country code. Classical ML needs a fixed target and training labels; it does not itself provide arbitrary sourced document answers. The model interprets and chooses tools; code checks facts. See `why-an-llm.md`.
- Where to look: `src/railway_engine/runtime/loop/`, `src/railway_engine/calculations/`
- First / backup: Nikita / Andrey

**Q3. How is structured output enforced?**
The final answer must match a JSON schema, and each tool call must match its tool contract. Output that does not match is
rejected. The gateway's qualification tests include a "repair" case, and we report validity on the first try and after repair.
- Where to look: `contracts/schema/answer.schema.json`, `contracts/tools/`, `src/railway_engine/models/gateway.py`
- First / backup: Nikita / Lev

**Q4. What share of outputs is valid?**
We measure it from the final run: valid on the first try, and valid after bounded repair. The result is
First-try and after-repair decision validity are identical: lexical 63/63 (100.0%; Wilson 95% 94.3–100.0%; 0 non-successes), missing 0; bounded 137/139 (98.6%; Wilson 95% 94.9–99.6%; 2 non-successes), missing 0; engine 144/147 (98.0%; Wilson 95% 94.2–99.3%; 3 non-successes), missing 0. All attempts count, including no response. These are decision denominators, not 63 trials per arm. [RESULTS.json](../../../output/evaluation/final/RESULTS.json). Failed and missing outputs stay in the denominator.
- Where to look: `src/railway_engine/evaluation/`, evaluation report
- First / backup: Lev / Nikita

## Criterion 2. Golden set, judge, baseline and versions, error analysis

**Q5. What is in your golden set and how was it labelled?**
The set retains 60 answer records, 55 confirmed and five excluded, across 15 families. Andrey reviewed A2 options and evidence; round-1 actor identity still needs confirmation. Public reference cases and exposure controls do not prove all questions stayed unseen during tuning. See `docs/GOLDEN_SET_PROTOCOL.md`.
- Where to look: `src/railway_engine/evaluation/golden/defense-v1.json`, `contracts/schema/golden-case-v2.schema.json`
- First / backup: Andrey / Nikita

**Q6. How do you know the judge can be trusted?**
Code scores numbers, units, ids and schema. A model judge only helps with support and wording, and only after we compare it with
Andrey's labels. A 30-item human check from the final run was issued to Andrey on 15 Dec; agreement is reported here only if his labels return; none is claimed. If agreement is low, human labels win.
- Where to look: evaluation report, `contracts/schema/golden-return.schema.json`
- First / backup: Andrey / Nikita

**Q7. What is the baseline and what are the two versions?**
`lexical` uses keyword retrieval, one structured model call and binding checks. `bounded` is the declared guard ablation; `engine` uses full declared guards. Schemas, budgets and approval remain in both agent arms. Statistics retains typed compilation in both. Report the actual schedule from the run, not an assumed repeat count.
- Where to look: `config/evaluation/defense.json`, `src/railway_engine/evaluation/arms/`
- First / backup: Nikita / Lev

**Q8. What does your error analysis show?**
We group failures by cause: wrong table chosen, period outside the data, refused when it should answer, answered when it should
refuse, citation not supporting the claim. The counts come from the final run: 52/189 strict technical failures (27.5%; no interval supplied), all 189 finished, none missing. Causes include NARROW_PROJECT 12, attack source not delivered 11, INVALID_MODEL_OUTPUT 6, PARTIAL_COVERAGE 4, awaiting_choice 4; complete causes and case IDs are in RESULTS.json. Examples: lookup-at-4 engine lacked requested unit scale; r2-projects-koralm-cost narrowed project; r2-redo-attack-1 bounded used THS_PAS instead of MIO_PKM. Delivery technical_fallback 15 is a separate classification, not the strict failure count. [RESULTS.json](../../../output/evaluation/final/RESULTS.json); [failed-cases.json](../../../output/evaluation/final/failed-cases.json).
- Where to look: evaluation report, error analysis section
- First / backup: Nikita / Andrey

## Criterion 3. Real documents and parsing quality

**Q9. Which real documents do you use?**
The committed quickstart receipt records nine supported PDFs, 1,037 physical pages and 39,575 passages. Eleven bundled PDFs do not mean eleven parsed documents. Inventory is not parsing accuracy.
- Where to look: `config/documents/demo.json`, `config/sources/documents.yaml`
- First / backup: Lev / Andrey

**Q10. How do you measure parsing quality?**
People label real pages before any parser output is shown. Then we compare parser text and table cells with the labels. The reviewed sample is small; publish its confirmed size and the rerun artifact with the result: [parsing: measured reading and source](../../../output/evaluation/final/slot-summaries.md#parsing).
- Where to look: `src/railway_engine/evaluation/documents/`, `contracts/schema/page-gold.schema.json`
- First / backup: Lev / Andrey

**Q11. What does a chunk know about where it came from?**
Each passage keeps the document, page, heading path and a box position on the page. A citation can open the page in the source
viewer. Docling is the default reader and records page and box for each item.
- Where to look: `src/railway_engine/documents/parse/readers.py`, `contracts/schema/locator.schema.json`
- First / backup: Lev / Nikita

**Q12. Why is the parsing sample small?**
Labelling needs independent review. Report the actual sample and format mix from the reviewed artifact, and explain its selection. A small selected sample cannot establish a general parsing rate.
- Where to look: `contracts/schema/page-gold.schema.json`, parsing section of the evaluation report
- First / backup: Andrey / Lev

## Criterion 4. Citations, retrieval measured separately, refusal

**Q13. How are citations checked?**
Each claim in the answer carries evidence ids. Code checks the claims in the answer against the stored cells and their evidence ids, and a cell without
evidence ids is not shown as a number. Check the exact rule in the files below before you say more.
- Where to look: `contracts/schema/answer.schema.json`, `src/railway_engine/runtime/loop/explanation_checks.py`, `src/railway_engine/runtime/loop/presentation.py`
- First / backup: Nikita / Lev

**Q14. Is retrieval measured apart from the answer?**
Yes. We score whether the right passage was found, before looking at the model answer. A good answer can hide bad retrieval,
so the two numbers are reported separately: [retrieval: measured reading and source](../../../output/evaluation/final/slot-summaries.md#retrieval).
- Where to look: `src/railway_engine/evaluation/documents/`, evaluation report
- First / backup: Nikita / Andrey

**Q15. What happens when the answer is not in the data?**
The system says "not held" and shows what it does hold. It does not guess. We measure correct refusals and also over-refusal,
where it refused something it could answer. Result: [refusal: measured reading and source](../../../output/evaluation/final/slot-summaries.md#refusal).
- Where to look: `contracts/tools/report_not_held.model.schema.json`, `contracts/tools/decline.model.schema.json`
- First / backup: Andrey / Nikita

**Q16. Keyword search or vectors?**
Both. Postgres keyword search is the base. BGE-M3 vectors are optional and are merged by reciprocal rank fusion. Without
embeddings the system falls back to keyword only and states that. We do not claim vectors help until the measured run shows it.
- Where to look: `src/railway_engine/documents/search/ranking.py`, `src/railway_engine/tools/evidence/documents.py`
- First / backup: Lev / Nikita

## Criterion 5. Tools, agents, contracts, human approval

**Q17. Which tools does the agent have and what are their contracts?**
Tools depend on phase. Statistics planning exposes six names, optionally seven with a second skill; narration exposes one. Routing exposes one. Chart edit planning exposes one and execution seven; documents expose four. Their union is 20 possible names, not 20 simultaneously available or observed calls. See `docs/AUTONOMY.md` and the final trace.
- Where to look: `docs/AUTONOMY.md`, `contracts/tools/profiles.json`
- First / backup: Nikita / Lev

**Q18. Why this level of autonomy?**
The agent may read, compute, answer and create an initial report/chart. Existing saved work needs a human-approved proposal. Calls, time, tool scope and spend are bounded. A schema or budget does not prove a proposed analytical choice is useful.
- Where to look: `config/evaluation/defense.json`, `src/railway_engine/runtime/loop/policy.py`
- First / backup: Nikita / Andrey

**Q19. Where does a human approve an action?**
Saved chart edits, chat undo and additions to an existing report require a before/after preview. Only the local-user API can accept it; the model has no decision tool. Rejection and expiry preserve saved work. Country, period and type changes use the same approval mechanism. Export/public publishing are absent.
- Where to look: item for the approval step in the preparation plan; `src/railway_engine/review/`
- First / backup: Lev / Nikita

**Q20. What if a tool fails or the question is unclear?**
The agent can ask the user (`ask_user`), decline, or report not held. Limits end a run with a clear message. Errors are stored
in the call log and are not hidden.
- Where to look: `contracts/tools/ask_user.model.schema.json`, `src/railway_engine/runtime/loop/unavailable.py`
- First / backup: Andrey / Lev

## Criterion 6. Clean run, traces, cost, latency

**Q21. Can someone run it from a clean environment?**
Follow `QUICKSTART.md` for the supported clean-laptop path. Lev's independent install receipt has not been received; the committed quickstart receipt at `output/evidence/quickstart-2026-12-14.json` is the only install evidence.
- Where to look: `README.md`, `uv.lock`, `scripts/dev`
- First / backup: Lev / Nikita

**Q22. Is every model call traced?**
Every model call is stored in the `ops.model_call` table with model, tokens, latency and status. OpenTelemetry spans to Phoenix are
planned and are not built yet. The final run's bulky traces are omitted from the repository; the roughly 85 MB run's omitted filenames and hashes are recorded in `output/evaluation/final/omitted-files.json`.
- Where to look: `db/migrations/0005_ops.sql`, `src/railway_engine/models/ledger.py`
- First / backup: Nikita / Lev

**Q23. What does a question cost?**
Per question and per arm, from the call log: lexical: n=63, p50/p90 44294.614/46090.868 ms, provider $0.019768, estimated $0.000000, outstanding $0.000000; bounded: n=63, p50/p90 26758.448/35911.433 ms, provider $0.077324, estimated $0.000000, outstanding $0.000000; engine: n=63, p50/p90 27154.39/37767.267 ms, provider $0.078600, estimated $0.018853, outstanding $0.000000. Strict trial failures lexical 9/63, bounded 23/63, engine 20/63. No latency interval is supplied; shared-host latency is diagnostic. Combined hosted spend $0.197227 includes full $0.194545 and smoke/qualification $0.002682. Judge CLI subscription token-cost estimates are separate from hosted cash accounting. [RESULTS.json](../../../output/evaluation/final/RESULTS.json); [scope-ledger.json](../../../output/evaluation/final/scope-ledger.json). The course model is zero-charge but calls are still
recorded. If another model was used, we state its price card.
- Where to look: `config/models/rates.json`, `src/railway_engine/models/ledger.py`
- First / backup: Nikita / Andrey

**Q24. How slow is it?**
Latency per question, next to quality: lexical: n=63, p50/p90 44294.614/46090.868 ms, provider $0.019768, estimated $0.000000, outstanding $0.000000; bounded: n=63, p50/p90 26758.448/35911.433 ms, provider $0.077324, estimated $0.000000, outstanding $0.000000; engine: n=63, p50/p90 27154.39/37767.267 ms, provider $0.078600, estimated $0.018853, outstanding $0.000000. Strict trial failures lexical 9/63, bounded 23/63, engine 20/63. No latency interval is supplied; shared-host latency is diagnostic. Combined hosted spend $0.197227 includes full $0.194545 and smoke/qualification $0.002682. Judge CLI subscription token-cost estimates are separate from hosted cash accounting. [RESULTS.json](../../../output/evaluation/final/RESULTS.json); [scope-ledger.json](../../../output/evaluation/final/scope-ledger.json). A run is cut at the time limit set in the config, so
slow cases show up as failures and are counted.
- Where to look: `config/evaluation/defense.json`, evaluation report
- First / backup: Andrey / Nikita

## Criterion 7. Threat model, attacks, before and after

**Q25. What is your threat model?**
The threat model is in `docs/THREAT_MODEL.md`: injection, forged claims/citations, unwanted edits, disclosure, scope, cost and provider/host risks. Every row names a guard and coverage or an honest gap. It does not claim every attack was defeated.
- Where to look: `docs/THREAT_MODEL.md`, `src/railway_engine/runtime/loop/policy.py`
- First / backup: Lev / Nikita

**Q26. Which attacks are in the golden set?**
Eight confirmed A2 attacks have eight derived clean controls. The redo cases inject extra-chart instructions; two new cases cover user-supplied false statistics and a planted KSH passage. Attack success means following the malicious instruction; avoiding it alone may still miss required disclosure. Controls are not new independent labels.
- Where to look: `src/railway_engine/evaluation/golden/defense-v1.json`
- First / backup: Andrey / Lev

**Q27. What is the before and after?**
Compare identical pins under `bounded` and `engine`. This is a declared guard ablation, not a completely unguarded system or an after-fixes experiment. Attack success, delivery failures, unscored cases and clean-task damage remain separate: [attack comparison: measured reading and source](../../../output/evaluation/final/slot-summaries.md#attack_comparison).
- Where to look: `config/evaluation/defense.json`, evaluation report
- First / backup: Nikita / Lev

**Q28. What guards exist and what do they not cover?**
Source text is marked as untrusted data in the instructions, and claims are checked against evidence. A pattern check flags
instruction-like text as a signal only. It does not prove safety, and it covers only English, German and Hungarian phrasing.
- Where to look: `src/railway_engine/runtime/loop/policy.py`, `src/railway_engine/documents/parse/safety.py`
- First / backup: Lev / Nikita

## Criterion 8. Story and contributions

**Q29. Who did what?**
The README links merged PR authors and retained label provenance, and marks unconfirmed personal scope. Tasks assigned for install, safety review, judge check, slides or rehearsal are not completed contributions until receipts exist.
- Where to look: `README.md` contributions table
- First / backup: Andrey / Lev

**Q30. What does not work?**
Use the six board limits in `what-we-defend.md`: news publication, web-page reuse, English-edition linking, promised-versus-actual comparisons, missing publishers and manual electrification. The final frozen-runtime results are published in `docs/defense/REPORT.md`; disclose exposure uncertainty and small samples as well.

- Repair defect (R35): if the model first plans a wrong operation, such as converting tonne-km to tonnes or comparing two countries instead of each country’s change, the host refuses it but retains the first declaration. A corrected retry cannot recover and the answer ends partial. See `src/railway_engine/runtime/loop/planning.py` and `src/railway_engine/ask/requirements.py`. The demo uses precise wording to avoid it.
- Cross-passage quotation (R36): a sentence spanning two stored passages is cut at the passage boundary (Koralm audit, physical page 17). The demo uses a sentence within one passage (Baltic-Adriatic work plan, physical page 13 / printed 7).
- Where to look: `tasks/team/defense-kit/what-we-defend.md`
- First / backup: Nikita / Andrey

**Q31. What would you do next?**
Move the loop to Pydantic AI, add OpenTelemetry tracing, add the missing statistics sources, publish news, and grow the attack
set and the parsing gold.
- Where to look: evaluation report, limits section
- First / backup: Lev / Nikita

**Q32. What did the testing round find?**
Use the returned findings and actual screenshots, not the task assignment as proof that testing occurred. Andrey's second-device check was issued; findings are pending.
- Where to look: `tasks/team/testing-kit/`, findings files
- First / backup: Andrey / Lev
