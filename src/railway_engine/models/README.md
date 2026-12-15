# Shared model gateway

`Gateway.complete(role, messages, tools, output_schema, images, run_ref, priority)`
is the remote-call entry point. Construct one gateway with a pinned `Profile` per
task. Automatic fallback between profiles is not implemented: the uncalled
`select_profile` helper was removed (PR #75). Task-level switching, if added, belongs
to the host; this library never switches a running task.

Model tool arguments follow a reject-and-repair policy: the gateway checks the
declared schema, including `additionalProperties: false`, before accepting a
result. Extra fields are never passed to tools or quotation finalization.
Document answering permits one corrective model call after a schema rejection
with a known, settled cost and no unresolved attempt. It retains the checked
read history, includes the rejected call's cost, and uses the original tools,
call limit and deadline. Provider errors and unknown usage are not retried.
The corrected answer still passes all schema, quotation-offset, evidence and
committed-widget checks; another rejected response ends the turn.

`ModelRunRef` uses the frozen tagged agent/job shape. The host supplies workspace,
registered system source, role settings, profile identity/family and R's `Storage`.
`room_left(role)` returns only `money_left`, `calls_left_today`, and `state`.
Money is integer micro-USD for hosted; null denotes no monetary cap for course.
Hosted ledger state never stops course admission, but course call quotas still
apply. Null is not zero usage: unknown rates still refuse at atomic reservation.
Diagnostics (known spend and reservations) remain on the internal ledger port.
This snapshot is advisory; SQL reservation performs the authoritative check.

The shared request builder factors repeated expanded parameter schemas into
local `$defs` references for both adapters. It preserves all constraints and the
root object; existing reference scopes are left intact. The gateway measures the
emitted request with its UTF-8 byte bound, including messages and tool history.
It does not raise capacity or substitute a character/token ratio. Planning
qualification hashes the compact schemas, so deployment needs fresh qualification.
The real statistics assembler and every active model-backed skill have offline
admission regression checks in `tests/engine/RL/test_request_admission.py`.

Model exceptions produce a warning with the class, an allowlisted local message
or a fixed withheld-message notice, and engine stack frames without locals.
Failed turns retain this safe `failure_detail` in the terminal event, observation,
and `conv.agent_run.totals`; old terminal events remain valid. Provider exception
bodies, URLs, headers, and credentials are never included in these diagnostics.
Local definitions follow the [Structured Outputs contract](https://developers.openai.com/api/docs/guides/structured-outputs#definitions-are-supported).

### Qwen course chat compatibility (explicit opt-in)

For the OpenAI-compatible course deployment of model ID `qwen3.8-27b`, set
`RAIL_COURSE_TEMPLATE_REVISION=qwen-course-chat-compat/1` in the operator-owned
course environment file. Keep endpoint, credential, capacity, and reviewed
rate-card configuration separate. No endpoint address or credential is supplied
by the adapter. The selected endpoint, model, template revision and configured
limits still require the normal fresh qualification; the opt-in alone does not
qualify the model.

The opt-in coalesces trusted system messages into one leading system message,
keeps all non-system roles and tool history unchanged, compacts generated JSON
metadata losslessly, and disables hidden reasoning for named tool calls. It
normalizes only exact string-null sentinels (`"null"` or `"None"`) in nullable
`docs_search` filters. Arbitrary non-null values, query text, other tool arguments
and other profiles are unchanged; canonical schema validation remains mandatory.
The tested deployment intermittently rejected `docs_read` arguments and hit turn
timeouts; see the dated Qwen retest report. This is not automatic provider
fallback or a claim of production qualification.
## Database and admission

Apply G's `0018c_model_ledger.sql` and `0021c_model_reference.sql` in the canonical
manifest order. They add functions and a dated policy reference, no business
tables. `config/roles.yaml` is JSON-compatible YAML. The reference migration holds
the same role policy; each attempt records its version. A changed policy must be
installed through a new dated migration/admin action and matched configuration.
Configured caps may be lower than F17, never higher. Optional per-role campaign
allowances and daily call limits are enforced in the same transaction.

S's `0019` must grant the trusted host/worker roles schema usage and EXECUTE on:

- `ops.reserve_model_call(jsonb)`
- `ops.record_model_call(uuid,jsonb)`
- `ops.model_room_left(uuid,text,text)`

Helper functions stay private. No table writes or public execution are granted
by G. Hosts must authenticate/inject the scope; these are trusted service ports,
not public user SQL. All ledger calls require READ COMMITTED. Transaction advisory
locks serialize campaign-wide admission across workspaces and processes.

Before a remote request, a start envelope is appended to `ops.admin_action` and
its reservation to `ops.spend_entry`. The reservation ID becomes the final
`ops.model_call.id`; the call table remains append-only. On completion, append the
call, settlement and full negative reservation release atomically. Missing price
blocks the call. Incomplete usage keeps its reservation during reconciliation. Known partial counters
remain nullable; `usage_known` indicates that at least one counter was observed,
not that the complete bill can be settled. Arithmetic uses numeric intermediates
and rounds the total charge upwards once to an integer micro-dollar.

A lost worker leaves the start envelope and reservation. A replay with that
request identity returns `unresolved_attempt`, not a second paid call. The host's
recovery path calls `record_model_call(attempt_id, {status:"timeout", usage:null,
retry_reason:"worker_lost"})` after confirming the worker is gone. This preserves
the liability. Completion replay must carry the same payload; conflicting
completion is rejected. Expiry never makes a call free: the reaper converts
unknown liability to explicitly estimated spend after five minutes. Successful
responses reuse their registered artifact within the same workspace, role,
profile, model, settings and input digest; reuse returns zero new cost.
Callers opt in with `reuse=True`: the request identity includes the full
`run_ref`, so the same job/step and input can replay a successful paid response
after publication rollback. A different job, step, input or prompt is a new
request. Bounded repair attempts use distinct stable steps. The default
`reuse=False` always creates a fresh request (including probes and evaluation).

Per-provider session locks enforce the qualified concurrency limit across
processes. Queue locks apply each role's concurrency setting. Batch queues leave
one slot for interactive work; a single-slot or unverified provider cannot run
batch work during the interactive service window. No background workers are
created here. After idle/startup and while active, hosts call `probe_health`;
it lists models and makes a fresh one-output-token ledger-backed request at
most once per 60 seconds. Health failures enforce the 120-second retest delay.

## Profiles, qualification and composition

No rate, family, image capability or capacity is inferred from a model name.
Before calls, install an owner-verified, dated `ops.rate_card` and supply a
qualified/provider-documented `input_token_upper_bound`. Reserving the entire
bound is conservative; images additionally require their own per-image bound.
No production prices are seeded. Actual identities, role, attempt, token fields,
nullable TTFT, latency and capability artifact hash are retained. Buffered HTTP
cannot measure first-token latency, so it reports null. Keys are injected from
the environment by the host; no credential files are opened.

`qualify(profile, GatewayProbe(gateway, run_ref))` exercises named tools, forced
final/route, repeated prefix, JSON, usage and mid-conversation system behavior.
Optional bounded image, overflow, cancellation, repair, out-of-set and
vendor-specific cases can be supplied as ledger-backed probe extensions.
Absent cases are **null**, request failures **false**, checked observations
**true/false**. `install_qualification` registers the exact result with R and
rejects a mismatched profile/model/revision/family. Requalify after any identity,
server or template change; callers must create a fresh profile at that boundary.
The prelabel and judge gates require a known, distinct normalized model family.

P's command loader can use `models.cli.COMMANDS` or `models.cli.main(argv,
profiles=..., probes=...)`. Until the root command exists, the component runs as:

```sh
PYTHONPATH=src .venv/bin/python -m railway_engine.models qualify \
  --profiles course,hosted --out <qualification-output-directory>
```

Without host-composed probes it writes explicit null records and exits 2. This
is not live qualification. No endpoint credentials or provider names are guessed.
The full ~30-call qualification campaign, including optional probes, remains a
future authorized operational run. Production dependencies for P's lock file:
`psycopg[binary]` and `jsonschema` (tested here with 3.3.9 and 4.26.0).

## References checked

Ref reported “Not enough credits”; official primary documentation was used:
[Postgres locks](https://www.postgresql.org/docs/18/explicit-locking.html),
[function security](https://www.postgresql.org/docs/18/sql-createfunction.html),
[Responses](https://developers.openai.com/api/reference/resources/responses/methods/create),
[Chat](https://developers.openai.com/api/reference/resources/chat).

Model persistence uses a disposable spawned worker under the caller's single
monotonic deadline (45 seconds when omitted). The worker owns its connections,
roles, advisory locks and storage handles; cancellation, deadline expiry and
parent death stop it. The final 250 milliseconds are reserved for reaping.
The provider transport stays in the caller. No automatic paid retry occurs.

Migrations `0039a_run_reconciliation.sql` and `0050b_model_reconciliation_budget.sql`
are required with this gateway. It stages
an immutable, bounded completion receipt before storing response bytes. Missing
usage or interrupted storage/settlement keeps the reservation until reconciliation. An unresolved
logical run/role/step blocks a fresh digest as well as an identical request.

Operators inspect with `models pending --workspace-id UUID`, using
`RAIL_ADMIN_RO_DATABASE_URL`. To record a decision, use
`models reconcile --workspace-id UUID --attempt-id UUID --operator-id UUID
--request-id UUID --decision FILE`, using `RAIL_ADMIN_OPS_DATABASE_URL`.
The decision is validated against `completion.schema.json`; use a stable request
ID for an exact retry. `retain` needs a reason and null result. `settle` needs a
matching registered receipt and complete usage, and refuses a live attempt.
Neither command calls a model or publishes answer/widget effects. Earlier model
rows, including unknown-usage rows, remain immutable. Inspect the saved audit
receipt and ledger to resolve a lost acknowledgment; never assume it rolled back.

CLI questions share the browser's durable journal and lease recovery. Scoped
maintenance is `runtime.loop reconcile --workspace-id UUID --user-id UUID`.
Pre-upgrade CLI rows without leases require confirmed owner maintenance; age
alone is not evidence that those runs have stopped.

For evidence first obtained after expiry, an active named administrator uses
`models receipt --workspace-id UUID --attempt-id UUID --operator-id UUID
--request-id UUID --receipt FILE`, with `RAIL_ADMIN_OPS_DATABASE_URL`. The closed
JSON payload contains `provider`, `evidence_sha` (SHA-256 of the verified provider
receipt), `reason`, and `result` (the same closed completion metadata used by
settlement). A nonempty provider request ID must match the attempt's provider;
no response text or credentials belong in this file. The operator verifies the
external evidence before attesting it; this is an audited manual intake, not an
automatic provider billing lookup.

Intake is expired-attempt-only and never releases money. It records one immutable
audit row and returns `receipt_sha` for a separate `reconcile` decision. Reuse the
same request ID on a lost acknowledgment. Conflicting evidence hashes, attempts,
actors or payloads refuse. One receipt accepts one decision, with exact request
replay supported. Unknown usage stays reserved for the bounded reconciliation window; a later, separately verified
receipt can supply complete usage without changing the earlier receipt. Runtime
writers and read-only administrators cannot invoke intake. Nothing is replayed
into the ended conversation.

### Per-call liability and expired calls

Admission prices the call's serialized UTF-8 payload (including tools/history),
conservative framing allowance, qualified image bound, and `max_output_tokens`
at the pinned rate card. It does not reserve the run cap or whole model context.
The existing campaign, role, daily, run and scope ceilings still apply. Money/call
ceiling refusals return `BUDGET_EXHAUSTED`; provider outages remain distinct.

Generation leaves up to two seconds inside its deadline for accounting. If
cancellation races with returned provider usage, a bounded metadata-only
`ops.record_model_accounting_receipt` call saves and settles that usage without
publishing an answer or starting another generation. Its SQL window ends five
minutes after the original deadline; later receipts use administrator intake.

The jobs reaper calls `ops.reap_model_reservations()`. It settles expired calls
from complete staged/attested usage as soon as available. After five minutes
without complete usage, it charges the original reservation conservatively and
releases the matching hold atomically. Undated legacy calls require a terminal
agent/job run and the same waiting period. Partial counters cannot lower the
estimate. Repeated/concurrent sweeps make one release under the admission lock.

`ops.spend_entry.settlement_basis` marks estimated charges. The admin view exposes
`settlement_basis` alongside the net settlement. Later complete provider usage
appends a signed adjustment; all admission totals and evaluation receipts include
it. Provider zero is known zero. An estimate is never presented as measured token
usage. The old immutable model-call row and all receipts remain available.

An estimated settlement alone restores **no** money: it converts a hold into an
estimated charge. Only verified lower usage restores headroom. No cap or demo
scope is reset by migration or reconciliation.

Cancellation accounting follows the distinction documented by
[OpenRouter streaming](https://openrouter.ai/docs/api_reference/streaming) and
[estimated telemetry](https://openrouter.ai/docs/guides/features/broadcast).
[LiteLLM's disconnect cleanup](https://github.com/BerriAI/litellm/pull/33736)
also records spend separately from response delivery. This gateway uses the
whole call reservation for missing usage because partial delivery cannot prove
that the upstream stopped generating.
