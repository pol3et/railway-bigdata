# Stored Ask integration

`ask_store.py` is a model-free storage boundary. `Caller` is host-created with a
validated `RequestContext`, the report UUID, the original monotonic deadline,
and an optional cancellation event. Never construct its context from a client
body. `Store.admit` injects workspace/user identity and takes the action branch
before skill selection. It returns either the usual admission plus
`patched_ask`, or `{error: {code, message, retryable}}`.

```python
caller = Caller(context, report_id, deadline, cancel)
saved = AskStore(connection)
ref = saved.publish(caller, report_id, pipeline, compile_context, offers)
record = saved.load(ref, caller)
ask = saved.apply_patch(ref, patch_ref, caller)
```

`publish` accepts the compiler's `Pipeline`. `compile_context` is
`{question: str, trusted_context: dict[str, list[str]]}` and must retain the
original question and host-verified provenance; a chip label is display text.
An offer is a dictionary with `patch_id` (UUID), `kind` (`undo`, `alternative`,
`suggestion`, `question_option`), `label`, `patch_format`, `patch`, `validation`
and `proof`. Normal `validation="compiled"` offers have one proof, whose patch
equals the offer patch. Undo with `validation="needs_question"` has 2–4 recovery
proofs. Each proof contains `patch`, `pipeline_sha256`, `snapshot_sha256`, and a
positive `observed_cells` count from an actual compilation/coverage check. The
host compiler produces these proofs; the storage layer does not invent them.

The only dialect is `ask-field-merge/1`: objects merge recursively, arrays
replace wholesale, and null is a value. It is not RFC 7396. Changing a tagged
object from one variant to another must still leave a schema-valid Ask after
merging; storage rejects invalid combinations. An empty patch is permitted for
the first option of an unexecuted question anchor (`mode="question"`).

`publish` writes the Ask, offers, and `data-understood` atomically. The initial
`focus_claim_ids` is empty; after execution the planner can append the same
`ud:<run_id>` identity with the claim IDs it actually produced. Additional
correction/assumption/suggestion/question parts can share an outer
`connection.transaction()` with publication. Build their `ChipAction` using the
returned `ref` and the offer's `patch_id`. No event should expose a ref before
publication commits. Publication raises `PatchError` on failure to roll back
the caller's outer transaction; `load` and `apply_patch` return an error object.

A click creates a fresh run and branches from the referenced answer. A child
publication passes `parent_ref=ref`; it never replaces the parent. Only explicit
`replace_ref=ref` advances that Ask's version with compare-and-swap. Historical
chips remain usable unless their own Ask was replaced. Identical requests
replay their receipt even after replacement; changed content with the same
request identity conflicts. The caller must retain `client_request_id` on retry.

Every snapshot `user_messages` entry includes `action` (the original snake_case
`ChipAction`, or null) and `answer_to` (the original edit question ID, or null).
The server reads both from the stored request. Restore chip retry input from
`action` with `message=null`; its displayed label is never a text request.
Legacy edit retries retain the original option text and `answer_to` together.
The canonical shape is `StreamSnapshotUserMessage`; the local Snapshot schema
references it directly.

For a chip turn the planner must dispatch before `open_ports` or gateway,
qualification, and model-budget setup. Load the stored compile context, apply
the offered patch, freeze a **fresh** scoped snapshot, then compile, execute and
present. A schema-valid incomplete undo reaches compile and can produce a
question; do not convert it into a storage error. The existing `answer_to` edit
journey is separate and unchanged.

Limits: request 128 KiB, Ask 64 KiB, patch 16 KiB, 128 offers and 1 MiB per
publication; database lock/statement waits at most 3 seconds and never beyond
the caller's deadline. All receipts are immutable. The transaction requires a
receipt for every admitted chip and fences publication at commit after expiry
or cancellation. Database functions validate workspace, account, conversation,
report, run and exact reference scope; runtime roles cannot read/write base
tables directly.

Verification: `./scripts/check ST`, `./scripts/check-contracts` and the scope
gates in the lane plan. Docker storage proofs:

```sh
.venv/bin/python tests/engine/ST/ask_smoke.py --case all --out "$ASK_ATTEMPT"
.venv/bin/python tests/engine/ST/ask_system.py --out "$ASK_ATTEMPT"
```

These use only Compose project `b-ag2-store`, port 55496, synthetic fixtures,
tmpfs PostgreSQL data, and a pre-existing runtime image whose dependency files
are verified. Current source/config are mounted read-only; the recorded image
is not claimed to contain this revision. No credentials or live model calls
are needed. The system proof uses real admission/storage and an injected
recording compiler/executor, not the production planner from the next lane.
