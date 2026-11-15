# Contract freeze decisions

Authority: RULINGS-FINAL (including F17–F24), the plan's complete wave-zero
section including PD-W, and lane C. Source hashes are in `sources.json`.
The common coding brief assigns shared progress/dashboard updates to the
orchestrator. No runtime, dependency manifest, migration implementation or
real capture is changed here.

The review units are the tests; evidence/value/job/document schemas; model/tool
and widget/stream/review schemas; writer rows and ownership/migration manifests;
binding generation and acceptance checks; shared fixtures. Expanded JSON is
reviewed against its named source sections and the table/key inventory, rather
than treated as runtime implementation.

1. **Closed envelopes and nulls.** Model arguments are flat and have every key
   required, including unused fields. Host requests wrap `{arguments, context}`;
   only the host fills `RequestContext`. Normalized internal and writer rows
   likewise use explicit nulls. Typed maps are limited to named variable-shape
   exceptions: source attributes/qualifiers, declared dimension maps, JSON
   Schema documents, keyed tables/lineage, and development-fixture expectations.
   Their values have a schema; there is no unrestricted `additionalProperties:true`.

2. **IDs and names.** Database row IDs are UUID strings, hashes are 64 lowercase
   hex characters, and semantic keys/opaque tool handles are bounded strings.
   The `h_` plus 128-bit hexadecimal encoding is checked on stored result rows.
   Model request semantic IDs are at most 120 characters; geo codes at most 32;
   query strings at most 240; catalogue limits 1–50; document limits 1–20;
   statistics filter values at most 30 per slot and retained group keys at most
   eight. These complete PD-W's otherwise unspecified bounds. Spec examples
   using `w_pkm`/`P` as illustrative database IDs must use real UUIDs at runtime.

3. **Cut features.** Native annual and quarterly statistics are enabled. Public
   as-of, roll-up and page-mode fields remain present but accept null only;
   publisher checks accept `none` only. `analyze` enables span difference and
   percentage change. Only index-to-base, append and the three cut annotation
   kinds are exposed. Five presets plus `auto` are accepted on creation. Full
   future field names remain; deferred values fail validation. Catalogue
   `dimensions` is a valid request with explicit `DIMENSIONS_UNAVAILABLE` output,
   because the accepted bindings still describe their dimensions (PD-P/W).

4. **Exact values.** All measured values and money use decimal strings, including
   rescale `scale`; this applies W 3.7's numeric-transport rule over W 3.9's
   illustrative `number` spelling. Counts, sequences, micro-dollar amounts and
   geometry use their specified integer/number types. Stored observations permit
   only publisher statuses/reasons. Computed missing reasons and `partial` stay
   in results. Coverage's guard floor is the exact rational string `2/3`; a
   rounded coverage fraction is display metadata, not a threshold.

5. **Writer envelopes.** `{table, record, row}` is the normalized write shape.
   Typed facts carry the core record separately, with its kind constrained to
   that table. This avoids confusing `fact.money_flow.kind` or
   `entity.funding_record.record_kind` with the envelope discriminator. `id`
   equality and `(id,kind)` database keys are T/DB checks. Normalized rows include
   generated/default fields except database search-vector internals. `x-key`
   identifies the complete scoped key used by references; it does not prescribe
   replacing M's surrogate primary key plus scoped unique key. All conv/serve
   children include workspace scope. Typed numeric document cells need a status;
   raw text/header cells can have no numeric status/reason. Tool-call `args`
   stores flat arguments, with `tool_name` in its own column. Variable property
   qualifiers need the producing component's declared property-schema check.

6. **Migrations.** Apply only the manifest entries in manifest order. Names for the
   otherwise unexpanded DA reservations are `0002_roles.sql`,
   `0003_schemas.sql`, `0004_app.sql`, `0005_ops.sql`, `0006_raw_acq.sql`.
   There is no production `0020_tests.sql`. The 80-table inventory includes
   organisation, party role and reader cells, excludes future business tables,
   and counts migration/queue metadata separately. Deferred references remain
   nullable columns; the later owner adds their foreign keys.

7. **Jobs and models.** PD-D's immutable `JobContext` carries optional attribution
   as explicit nulls; submit/launch/wait/retry/cancel take one `context` instead
   of conflicting top-level scope copies. Processor manifests include
   `queue_key`, payload/result schema URIs and both duplicate-effect and
   killed-at-publication test references. The registry lists only the 20 cut
   kinds; it is not an executable handler registry. `event_fields` selects from
   bounded metadata in `EventData`; J must enforce the declared subset. Remote
   model references are discriminated agent/job unions; unknown usage and
   settlement remain null. Costs are integer micro-USD. `hosted` is the public
   profile alias, not a provider identity.

8. **Internal ports.** PD-W positional signatures are normalized into named
   request envelopes for static bindings. Storage byte streams stay `BinaryIO`
   at the in-process boundary, never base64 JSON. Reserved parser fields remain
   in `doc-model/1`; absent output is null/empty and unsupported OCR is an explicit
   status. Geometry is top-left relative to the rotated CropBox. Page manifests
   keep thumb/view hashes; DPI is fixed at 36/150. F19 retains full news and
   shows the cited excerpt plus original link; no opt-out detector is introduced.

