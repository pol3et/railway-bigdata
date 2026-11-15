# Live turn integration

ST calls `railway_engine.runtime.loop.run_turn(workspace_id, conversation_id,
user_message, *, context, cancel, deadline) -> AsyncIterator[StreamEvent]`.
`deadline` is the event loop's absolute monotonic time. ST authenticates, admits
one run, persists each event before sending it, and owns terminalization and
restart reconciliation. The port creates no additional run and reads no history.

The CLI host provides admission and terminal persistence:

```sh
python -m railway_engine runtime.loop ask --workspace-id ID --conversation-id ID \
  --user-id ID --client-request-id STABLE-ID --question 'Compare …' --output output/turn.json
python -m railway_engine runtime.loop replay --replay output/turn.json
```

Duplicate client IDs return saved terminal events; an active/interrupted duplicate
is refused without another model call. Process-kill reconciliation belongs to ST.
SIGINT/SIGTERM set the same cancellation event used by the public port.

Required environment names are `RAIL_API_DATABASE_URL`,
`RAIL_EVIDENCE_DATABASE_URL`, `RAIL_WORKSPACE_DATABASE_URL`, `RAIL_EVIDENCE_URL`,
`RAIL_WORKSPACE_URL`, `RAIL_RAW_ROOT`, `RAIL_MODEL_SOURCE_ID`, and the configured
`RAIL_{COURSE,HOSTED}_{BASE_URL,API_KEY,MODEL}`. The source ID must identify
`system-storage`. An optional `RAIL_HOSTED_ENV_FILE` names an owner-managed file
mounted read-only into the consuming process. The models settings loader parses
literal `KEY=VALUE` lines and consumes only `RAIL_HOSTED_API_KEY`, falling back to
`OPENAI_KEY`. Explicit process values win. There is no shell evaluation, secret
logging or copying of the owner's file. Other hosts should compose profiles with
`railway_engine.models.settings.profile_from_environment`.

`RAIL_HOSTED_REASONING_EFFORT` accepts low, medium or high; unset uses the provider
default. It is sent by Responses and recorded in request identity and ledger
metadata. Chat rejects a set effort. The development example is
`infra/config/hosted.dev.env.example` (Luna, medium, official v1 endpoint).

Use dedicated inherited capability logins: API needs agent writer, result reader
and app writer; TE needs catalogue/stats/record readers, result reader/writer and
step runner; TW needs widget writer, result reader and step runner. Runtime
connections reject superusers. MCP endpoints are private trusted services; the
browser must not supply context or turn metadata directly.

`RAIL_MODEL_QUALIFICATION` points to public, ledgered G qualification evidence
(default `output/checkpoint/models/<profile>.json`). Identity must match the
configured provider/model/effort and include verified tool calling, named tool choice,
input token upper bound and concurrency. A verified rate card must be provisioned
in `ops.rate_card`. Missing configuration, qualification, rates or usage fails
closed; no profile, capability or provider price is inferred. The CLI does not
claim `models qualify` has already provisioned this profile. Live qualification
uses `models qualify --live --profiles hosted --workspace-id ID --agent-run-id ID
--checks named_tool_choice,forced_final,forced_route,usage_fields --out DIRECTORY`.
The host must admit that run first. Probes use G with a bounded output allowance
and deadline; a failed or unknown-cost probe stops qualification.

The lane rehearsal uses `smoke.py --case all --project b-xchain --postgres-port
55456`. It owns only that project, loads retained publisher captures, uses real
capability roles and both HTTP tool servers, and cleans up volumes/networks.
`smoke_cli.py` replaces only G's outbound transport for scripted/poison cases;
G's artifact storage, ledger and admission remain real. Scripted prices and usage
are explicitly synthetic and never evidence of a provider call. No production
configuration can activate this test transport. D5 uses the unmodified CLI. With
`RAIL_HOSTED_ENV_FILE` set, `--case live` provisions the dated official Luna rate
card from `config/models/gpt-6-luna.rate.json`, performs ledgered qualification
(or reuses this attempt's verified record), then runs D5 and the live D6 once.
The key file is mounted only into the runner. Evidence goes to `a3-live`.

The live scope is `b-xchain-live`, including qualification. Existing SQL limits
each scope allowance to $0.50, a stricter bound than the attempt's $1 maximum.
Before a driver run it reserves that entire allowance in a public budget journal;
afterward the signed ledger balances replace it. Unresolved reservations remain
charged. Later runs subtract all previous journals before admitting more money.
Do not delete the journals or automatically retry failed paid work.
