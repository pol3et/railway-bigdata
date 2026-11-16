# Widget presets (VW)

`compile_view` is a pure compiler for `key_number`, `line`, `bar`, `table`, and
`source_comparison`. It consumes V's complete `ExecutionResult` and `Source`,
validates C's schemas, and returns `view`, `render_tables`, `cells`, `render_hash`,
`layout_hints`, and `allowed_presets`. No network, database writes or model calls
occur in this function. Inputs are copied, never changed.

```python
from railway_engine.widgets.presets import materialize_snapshot

# saved = WidgetVersions(connection).read(context, widget_id, version)
packet = materialize_snapshot(
    saved["spec"],
    saved["execution"],
    resolved_source,
    executor=executor,  # V.Executor(connection), for shared summaries
    citations=citations_by_id,  # existing C CitationRef objects
    cell_metadata=cell_metadata,  # row_id -> column -> established metadata
)
```

`resolved_source` must describe the saved execution's complete source and grain;
it must not be an independently fetched/latest source. The adapter accepts
coverage, uncertainty, value origin, derivation and text strength as optional
cell metadata. Chart-read values require supplied uncertainty; partial cells
require coverage. W's source metadata adapter describes where producers persist
those facts. No uncertainty, coverage, provenance or source is fabricated here.

W owns the immutable spec and version write. Its current bounded projection is
left unchanged. The W/TW/ST composition owner must call this read-side port and
project the returned view/tables/cells as one coherent presentation snapshot.
For U's `StreamClientWidget`, use a copy of the saved spec with `view=packet.view`,
`renderTables=packet.render_tables`, `cells=packet.cells`, and map the snake-case
layout hint keys to C's camelCase stream keys. Keep the saved widget/version IDs.
The compiled view is a presentation projection, not a rewrite of the persisted
spec or its provenance hash. Validate a requested preset before a W edit where
VW's stricter shape guards apply. Do not publish an incompatible chart first.

## Materialization rules

- `auto` chooses statement-role comparison, then a compatible time line, otherwise
  table. A key number requires one explicitly selected decimal row. Bar allows
  at most forty rows; line requires at least three periods and at most twenty
  series. Duplicate coordinates or an omitted native-period row are refused;
  source producers must provide the complete grid and explicit missing reasons.
- The main table preserves exact decimal strings and original row IDs. Server
  metadata in reserved `_vw_*` values binds every rendered mark to its widget,
  committed version, original row, column, cell index and render hash. Inputs
  using that namespace or disagreeing value/cell copies are refused.
- Line segments are materialized server-side, stop at nulls, and take the
  destination's status. `break` adds an axis tick without inventing a data gap.
  `not_applicable` and `outside_span` never produce grey bands. All other missing
  reasons retain labels; no browser interpolation or zero substitution occurs.
- A partial value below exactly two-thirds coverage becomes a labelled null in
  every render table. Reporting-member labels distinguish visible partial
  quantities. Unverified text stays in quote cells. Chart-read error endpoints
  use server Decimal arithmetic over supplied uncertainty.
- V computes analytical summaries. VW only formats its exact endpoint/change
  output and refusals. Status call-outs name the affected stored rows.
  Summary annotation values include `_vw_first_period`, `_vw_last_period`,
  `_vw_first_value`, `_vw_last_value`, `_vw_difference`, `_vw_percent_change`,
  `_vw_observed`, `_vw_expected`, `_vw_frequency`, `_vw_series_label`,
  `_vw_unit_code` and `_vw_unit_label`. Decimal values retain V's strings and
  unavailable values remain null; percentage division retains V's existing
  12-place calculation policy. Only display rounds percent to one decimal,
  half away from zero, with explicit signs. `_vw_text` remains a readable
  fallback. Missing-endpoint labels and change-refusal detail accompany nulls.
  Single-period read-side summaries expose their one value without a comparison.
  These additive fields use ExecutionRow's existing scalar map, not spec fields.
- `contracts/display-labels.json` owns unit words. `contracts/generate.py` emits
  Python and TypeScript label tables and derives country names from the reviewed
  `config/catalogue/geographies.json`; there is no separate client dictionary.
  Unknown codes remain verbatim. New derived titles use names; validation accepts
  the exact legacy title as well. Reading/rendering does not rewrite saved titles.
- `render_hash` hashes sorted-key, compact UTF-8 JSON of view, tables and cells
  before stamping the hash into those tables. It includes widget/version
  identity and excludes elapsed timings. It is separate from W's spec hash.

Only canonical slots are accepted. Client-written IR, deferred facets, publisher
comparison, log scales, visible-series filters and estimate toggles are refused.
`validate_spec` also checks unique item IDs and synchronized parameter bindings.

See `web/src/widgets/README.md` for the mount, controls and complete lane checks.
