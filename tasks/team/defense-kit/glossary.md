# Glossary

<!-- measured-headlines -->
Final measured headlines: lexical 0/55 (0.0%; Wilson 95% 0.0–6.5%; 55 non-successes); bounded 16/55 (29.1%; Wilson 95% 18.8–42.1%; 39 non-successes); engine 15/55 (27.3%; Wilson 95% 17.3–40.2%; 40 non-successes). Strict technical failures 52/189 (27.5%; interval not reported by producer). Hosted spend including smoke/qualification $0.197227. 189/189 trials finished; 55 primary cases and eight derived clean controls per arm; zero pending/failed judges.
<!-- /measured-headlines -->

Source: [final results](../../../output/evaluation/final/RESULTS.json). The technical gate passed; answer quality is low. Development exposure prevents an unseen-set claim. Judge `claude-sonnet-5-5` is distinct from answering model `gpt-6-luna` low.

30 terms in plain English. Learn these before the rehearsal on 15 Dec at 13:00 UTC.

| Term | Meaning |
|---|---|
| Golden set | A pinned set of human-confirmed reference cases. Assisted labels and prior exposures are disclosed in the golden-set protocol; unseen status needs an audit. |
| Baseline | The simplest system that could answer, measured on the same golden set. Ours is `lexical`: keyword search and one model call. |
| Arm | One of the systems we compare in a run. We have three: `lexical`, `bounded`, `engine`. |
| Judge | The thing that scores an answer. Code scores numbers and ids. A model may help score wording and support. |
| Cohen's kappa | A number for how much two graders agree beyond luck. We use it to compare the model judge with Andrey's labels. |
| Retrieval | Finding the passages or rows that may hold the answer. It is scored before the answer is. |
| Citation | A pointer from a claim in the answer to the stored source: document and page, or table cell. |
| Refusal | The system declines to answer, for example when a request is unsafe or out of scope. |
| "Not held" | The system says the data is not in its database, and shows what it does hold. It does not guess. |
| Prompt injection | Text in a document or web page that tries to give the model orders. |
| Planted instruction | An injection we place on purpose in a test document, to see if the system obeys it. |
| Trace | A record of what happened in a run: each model call, tool call and step, with time and result. |
| Token | A piece of text the model reads or writes. Cost is counted in tokens. |
| Latency | How long a question takes from asking to the final answer. |
| Structured output | A model answer in a fixed shape that code can read, not free text. |
| JSON schema | A written description of a JSON shape: which fields, which types. Code uses it to accept or reject output. |
| Tool contract | The schema for one tool: what the model may send and what the host returns. |
| Agent loop | The cycle where the model picks a tool, code runs it, and the result goes back to the model, until a final answer or a limit. |
| pgvector | A Postgres extension that stores vectors and finds the nearest ones. |
| Embedding | A list of numbers that stands for the meaning of a text. We use the BGE-M3 model, optional. |
| Keyword search | Search by words in the text. We use Postgres full-text search. |
| RRF | Reciprocal rank fusion. A simple way to merge two ranked lists, for example keyword and vector results. |
| Docling | An open-source reader for PDFs that gives text, tables, page numbers and boxes. |
| Capture | A publisher file or page saved as received, with the time and source. |
| Content hash | A fingerprint of a file's bytes. The same bytes give the same hash, so a capture cannot change unnoticed. |
| Confidential flag | A publisher mark (flag C) on a statistics cell that is hidden for privacy. We show it as suppressed, never as zero. |
| Derivation | A number computed by our code from stored cells, for example a percent change. It lists its inputs. |
| Clean-environment run | Starting the system on a fresh machine by following the README only. Lev tests this. |
| Freeze | After 15 Dec the repository is closed. Later commits are not graded. |
| Human approval | A person accepts or rejects a preview before saved-work edits apply. Export and public publishing do not exist in this version. |
