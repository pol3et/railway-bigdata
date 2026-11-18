# Typed statistics execution (B1)

`ask/2` is a closed intent contract in `contracts/schema/ask.schema.json`.
Measures, places, sets, frequency and period each name an origin. There is no
measured-value slot. `compile_ask` verifies structure and provenance, chooses
native bindings from a frozen `Catalogue`, resolves periods and country sets,
checks the operation chain and returns a hashed `Pipeline`.

```sh
railway-engine ask run tests/fixtures/ask/q1.json \
  --database-url postgresql://postgres@127.0.0.1:55430/YOUR_DATABASE \
  --question 'passengers in hungurary in 2010-2015 vs austria' \
  --territories tests/fixtures/ask/territories.json
```

Use the original message with `--question` for `heard` provenance. Omitting it
does not manufacture proof. Application callers can supply `trusted_context`
for origins that refer to a stored Ask or selected widget. The original text is
used only for a verbatim-substring check; rule checks receive typed facts.

The CLI freezes catalogue and values under one repeatable-read database
transaction. Its connection needs the existing catalogue/statistics read roles
and temporary-table permission for exact PostgreSQL arithmetic. Connection
errors do not echo the supplied URL. There are no model calls or canonical
writes. JSON output contains the restatement, coverage, every native and derived
cell, claims, evidence routes, rendered view definitions and verified repair
patches. `--auto-repair` enables declared safe repairs with stated assumptions.

Operations: series can be indexed, appended where compatible, selected at a
point, summarized, or changed between exact endpoints. A cross-section can be
ranked and a ranked table reduced to top N. `change.pct → rank → top_n` is valid.
Country aggregates return a scalar for one native period; time aggregates
return one statistic per country, with extrema periods retained. Time sums need
complete additive flows. `unit_scale` uses reviewed mass scales from
`config/calculations/unit-scales.json`; no model-supplied factor is accepted.
Unsupported operations and incompatible shapes fail before execution. Missing endpoints remain explicit
empty cells; they never become zero. Competition ranks share ties and use a
deterministic country order for display; top N keeps exactly N available rows.

New text submissions must include `requested`, an independent checklist of
requested operations, source indices, scope, endpoints and units. The
`ask.requested` done-check follows selected output dependencies and checks this
checklist before publication. Repairs retain all valid original fields; invalid
operation/function/unit codes may be corrected using typed feedback. Unit codes
are checked against compiled output semantics, and point selections/period
filters can cover the same requested period. Empty geos inherits the selected
set; named groups bind to compiler-selected members.
Language interpretation remains the model's job: this gate proves coverage of
declared intent, not that the model correctly understood every word. Legacy
saved Asks remain readable, and explicit user-selected continuations authorize
their own changed scope. Repeated rejected plans stop with checked native
evidence and the named omitted calculation, where any evidence is available.

Rule packs in `config/rules/` are schema-validated, have immutable version pins,
and are included in the contract digest. Offered repair patches are compiled
again and must have coverage. `scripts/pin-rules.py` pins a new pack version.
`contracts/generate.py` produces bindings and the digest.

A1 owns production territories and sets. The adapter is `ask/catalogue.py`;
the explicit test territory file is a small fixture, **not a production table**.
Before A1 integration, supply that fixture only when running fixture demos.
The two demo tests use synthetic cell values to prove 11/12 and 32-country
coverage, citations, missing propagation and ordering. They do not establish
live Eurostat counts. A separate CLI integration test reads published fixtures
through the real database boundary.

The existing RequestScope, grammar and E1/E2 paths remain available in wave 1.
Run `./scripts/check AP` for the new compile/rules/CLI path, `V` for operations,
and the lane's regression matrix before publishing.

Persisted calculation outputs include the exact checked step, output shape and
operand measure descriptions. Presentation version 2 derives measure labels and
period/window wording from this metadata, including pair-shaped outputs without
a single `geo`. Display precision is separate from exact stored values and
per-cell evidence; selecting or sorting a calculation retains its measure.