9. **Results and UI.** Compact tool data limits rows/hits/entries to eight;
   stored output permits the full typed result or table up to 50,000 rows. The
   host additionally enforces the 2,000-token preview and 10,000-row/2-MiB
   transport-page limits. `complete` describes stored completeness. Server
   stream events use snake_case; client payloads use camelCase. Nested canonical
   spec/IR/table/cell/locator documents keep their canonical keys. Client claim
   text is resolved text; quote refs, provisional labels, blocked links and fetch
   candidates survive projection. Source verification is derived only in the
   client projection. Semantic part IDs and replay sequence have separate roles;
   error IDs use `err:<run_id>:<operation_id>`. Coverage is drawn now, the six
   specified later parts plus approval are typed but deferred. The layout-save
   endpoint is fixed as `PUT /api/reports/{id}/layout` under PD-K.

10. **Review.** Assisted bundles require a prelabel; blind bundles omit that
    field entirely and cannot carry proposer/model identity keys. Labels include
    explicit `correct|needs_change|unsure` and human confirmation fields for F21.
    H checks issued hash/assignment, allowed item/revision/label space, actual
    reviewer authorization and independent model family; the schema cannot prove
    a person acted. Held-out answer/page schemas require confirmation identity
    and time. Audit policy is at least five percent and at least one per nonempty
    bundle. Corrections from held-out material never enter training.

11. **Fixture truth.** Source hashes pin the actual local quotation text,
    synthetic PDF and synthetic HTML bytes. They do not assert a current
    publisher capture. Statistics has 28 requested cells but only the plan's
    quoted facts as source inputs; unquoted requested cells explicitly say
    fixture-unavailable. The AT change oracle is `4172`, `40.650881808438%`.
    HU's missing endpoint is refused without substitution. EU's suppressed base
    is preserved. Synthetic complete series alone promise versions 1–5. Grant
    review decisions and scope/time UUIDs are synthetic variants. No real audit
    cost text/page is invented: B/E/Z must select it after capture and parsing.

12. **Enforcement boundary.** Cross-workspace references, stale versions,
    task-time equality, row counts versus columns, quote support, locator/box
    equality, stored-hash prefixes, accepted links, budget admission and
    append-only persistence require the owning service/database tests. C's
    negative fixtures specify those outcomes; C does not claim those services
    have run. Static bindings intentionally do not replace JSON Schema validation.
    No service stand-in was added.

The validator was checked against the official [jsonschema referencing
documentation](https://python-jsonschema.readthedocs.io/en/latest/referencing/).
Ref returned `Not enough credits`; the fallback search located this primary
source. No source data fetch or hosted-model call was made.

## Wave-zero integration amendments

- The 17 implemented migration filenames matched the frozen manifest. No file
  was renamed or edited after merging. `0016a_scoped_keys.sql` is a new DC
  correction: it adds the two missing workspace-inclusive unique keys on
  `serve.result_input` and `serve.report_item` without replacing their primary
  keys (M 3.1/3.10/3.12). C reserves it between 0016 and 0017a; 30 reservations
  now exist, of which 18 are implemented in wave zero.
- Writer rows use the real `acq.rights_check` signal columns (`tdm_header`,
  `tdm_meta`, `content_signal`, `terms_url`, `terms_review_status`,
  `policy_version`), as named by A 3.12 and delegated by M 3.2. They replace the
  invented `header_signals`/`meta_signals` maps. F19's retention/display defaults
  and absence of opt-out processing remain unchanged.
- `core.edition.publisher_released_precision` follows DA's existing column;
  M 3.3 requires precision beside `publisher_released_at` without fixing its
  spelling. No database column was renamed.
- Database writer `serve.widget_version` uses `result_id` (M 3.12); the wire
  VersionEntry's `execution_id` maps to it and is not a second stored column.
- Writer rows now include `ops.run.request_id` (PD-D attribution) and
  `ops.admin_action.workspace_id` (scoped audit/idempotency).
- `table-keys.json` explicitly records storage-only search vectors `lex` on
  `doc.chunk`/`catalog.term` and the `record_kind` discriminator on money flows.
  Other typed rows use the default `kind` discriminator from the separate
  record envelope. These are representation mappings, not missing business data.
- The three `raw.artifact` fields `source_id`, `retention_class`, and
  `source_artifact_sha` remain reserved for R's `0018e_storage_register.sql`
  (PD-C/F22). Column availability is explicit in `table-keys.json`; a wave-zero
  pass does not claim that R's storage integration exists.
- The live C storage audit checks all 80 table names, projected writer columns,
  scoped reference keys, and typed envelope foreign keys using P's runner.
  It reports every unclassified difference rather than dropping unknown fields.

## Wave-two budget port and document grants

T §3.6 and F17 apply the campaign/daily/restricted money caps to hosted calls.
RoomLeft stays closed; nullable money_left denotes no monetary cap for course,
not unknown usage, a zero balance, or an invented integer infinity. The gateway
projects diagnostics out; calls remain limited, hosted state cannot stop course,
and unknown rates remain a reservation refusal. J must handle nullable limits.
S's additive 0019b reaffirms doc_writer raw functions and grants only id/workspace_id
reads from ops.run for attribution. job_runner must not gain evidence writes (M §3.14).
