# Lexical passage comparator

`make_arm(binding=..., connection=..., gateway=..., record=...)` returns the browser-compatible asynchronous `run_turn(workspace_id, conversation_id, user_message, *, context, cancel, deadline)` entry point. The caller supplies an absolute monotonic deadline (normally 45 seconds), a dedicated `rail_document_reader` connection with no transaction open, a pinned qualified gateway, and a synchronous durable journal callback.

The arm reads pinned document passages through `agent_v` in one read-only repeatable-read transaction. It ranks builtin PostgreSQL keyword chunks, appends simple unaccented identifier candidates, closes ties by UUID, deduplicates passage links, then selects at most five passages. Mixed chunks with any unpinned/restricted/generated passage are excluded. There are no query embeddings or BM25 probes. The publisher currently leaves `text_unaccented` null; the identifier leg normalizes pinned text with F's `unaccent` helper and passes it back to parameterized SQL. Rankings are diagnostics, never confidence.

Each passage supplies at most 1,500 code points and discloses its next offset. Empty context still gets one synthesis. Oversized queries/payloads fail before a paid call. The only definition is canonical `final_answer`; no router, executable tool, translation, calculation, mutation, model repair or retry is available. Quotes resolve from retained windows on the server. Other prose is explicitly unchecked. Unsupported bindings, verdicts, actions and invalid drafts fail and remain in the journal. Source strength is preserved.

The gateway must be qualified for tool calling, named choice and forced final. The binding hashes public profile settings, never credentials. Every dispatch uses `reuse=False`, a trial identity in the prompt version and `eval.case` batch priority. Dedicated evaluation windows use `interactive_window=False`. Unknown usage suppresses answers and remains unresolved; only the operator may reconcile it. The thread receives cancellation, and the coroutine waits for settlement. Storage/ledger settlement still lacks a hard end-to-end timeout in G; late answers are suppressed but settlement may outlive the caller's deadline.

The host must verify the frozen corpus and full source metadata export, disable publication in its isolated evaluation database, verify/reset the trusted empty starting state, record exposure/selection, durably claim the complete trial identity, persist stream events and close admitted runs. `CorpusPins` never accepts truth/rubric/target fields. Journal records include trial/input/profile/config/prompt/contract/projection hashes, eligible/ranked chunks, windows, source locators, draft/response, attempt ID, fresh/reused, latency and nullable spend. Full publisher/title/URL metadata must come from a verified export; the restricted views permit local rechecking of passage policy, evidence, page and geometry only.

Integration is blocked at this base: EH's runner rejects non-engine arms and document/widget/audit/attack cases, and does not durably claim trial identities across invocations. Its corpus snapshot also lacks full StreamSource metadata. The lane may change the adapter/CLI, but may not change the runner/scorer. D3/D4 deliberately remain failing acceptance tests; no alternative harness or false green integration claim is provided. Structured cases remain in the scheduled denominator and may fail once admitted.

Verification (shared Docker PostgreSQL only):

```sh
export RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres
./scripts/check BL
./scripts/check-contracts
```

The test environment needs the repository's existing `test` extra plus `pdfplumber==0.11.10` and `lingua-language-detector==2.2.0` from its document extra. The live test skips unless `RAIL_LEXICAL_LIVE=1`; explicit opt-in requires a matching public qualification file, owner-configured hosted environment, `RAIL_MODEL_BUDGET_SCOPE=b-lexical`, and scope cap at most 50,000 micro-USD. Credentials are loaded only by the existing application loader. It runs one synthetic empty-context smoke; it establishes no quality result. The default 20,000 micro-USD run cap may reject the qualified context reservation; this arm does not raise it. Quality runs await the course Qwen profile and human-confirmed corpus/cases.
