# Independent pre-label jobs (LP)

`label.prelabel@1` writes immutable proposals, never human verdicts, decisions or
golden answers. It uses G's gateway, qualified profile, response store and ledger;
the role and queue are `label.prelabel` and `batch.label.prelabel`. J's scheduling
priority is `learning`, while the gateway priority is `batch`. All automatic
acceptance bands remain off.

Each review item must have trusted `subject_refs.evaluated_system_id`,
`evaluated_model_id` and `evaluated_model_family`. The caller pins a separate
gateway profile with the same evaluated-family context. Unknown identities,
same system/model/family (including whitespace/case variants), changed input
hashes, prompts and workspaces fail before the model call. Changing model,
family, revision, prompt or proposer identity changes the versioned job key.

The host constructs `Prelabeller(review, gateway, Prompt.load())`, registers
`handlers.processor_manifests()` with J, uses `handlers.submit(...)`, and supplies
that prelabeller as `HandlerContext.prelabeller` when invoking `prelabel_job`.
Use `Jobs(..., budget=prelabeller.room_left)` for actual G admission. LP adapts
J's host identity names without changing C's five-field serialized job payload.
It maps G's explicitly unbilled course money balance from null to zero for J;
unknown paid balances fail closed. The gateway still performs atomic admission.
The stored processor manifest validates against C; its loader translates C's
backoff/test-reference names into J's existing runtime representation.
The generic J worker does not inject component ports; final host composition must
provide them and keep J's heartbeat/cancellation supervision active.

Model output is constrained to C's label fields. It cannot assign confirmation
identities or create reference answers/cells. Existing human-prepared case/page
drafts and source evidence are reviewed independently; typed payload sidecar
intake remains H/ED's responsibility. Page calls additionally require the
hash-bound raster in `ctx.images` and G's verified image capability/token bound.
No pixels or source content are fetched by LP. Complex items use the abstention
edit path in LA. Invalid replies get one retry, then an invalid abstention is
stored and the item needs blind/manual work. A response already completed by G
is reused after publication rollback. Proposal publication and job completion
share J's transaction; cancelled jobs fail before starting a call.

H currently exposes no proposal-insert writer function. LP performs its bounded
batch inserts in the existing tables; the processor declares `data_owner`.
Deployment must supply an owner-controlled batch connection (or a future H/S
narrow writer/grant), plus G/R access. LP changes no roles, grants or migrations.
The tests use a disposable bootstrap connection, not a claim of restricted-role
deployment acceptance. Interactive runtime users must not receive this connection.

## Preparing labels

P's installed dispatcher is `component labelling`, not the plan's illustrative
`labels` alias. Supply `RAIL_DATABASE_URL`, `RAIL_USER_ID`, `RAIL_WORKSPACE_ID`
through the environment. No credential file is read. A reviewed assignment is:

```json
{"item_ids":["<existing-review-item-uuid>"],"assignee":"<human-reviewer-uuid>"}
```

Place it under `output/labelling/assignments/checkpoint.json` or use an explicit
JSON path. The output directory must not already exist.

```sh
python -m railway_engine component labelling prepare --assignment checkpoint --mode assisted --out output/labelling/checkpoint
python -m railway_engine component labelling prepare --assignment checkpoint --mode blind --out output/labelling/checkpoint-manual
python -m labelling build-pages --bundle output/labelling/checkpoint/bundle.json --mode cases --reviewer-id REVIEWER_UUID --out output/labelling/pages
```

Assisted preparation requires persisted independent proposals for every item.
It never fabricates proposals or silently falls back. Blind preparation issues
new audit items with suggestions, reference answers, page cells/regions and
confirmation fields cleared. H hashes and persists the actual blind payload;
returned work therefore remains importable. Source identity is retained; the
original immutable proposal remains in the owner's database. Blind exports and
audit items cannot become development examples.

After H imports a return, its receipt lists the deterministic five-percent
sample (rounded up, at least one). Use that persisted return digest:

```sh
python -m railway_engine component labelling prepare --audit-return RETURN_SHA256 --assignee DIFFERENT_REVIEWER_UUID --mode blind --out output/labelling/audit
```

`audit_status(review, return_sha256)` reports pending, label agreement and disagreement
from persisted independent blind verdicts. Disagreement/uncertainty requires
human adjudication; it is never silently counted as agreement. Small samples
are not estimates of calibrated accuracy. Typed answer/cell agreement still
requires H/ED's corrected-payload sidecars; matching top-level labels alone does
not establish it. No real human audit is claimed here.

## Development corrections

`learn(review, prompt, verdict_ids, rules=[...])` requires current, nonconflicting,
human-confirmed **needs-change** verdicts. Only explicitly development items
qualify; golden pools, judge pools, canaries, blind audits and held-out page
aliases are refused. Case examples must match H's protected `eval.dev_cases`.
The original input, human label/note, revision and provenance are preserved;
an input that needed changes is never represented as accepted unchanged.
The examples are revalidated each time a prompt is used. Case exposures are
recorded through H, preventing later promotion to held-out gold.

```sh
python -m railway_engine component labelling learn --verdict VERDICT_UUID --rule 'A reviewed general rule from these development corrections.' --out output/labelling/prompt-v2.json
```

This appends a hash-bound snapshot in `ops.admin_action` and exports a new version.
It does not activate it or edit evaluated-runtime prompts. The host explicitly
loads the approved snapshot for a subsequent proposer version.

## Verification and live prerequisites

```sh
uv venv --python 3.12 .venv
uv sync --frozen --group dev
uv pip install --python .venv/bin/python playwright==1.65.2
RAIL_TEST_POSTGRES_PORT=55447 docker compose --env-file /dev/null -p eng-lp -f infra/containers/compose.test.yaml up -d --wait
./scripts/check LP -q --basetemp=<home>/.cache/agents/pytest/eng-lp
RAIL_TEST_POSTGRES_PORT=55447 docker compose --env-file /dev/null -p eng-lp -f infra/containers/compose.test.yaml down --volumes --remove-orphans
```

Tests use C/P's real migration manifest, G/H/J/R implementations, LA's real
compiler/browser code and a synthetic **unbilled** model transport. Cached
Chromium is used; `LP_CHROMIUM_EXECUTABLE` can select an existing installation.
No browser/model downloads, live source collection or hosted-model calls are
required. All test data and simulated human actions are synthetic.

A real run still needs an independent profile/model/family/revision, actual
qualification (JSON response behavior, token/context bound, capacity; images and
image bound for pages), owner-provided environment credentials, dated rate card,
registered raw storage/evidence and the host's component ports/DB permissions.
G enforces the confirmed $5 campaign/$3 rolling restricted/$2 daily document
caps and role allowances. LP does not bypass them. No live independent capacity,
real pre-label quality or acceleration has been demonstrated; use blind/manual
labels until these prerequisites are satisfied. Measured hosted spend here: zero.

Research: local contracts/provider code were read first. Ref returned “Not enough
credits”; [official Psycopg transaction documentation](https://www.psycopg.org/psycopg3/docs/basic/transactions.html)
was used to verify transaction/savepoint behavior.
