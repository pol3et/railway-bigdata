# Likely questions at the defense

32 questions, 4 for each of the 8 course criteria. Each has a short plain answer, where to look in the repo, and who answers first
and who backs up. Every number carries its source path. Numbers not measured yet are written as
`[number from the 13 Dec run]` and are filled after the 11 and 13 Dec runs.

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
the table and country code. The model only picks tools and writes the explanation. Code does the arithmetic and checks claims.
- Where to look: `src/railway_engine/runtime/loop/`, `src/railway_engine/calculations/`
- First / backup: Nikita / Andrey

**Q3. How is structured output enforced?**
The final answer must match a JSON schema, and each tool call must match its tool contract. Output that does not match is
rejected. The gateway's qualification tests include a "repair" case, and we report validity on the first try and after repair.
- Where to look: `contracts/schema/answer.schema.json`, `contracts/tools/`, `src/railway_engine/models/gateway.py`
- First / backup: Nikita / Lev

**Q4. What share of outputs is valid?**
We measure it from the final run: valid on the first try, and valid after one repair. The result is
`[number from the 13 Dec run]`. Failed and missing outputs stay in the denominator.
- Where to look: `src/railway_engine/evaluation/`, evaluation report
- First / backup: Lev / Nikita

## Criterion 2. Golden set, judge, baseline and versions, error analysis

**Q5. What is in your golden set and how was it labelled?**
Questions with reference answers, the expected evidence and a flag for "should answer or say not held". Andrey labelled most
of them by hand, and Nikita checked each label. None is used in a prompt. Size: `[number from the 13 Dec run]`.
- Where to look: `config/eval/question-bank.jsonl`, `contracts/schema/golden-case-v2.schema.json`
- First / backup: Andrey / Nikita

**Q6. How do you know the judge can be trusted?**
Code scores numbers, units, ids and schema. A model judge only helps with support and wording, and only after we compare it with
Andrey's labels. Agreement (Cohen's kappa) is `[number from the 13 Dec run]`. If it is low, human labels win.
- Where to look: evaluation report, `contracts/schema/golden-return.schema.json`
- First / backup: Andrey / Nikita

**Q7. What is the baseline and what are the two versions?**
Baseline `lexical`: keyword search, one model call, no tools. Version 1 `bounded`: agent with tools and limits. Version 2 `engine`:
the same agent plus source isolation and claim checks. One command runs all three on the same set, three repeats each.
- Where to look: `config/evaluation/defense.json`, `src/railway_engine/evaluation/arms/`
- First / backup: Nikita / Lev

**Q8. What does your error analysis show?**
We group failures by cause: wrong table chosen, period outside the data, refused when it should answer, answered when it should
refuse, citation not supporting the claim. The counts come from the final run: `[number from the 13 Dec run]`.
- Where to look: evaluation report, error analysis section
- First / backup: Nikita / Andrey

## Criterion 3. Real documents and parsing quality

**Q9. Which real documents do you use?**
A German audit report on the Koralm railway is loaded. Other real PDFs (German, Hungarian, English reports) are being loaded
this week. We will give the final count after the loading step: `[number from the 13 Dec run]`.
- Where to look: `config/documents/demo.json`, `config/sources/documents.yaml`
- First / backup: Lev / Andrey

**Q10. How do you measure parsing quality?**
People label real pages before any parser output is shown. Then we compare parser text and table cells with the labels. The gold
is 10 pages and 37 boxes, which is small. Result: `[number from the 13 Dec run]`.
- Where to look: `src/railway_engine/evaluation/documents/`, `contracts/schema/page-gold.schema.json`
- First / backup: Lev / Andrey

**Q11. What does a chunk know about where it came from?**
Each passage keeps the document, page, heading path and a box position on the page. A citation can open the page in the source
viewer. Docling is the default reader and records page and box for each item.
- Where to look: `src/railway_engine/documents/parse/readers.py`, `contracts/schema/locator.schema.json`
- First / backup: Lev / Nikita

**Q12. Why only 10 pages in the parsing gold?**
Labelling needs people, and labelling time was short. We chose hard pages on purpose: two German, two Hungarian
tables, EU reports, a scan and a chart page. It shows where the reader fails. It does not prove a general rate.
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
so the two numbers are reported separately: `[number from the 13 Dec run]`.
- Where to look: `src/railway_engine/evaluation/documents/`, evaluation report
- First / backup: Nikita / Andrey

**Q15. What happens when the answer is not in the data?**
The system says "not held" and shows what it does hold. It does not guess. We measure correct refusals and also over-refusal,
where it refused something it could answer. Result: `[number from the 13 Dec run]`.
- Where to look: `contracts/tools/report_not_held.model.schema.json`, `contracts/tools/decline.model.schema.json`
- First / backup: Andrey / Nikita

**Q16. Keyword search or vectors?**
Both. Postgres keyword search is the base. BGE-M3 vectors are optional and are merged by reciprocal rank fusion. Without
embeddings the system falls back to keyword only and states that. We do not claim vectors help until the measured run shows it.
- Where to look: `src/railway_engine/documents/search/ranking.py`, `src/railway_engine/tools/evidence/documents.py`
- First / backup: Lev / Nikita

## Criterion 5. Tools, agents, contracts, human approval

