# Review and labels (lane H)

H implements hand-picked review, safe returns, append-only decisions, exact
identifier proposals, demand items and the held-out fence. Policies are off.
There is no matcher model, calibration, automatic rejection or trained judge.

## Runtime and commands

P's installed loader uses `component review`:

```sh
python -m railway_engine component review bundle --list output/reviewed-list.json --output output/bundle.json
python -m railway_engine component review import --return output/label-return.json
# Equivalent component entry point:
python -m railway_engine.review import --return output/label-return.json
```

The host provides `RAIL_DATABASE_URL` (the `review_writer` service connection),
`RAIL_USER_ID` (the authenticated person's UUID) and `RAIL_WORKSPACE_ID`. No
credential file is read. The caller must not take that identity from the returned
file: intake compares the file's labeller with the authenticated actor, current
active user and issued assignment. Bootstrap provisioning/authentication remains
with the platform. A failed command returns 2; missing environment returns 78.

A reviewed list contains `assignee` (an active account UUID), `mode`
(`blind|assisted`), optional `pool` (default `dev`), and exactly one of:

- `item_ids`: existing review UUIDs.
- `items`: objects with `kind`, `payload`, optional `subject_record_id`,
  `subject_refs` and `origin`. Pair payloads must name an existing assertion's
  acquired endpoints/predicate. No count of real candidates is asserted.

The payload and wire envelopes are C's schemas, loaded directly from
`contracts/schema/`. No private schema copy is maintained. The public client is
`Review(connection, actor_id=..., workspace_id=...)`; its operations participate
in the caller's transaction. `as_actor` is for the authenticated host, not model
input. Item-kind mismatches and unsupported/deferred effects are refused.
`label.case` is the case-confirmation registry key (the plan names the case mode,
but does not give that mode an item-kind key).

## Persistence and decisions

`0018d_review_apply.sql` and `0021b_review_reference.sql` already have H entries in
C's migration manifest; the real runner applies those entries without a new
reservation or changes to T/S. The reference migration installs the versioned
kind registry, off policies, and `rule.identifier@1`. The YAML files are public
configuration snapshots matching those seeds.

No business table is added. Issued bundle documents and import receipts use
append-only `ops.admin_action`, keyed by bundle ID/return digest. `review.bundle`
keeps its original columns. Returns retain their exact row and payload hash in
`verdict.sub_labels`. Per-row savepoints prevent an effect failure from leaving
a verdict behind. Identical imports are no-ops, including concurrent delivery.
Reports distinguish accepted intake rows, rejected rows, conflicts and no-ops;
`accepted` does not imply an accepted link. Conflicting reviewer labels create an
owner adjudication item; the previous decision stays effective until explicit
adjudication. Conflicting rows in one return never use first-row-wins.

M §3.9 settles R's “link revision” wording: apply appends a decision pointing to
the existing assertion, never a new/changed assertion. `no` is rejected; `unsure`
and `partial` cannot enter numbers. H corrects `fact.link_status_at` in its own
migration to handle these actual label-space values. S's current read column is
`number_eligible`; cost/outcome consumers require `status='human_accepted'`.
`Review.reversed_links(result_id)` reports later reversals for workspace-scoped
saved result pins. It never rewrites their lineage or stored output.

A reviewer can reverse their earlier verdict by returning a higher revision.
For disagreement, an admin supplies their own verdict and calls
`apply(item_id, verdict_id, adjudicated=True)`. Decisions record the actual actor,
verdict, effect record and predecessor. Raw mutation privileges remain denied.

## Gold and assisted review

Blind bundles contain no proposal field or hidden model identity. Assisted mode
requires LP's persisted, exact-payload prelabel, matching proposer/prompt metadata,
and a different family from `subject_refs.evaluated_model_family`. Missing
independence metadata fails closed. The import report persists
`audit_required_item_ids`: five percent of accepted prelabels, rounded up, with
at least one when nonempty. Assign those IDs to a different human in a blind
bundle. Reporting required audits does not claim that humans have completed them.

Case/answer/page verdicts retain the issued immutable payload for scoring.
Corrections that change case/page content must become a new reviewed payload;
the closed return contract carries labels, not replacement expected answers.
`register_case(case, verdict_id=...)` is the explicit owner/editor publication
step. Gold requires a persisted, current human verdict on that exact content;
self-asserted confirmation fields are insufficient. Stored confirmation identity
and time come from that verdict, not offline metadata. `expose_case` records prompt,
proposer, few-shot or evaluation use. Prompt builders must register exposure
before tuning. Exposure and promotion serialize by case ID across versions;
held-out content cannot be logged for tuning, and exposed development cases
cannot enter held-out pools. Promoting an unexposed case also hides its earlier
development versions from `eval.dev_cases`. The prompt role cannot read base
case/review tables. The content-overlap scan is deferred by the plan.

Hashing is UTF-8 JSON with sorted object keys, compact separators and finite
numbers in plain decimal form (no exponent, trailing fractional zeros or negative
zero). This is shared by Python and PostgreSQL so normalized page coordinates
survive JSONB round trips. Bundle hashes exclude `bundle_sha256`; item hashes
cover the whole payload. Return receipts hash the complete return document.

## Jobs and integration

`processors.json` contains C schema URIs. `processor_manifests()` resolves those
URIs into the inline schema objects required by J's registry. Register its four
results with `Jobs.register`: `review.bundle@1`, `review.intake@1`,
`review.apply@1`, `match.identifier@1`. All run in the CPU/admin queue with no
network or model spend. Every handler publishes its effects and successful run
state in J's fenced transaction. Retry reuses the completed result.

R is not in this base. Intake takes the frozen `Storage.open` port on
`HandlerContext.storage`; platform composition must attach it. It rechecks the
returned bytes' SHA-256 and size before parsing. No private path-based storage
replacement is shipped. The only provider stand-in is `Storage` in
`db/tests/H/test_interfaces.py`; remove that double when testing with real R.
LP supplies actual independent proposals. No proposal/model call is fabricated
by H; use blind mode when an independent proposal is unavailable.
