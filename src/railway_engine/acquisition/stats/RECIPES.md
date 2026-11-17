# Reviewed statistics acquisition (PR 3)

`recipes.Recipe` admits explicit HTTPS GET requests, string query parameters,
exact source identities, exact media types, pinned metadata hashes, a profile
digest, completeness and refresh scope. Discovery is an ordered request list;
configuration cannot load code, evaluate expressions or follow arbitrary links.
`manual` and `external` refresh strategies describe who initiates acquisition;
this module does not implement a timer or alter the existing refresh scheduler.

The complete synthetic example is
`tests/fixtures/A/station_counts/manifest.json`, with `data.csv` alongside it.
It is test data, not publisher evidence. Its profile adds the operator dimension,
preserves `1 234,500` as raw text and `1234.500` as a decimal string, and represents
the confidential cell explicitly. No Python dataset registration is needed.

An import package has exactly `schema_version: statistics-import/1`, `profile`,
`recipe`, and `captures`. Each capture declares its request key, SHA-256, byte
count and media type. Bytes must already exist at the raw store's canonical
`Storage.key(sha)` path. Every file is opened without symlinks and verified before
any fetch or reading is written. Captures have `local_import` provenance and
their own capture clocks. No catalogue proposal is accepted by this command.

Use the existing component command/environment contract:

```sh
python -m railway_engine.acquisition.stats import-manifest --input /absolute/package.json --manifest /absolute/import-result.json
python -m railway_engine.acquisition.stats acquire-recipe --recipe /absolute/recipe.json --profile /absolute/profile.json --manifest /absolute/package.json
```

The latter writes an importable package. It uses the ordinary capture gateway,
which retains immutable responses before decoding, enforces robots and host
budgets, and checks media exceptions at every final URL. Recipe exceptions are
bound to the exact source key and fully expanded URL (including query parameters).
Host spelling is normalized the same way as the gateway (IDNA, lowercase and
trailing-dot removal). Exceptions do not propagate across redirects. Both commands administratively register
the explicit source and processor before acquisition/publication; use the
existing authorized component database role configuration.

SDMX CSV 1.0 recipes additionally require `sdmx.dataflow` and `sdmx.structure`,
each containing `agency`, `id`, and `version`. The pinned structure bundle must
contain exactly those identities, the dataflow's exact DSD reference, ordered
dimensions, and all referenced concepts/codelists. Data codes must belong to
their retained dimension codelists. References are resolved only inside captured
metadata. Newly changed metadata requires a reviewed profile and recipe revision.
Schema drift pauses the source homepage and all declared recipe request hosts.
Other SDMX wire formats, JSON-stat and XLSX remain disabled.

`binding.input_body` retains the full canonical profile and recipe snapshots,
their full digests, all captured input hashes/roles, and processor version in an
immutable `raw.manifest`. Job payload `config_digest` binds the profile's config
digest to that manifest hash. Workers resolve the retained snapshot; they never
open a mutable profile file. Old manifests remain limited to content-locked v1
profiles. New readers use version 2 of the existing `acq.stats_parse@1` processor
and its unchanged payload/continuation schema.

The writer uses profile unit multipliers and completeness. Changed immutable
unit/population semantics get a separate series key; parsing-only revisions can
reuse unchanged series and facts. Changed scopes receive distinct edition keys.
Published readings and their clocks are never rewritten. The three passenger
profiles and freight retain their original identities, series keys, completeness
and byte oracles, including KSH's historical complete publication scope.

Authorized evidence targets carry the exact reading's retained input manifest.
The worker calls `registry.resolve` with that profile, never a dataset inferred
from CSV text or encoding. Existing v1 callers of `parser.decode_window` retain a
compatibility wrapper for identical locked layouts; new callers pass `profile=`.
Absent locators return `ROW_ABSENT`; mismatched profiles/keys fail closed.
The authorized reading source controls interpretation even when content-addressed
storage first registered the same bytes under a different source.

The scheduler, grouping receipt tables, document/news routing and legacy parser
oracle are unchanged. `FetchGateway(media_policy=...)` and
`publish_batch(profile=...)` are optional backward-compatible additions. Generic
recipe acquisition is an explicit component command; scheduled Eurostat refresh
continues to use its existing acquisition/grouping interfaces.
