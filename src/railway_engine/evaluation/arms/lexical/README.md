# Lexical passage comparator

`make_arm(binding=..., connection=..., gateway=..., record=...)` returns the browser-compatible asynchronous `run_turn(workspace_id, conversation_id, user_message, *, context, cancel, deadline)` entry point. The caller supplies an absolute monotonic deadline (normally 45 seconds), a dedicated `rail_document_reader` connection with no transaction open, a pinned qualified gateway, and a synchronous durable journal callback.

The arm reads pinned document passages through `agent_v` in one read-only repeatable-read transaction. It ranks builtin PostgreSQL keyword chunks, appends simple unaccented identifier candidates, closes ties by UUID, deduplicates passage links, then selects at most five passages. Mixed chunks with any unpinned/restricted/generated passage are excluded. There are no query embeddings or BM25 probes. The publisher currently leaves `text_unaccented` null; the identifier leg normalizes pinned text with F's `unaccent` helper and passes it back to parameterized SQL. Rankings are diagnostics, never confidence.

Each passage supplies at most 1,500 code points and discloses its next offset. Empty context still gets one synthesis. Oversized queries/payloads fail before a paid call. The only definition is canonical `final_answer`; no router, executable tool, translation, calculation, mutation, model repair or retry is available. Quotes resolve from retained windows on the server. Other prose is explicitly unchecked. Unsupported bindings, verdicts, actions and invalid drafts fail and remain in the journal. Source strength is preserved.

The gateway must be qualified for tool calling, named choice and forced final. The binding hashes the shared v2 public profile identity, qualification artifact and capability outcomes, including endpoint, server/template revisions, prompt/role versions and configured limits. Credentials remain outside the hash. Every dispatch uses `reuse=False`, a trial identity in the prompt version and `eval.case` batch priority. Dedicated evaluation windows use `interactive_window=False`. Unknown usage suppresses answers and remains unresolved; only the operator may reconcile it. The thread receives cancellation, and the coroutine waits for settlement. Storage/ledger settlement still lacks a hard end-to-end timeout in G; late answers are suppressed but settlement may outlive the caller's deadline.

The host must verify the frozen corpus and full source metadata export, disable publication in its isolated evaluation database, verify/reset the trusted empty starting state, record exposure/selection, durably claim the complete trial identity, persist stream events and close admitted runs. `CorpusPins` never accepts truth/rubric/target fields. Journal records include trial/input/profile/config/prompt/contract/projection hashes, eligible/ranked chunks, windows, source locators, draft/response, attempt ID, fresh/reused, latency and nullable spend. Full publisher/title/URL metadata must come from a verified export; the restricted views permit local rechecking of passage policy, evidence, page and geometry only.

R6 checkpoint admission also creates an empty parent report. Its server-owned ID is pinned in `TrialBinding.report_id` and must exactly match the request; an unbound, missing or different report is rejected before dispatch. This association adds no widgets/history to the verified empty start state and never enters the model prompt. Reportless standalone callers keep the default `None` binding.

EH's `make_live_factory(configuration, store)` binds this arm through the common `run_suite(..., arm_factory=...)` dispatch. `EngineStore.begin` verifies the frozen corpus and uses `eval.claim_trial` before dispatch; repeated or interrupted trial identities cannot be sent again. `lexical_pins` exports verified StreamSource metadata through the narrow SQL port, and the factory records retrieval IDs and arm records in the EH journal. Nonempty widget starting state remains explicitly unsupported. Numeric tasks without a typed binding remain in the denominator as `BOUND_TARGET_UNAVAILABLE`; no values are inferred from quotation prose. The scorer owns this common bound-target seam.

D3 exercises the registered factory with real published passages, runtime ports, gateway, ledger and v2 qualification, with only the provider wire scripted. It verifies two fresh attempts, source metadata, truth-free requests, exposure receipts, typed coverage and offline replay. D4 verifies one durable claim across an interrupted dispatch and a duplicate invocation. These are functional tests on synthetic fixtures, not quality measurements.

Verification (shared Docker PostgreSQL only):

```sh
export RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres
./scripts/check BL
./scripts/check-contracts
```

The test environment needs the repository's existing `test` extra plus `pdfplumber==0.11.10` and `lingua-language-detector==2.2.0` from its document extra. Scripted tests supply explicit run/scope caps and never raise runtime defaults.

The hosted smoke remains opt-in with `RAIL_LEXICAL_LIVE=1`. It requires `RAIL_EVAL_RETURN` and `RAIL_EVAL_SUITE` containing one independently confirmed exposed case, a v2 public qualification, owner-configured endpoints and credentials, and explicit `RAIL_EVAL_RUN_BUDGET_MICRO_USD <= RAIL_EVAL_BUDGET_MICRO_USD <= 50000`. It delegates admission and execution to the same EH CLI (`--runtime lexical --live --model-profile hosted`) and does not fabricate a synthetic live case. No hosted call is authorized in this attempt; labels are pending. Quality runs await the course Qwen profile and confirmed cases.
