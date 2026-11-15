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
`system-storage`. Credentials are never loaded from files by the runtime.

Use dedicated inherited capability logins: API needs agent writer, result reader
and app writer; TE needs catalogue/stats/record readers, result reader/writer and
step runner; TW needs widget writer, result reader and step runner. Runtime
connections reject superusers. MCP endpoints are private trusted services; the
browser must not supply context or turn metadata directly.

`RAIL_MODEL_QUALIFICATION` points to public, ledgered G qualification evidence
(default `output/checkpoint/models/<profile>.json`). Identity must match the
configured provider/model and include verified tool calling, named tool choice,
input token upper bound and concurrency. A verified rate card must be provisioned
in `ops.rate_card`. Missing configuration, qualification, rates or usage fails
closed; no profile, capability or provider price is inferred. The CLI does not
claim `models qualify` has already provisioned this profile.

The lane rehearsal uses `smoke.py --case all --project b-xchain --postgres-port
55456`. It owns only that project, loads retained publisher captures, uses real
capability roles and both HTTP tool servers, and cleans up volumes/networks.
`smoke_cli.py` replaces only G's outbound transport for scripted/poison cases;
G's artifact storage, ledger and admission remain real. Scripted prices and usage
are explicitly synthetic and never evidence of a provider call. No production
configuration can activate this test transport. D5 uses the unmodified CLI and
requires the owner-provisioned live qualification and rate card as well as the
credential. `--case live` reports a missing credential before starting Docker.
