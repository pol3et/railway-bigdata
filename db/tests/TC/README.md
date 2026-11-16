TC implements the database and contract portion of b-truth at base `97cfcd4`.
Run `RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres ./scripts/check TC`.
The support creates/drops unique test databases, including a pre-TC upgrade and
replay case. It never starts or stops the shared server. The `test_time_compatibility`
cases reuse T's existing assertions with all TC migrations applied.

The five migrations are ordered 0026a–0026e; the two new tables make 82 tables on
this pinned base. Later integration must merge other lanes' migration registries
and regenerate web bindings. Do not change any already applied migration.

Manifest interface details are canonical in `contracts/schema/truth.schema.json`:

* `manifest_candidates(family,source_asof,system_asof)` returns partial body sections.
  Call catalogue/statistics/records/documents/decisions in one REPEATABLE READ
  snapshot. Merge each array by identity-set union, including nested catalogue and
  representation arrays. Add version=2, resolved times and selected_results.
* `register_manifest(context,body)` validates and sorts the identity arrays, then
  returns the server SHA-256 over UTF-8 PostgreSQL jsonb text. Never compute the
  digest from Python JSON. Registration and snapshot result save share one short
  transaction. Registration cannot replace a task's body; no transaction spans a
  model call. Keep the existing 50,000 statistics-row bound in the host.
* `selected_results` entries are `{result_id,manifest_sha,widget_ref}`. A non-null
  widget_ref is `{widget_id,version,render_hash}`. Include the selected result's
  entire earlier manifest closure in this task's identity sections. SQL validates
  scoped result/version identity. The host verifies render_hash with the compiler
  for that pinned version; render_hash is not the stored spec_hash.
* `manifest_rows(context,sha,family,ids)` returns an array, restricted to 256 UUIDs.
  Families: records/passages/chunks/tables/cells/evidence. For cells, ids are table
  IDs and each returned composite cell key must be pinned. Records include their
  typed `data`; decimal money/observation values remain strings. Passages include
  the existing search projection metadata. Chunks include only pinned passage
  joins in their `passages` array. An excluded ID returns no row; wrong scope or
  capability refuses.
* `manifest_search(context,sha,args,vector=None)` returns keyword/vector/merged
  chunk-ID arrays, keyword_engine, documents_considered and failures. args admits
  query, document_id, project_id, language, doc_type, date_from, date_to, limit.
  The optional vector is `{model,revision,values}`. Only pinned embedding composite
  keys participate. Keyword search uses the existing built-in PostgreSQL engine;
  RRF uses 1/(60+rank). Result paging remains the saved-result adapter's job.
* `record_captures(selection::jsonb)` accepts selected record/reading/fetch triples,
  and validates the actual observation membership. Use observation_occurrences to
  choose the triples. The legacy uuid[] overload stays available for old callers.
* New manifested result writes require evidence_manifest_sha and pinned lineage.
  Current task/run ownership stays strict. Direct control/undo has no chat context
  and must name refreshed_from_id with the same source digest and times. Legacy
  saved results retain null; no implicit upgrade. Resumed runs remain deferred.

TI owns actual fetch-ID propagation, money reprocessing and group-proof consumers.
TF owns freeze/load adapters, quotes, compose.truth.yaml, smoke.py and system.py.
The UI's quote display and generated TypeScript belong to the integrator/b-xweb.
No runtime stand-in or alternate production interface is installed by TC.
