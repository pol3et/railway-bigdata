# What we defend on 16 December

Read this first. It is one page. Everyone on the team must be able to answer questions about every part.
Numbers marked `[number from the 13 Dec run]` do not exist yet. They are filled after the 11 and 13 Dec runs.

## The user and the decision

- **User:** a researcher who prepares a briefing about European railways.
- **Decision:** can a statement go into the briefing? Two kinds of statement:
  - a statistic, for example "passenger-km in Hungary and Austria, 2010 to 2014";
  - a project fact, for example "what did the audit say about Koralm railway cost and schedule?"
- **What the system gives back:** an answer where every number can be checked, with a citation to the source,
  a chart when it helps, or a clear statement that the data is not held.

## Why an LLM, and not rules or a dashboard

- Questions come as free text, in three languages, with typos ("hungurary"). A form or a dashboard needs the user to know
  the table, the measure and the country code first.
- The system must find the right table, compare sources, read German audit text and explain a gap. Fixed rules cannot cover that.
- The model does not do the arithmetic and does not own the facts. Code reads the database, computes the numbers and checks
  that every claim points to stored evidence. The model chooses tools and writes the explanation.
- Output that code uses follows a JSON schema (`contracts/schema/answer.schema.json`). Invalid output is rejected.

## The system in six boxes

```mermaid
flowchart LR
    RAW[Raw captures<br/>files stored by hash] --> DB[(Database<br/>Postgres + pgvector)]
    DB --> TOOLS[Tools with contracts<br/>21 JSON schemas]
    TOOLS --> LOOP[Agent loop with limits<br/>time, model calls, tool calls]
    LOOP --> ANS[Answer<br/>checked numbers, citations, charts]
    ANS --> WEB[Web app<br/>chat, source viewer, charts]
```

1. **Raw captures.** Publisher files are stored unchanged and named by their content hash. Nothing is edited.
2. **Database.** Statistics, documents, passages and a call log live in Postgres. Documents have optional BGE-M3 vectors.
3. **Tools.** The model can only act through 21 tools, each with a written contract (`contracts/tools/`).
4. **Agent loop.** Hand-written, about 7,400 lines with the model gateway. It stops at 45 seconds, 20 model calls or
   16 tool calls (`config/evaluation/defense.json`). Pydantic AI is pinned but unused; moving to it is planned after the defense.
5. **Answer.** Numbers come from code. Each claim carries evidence ids. The answer says "not held" when it is.
6. **Web app.** Next.js chat with a source viewer. Saved reports can be reopened.

Search is Postgres keyword search, with vector search fused in when embeddings exist. Without embeddings it falls back to
keyword only and says so in the answer limits.

## Sources disagree: no fixed ranking

The system does not rank publishers in code. At run time it shows each publisher's value, says which one it uses and why,
and flags the disagreement. Whether the golden set covers this well is part of the error analysis.

## The data we hold

| Kind | What | Status |
|---|---|---|
| Statistics | Eurostat rail passenger and freight tables for Hungary and Austria; a Hungarian statistics office table is configured | Loaded in the engine |
| Documents | One German audit report on the Koralm railway; about 11 real PDFs planned (German, Hungarian, English) | Documents loading is planned for 8 Dec |
| Not in the engine | Statistik Austria, World Bank, UIC statistics | Missing |
| News | Captured but not published to the answers | Missing |

Publisher flags are kept. A confidential cell (flag C) is marked suppressed, not shown as zero.

## How we measure

- **Golden set:** hand-labelled questions never used in prompts. Target is 50 or more `[number from the 13 Dec run]`.
  Includes "not held" cases, conflicting sources and attacks.
- **Three systems on the same set, one command:**
  1. `lexical` = baseline: keyword search, one model call, no tools.
  2. `bounded` = agent with tools and limits, no guards.
  3. `engine` = the agent plus source isolation and claim checks.
- **Judge check:** code scores numbers and ids. A model judge is compared with Andrey's labels
  (agreement `[number from the 13 Dec run]`).
- **Parsing check:** 10 real pages, 37 labelled boxes, labelled before any parser output was shown.
- **Attacks:** documents with planted instructions. Compare `bounded` and `engine`.
- **Also reported:** share of valid outputs, retrieval scored apart from the answer, cost and latency per question.

## The demo story

1. Compare Hungary and Austria passenger-km with a chart and the change per country.
2. Ask about Koralm project cost; the answer cites a page of the German audit report.
3. Ask for something we do not hold, or hit it with a planted instruction. It says not held, or refuses.

## Known limits (say them first, before a grader finds them)

- Every recorded run so far is scripted or synthetic. Real model results come from the 11 and 13 Dec runs.
- Statistik Austria is not in the engine and news is not published.
- The parsing gold is small: 10 pages, 37 boxes.
- The course model is optional. If it is not reachable, results come from another model and we say which.
- The agent loop and gateway are hand-written. Tracing with OpenTelemetry (spans to Phoenix) is planned, not built.
- A human-approval step for exporting a report is planned and is not in the code yet.
- The first measured numbers may be weak. The story is baseline, agent, agent with guards, then after fixes.