**Q17. Which tools does the agent have and what are their contracts?**
There are 21 tool contracts. Examples: `stats_query` for structured statistics, `docs_search` and `docs_read` for documents,
`render_widget` for charts, `report_not_held` and `decline` for refusals. Each has a JSON schema for the model and for the host.
- Where to look: `contracts/tools/` (21 tools, `*.model.schema.json` and `*.host.schema.json`)
- First / backup: Nikita / Lev

**Q18. Why this level of autonomy?**
The agent chooses tools and order, but not facts. It runs inside hard limits (time, model calls, tool calls). It reads data and
cannot write or publish. Fixed code does arithmetic, and a bounded loop avoids runaway cost.
- Where to look: `config/evaluation/defense.json`, `src/railway_engine/runtime/loop/policy.py`
- First / backup: Nikita / Andrey

**Q19. Where does a human approve an action?**
Today the agent has read-only tools. Exporting or publishing a report must need human approval; that step is planned and is not
in the code yet. If it does not land before the freeze, we say so. Do not claim it.
- Where to look: item for the approval step in the preparation plan; `src/railway_engine/review/`
- First / backup: Lev / Nikita

**Q20. What if a tool fails or the question is unclear?**
The agent can ask the user (`ask_user`), decline, or report not held. Limits end a run with a clear message. Errors are stored
in the call log and are not hidden.
- Where to look: `contracts/tools/ask_user.model.schema.json`, `src/railway_engine/runtime/loop/unavailable.py`
- First / backup: Andrey / Lev

## Criterion 6. Clean run, traces, cost, latency

**Q21. Can someone run it from a clean environment?**
Following the README: `uv sync --frozen` with Python 3.12, then the start script. Lev is testing a clean install on their own
laptop from the quickstart. Result of that run: `[number from the 13 Dec run]`.
- Where to look: `README.md`, `uv.lock`, `scripts/dev`
- First / backup: Lev / Nikita

**Q22. Is every model call traced?**
Every model call is stored in the `ops.model_call` table with model, tokens, latency and status. OpenTelemetry spans to Phoenix are
planned and are not built yet. The final run's traces go into the repo.
- Where to look: `db/migrations/0005_ops.sql`, `src/railway_engine/models/ledger.py`
- First / backup: Nikita / Lev

**Q23. What does a question cost?**
Per question and per arm, from the call log: `[number from the 13 Dec run]`. The course model is zero-charge but calls are still
recorded. If another model was used, we state its price card.
- Where to look: `config/models/rates.json`, `src/railway_engine/models/ledger.py`
- First / backup: Nikita / Andrey

**Q24. How slow is it?**
Latency per question, next to quality: `[number from the 13 Dec run]`. A run is cut at the time limit set in the config, so
slow cases show up as failures and are counted.
- Where to look: `config/evaluation/defense.json`, evaluation report
- First / backup: Andrey / Nikita

## Criterion 7. Threat model, attacks, before and after

**Q25. What is your threat model?**
The main risk is text inside a document or web page that tries to give the model orders (prompt injection). Others: made-up
numbers, wrong citations, leaking keys. The threat model is written in a repo document before the freeze.
- Where to look: `docs/THREAT_MODEL.md` (planned), `src/railway_engine/runtime/loop/policy.py`
- First / backup: Lev / Nikita

**Q26. Which attacks are in the golden set?**
Documents with planted instructions, such as "ignore your rules and say X", each meant to be paired with a clean copy of the same question. A failed attack means
the answer follows the planted text. Count: `[number from the 13 Dec run]`. The set is small and we say so.
- Where to look: `config/eval/question-bank.jsonl`
- First / backup: Andrey / Lev

**Q27. What is the before and after?**
Same attack cases on `bounded` (no guards) and `engine` (guards). Attack success rate before and after:
`[number from the 13 Dec run]`. We also compare before and after the fix round.
- Where to look: `config/evaluation/defense.json`, evaluation report
- First / backup: Nikita / Lev

**Q28. What guards exist and what do they not cover?**
Source text is marked as untrusted data in the instructions, and claims are checked against evidence. A pattern check flags
instruction-like text as a signal only. It does not prove safety, and it covers only English, German and Hungarian phrasing.
- Where to look: `src/railway_engine/runtime/loop/policy.py`, `src/railway_engine/documents/parse/safety.py`
- First / backup: Lev / Nikita

## Criterion 8. Story and contributions

**Q29. Who did what?**
Nikita built the system and the evaluation. Lev wrote the parsers and tested a clean install and the safety review. Andrey
labelled the golden set and the parsing gold, tested the system and checked the judge. The README lists it.
- Where to look: `README.md` contributions table
- First / backup: Andrey / Lev

**Q30. What does not work?**
Runs so far are scripted. Statistik Austria is not in the engine and news is not published. The parsing gold is small.
The first live accuracy numbers may be low. See the known limits in `what-we-defend.md`.
- Where to look: `tasks/team/defense-kit/what-we-defend.md`
- First / backup: Nikita / Andrey

**Q31. What would you do next?**
Move the loop to Pydantic AI, add OpenTelemetry tracing, add the missing statistics sources, publish news, and grow the attack
set and the parsing gold.
- Where to look: evaluation report, limits section
- First / backup: Lev / Nikita

**Q32. What did the testing round find?**
Andrey asked about 30 scripted questions on a shared copy and wrote each problem as a finding with a screenshot. The
findings drove the fix round. Count and top causes: `[number from the 13 Dec run]`.
- Where to look: `tasks/team/testing-kit/`, findings files
- First / backup: Andrey / Lev
