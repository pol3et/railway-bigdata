# Checkpoint project acquisition (B)

This component owns the three CINEA CSV decoders, current eForms notices for the
Koralm example, a bounded RSS/Atom keyword poll, and the ten-document seed list.
All captures use R's hash store and HTTP gateway. No model is called, no legacy
TED parser is implemented, and no grant-to-project matching decision is made.

## Commands and composition

P exposes components through `python -m railway_engine component NAME ...`.
The plan's future `acq` aliases do not exist in P and are not changed here:

```sh
python -m railway_engine component acquisition.projects --output output/checkpoint/projects.json collect --slice checkpoint-projects
python -m railway_engine component acquisition.projects --output output/checkpoint/documents.json fetch --seed config/sources/documents.yaml
./scripts/check B -q
```

Supply `RAIL_DATABASE_URL` and `RAIL_RAW_ROOT` through the environment. The raw
root must be on the mounted T9; the component never reads credential files.
`--capture-only` validates source rows and emits counts without claiming canonical
publication. Failures are explicit per-source results and a nonzero exit. A
successful empty search is distinguishable from a timeout, rejected schema or
an unavailable source. The thin search is capped at eight pages of 250 matches.
Only eForms subtypes are returned as XML candidates; parsing also requires an
explicit Koralm railway/tunnel name in the procurement project text.

`registry.manifests()` expands references to C's canonical schemas in the owned
`processors.json`; `registry.install(connection)` registers them through J.
`adapter.register(source_id)` installs the portfolio discovery adapter and parse
continuations in R. P/Z must call this in each worker process (or provide their
owned package entry point). There is no private source registry copy here.

P pins psycopg, PyYAML, jsonschema, pypdf 7.1.0, warcio 1.8.1 and
cryptography 50.0.2 in the runtime (the public KSH PDF uses AES). The document
extra pins fonttools 4.68.0 for PDF font inspection. R already documents warcio. Raw acquisition
and structured parsing do not require PDF models. `certifi` supplies the current
CA bundle for the live CINEA retry; TLS verification remains enabled.

## Semantics

CSV headers are frozen to the actual publisher fields, not inferred columns.
Identifiers stay strings. Amounts remain decimal lexemes; project EU funding and
participant contributions are `commitment`, with separate `project`/`participant`
grains. EUR is a programme rule. Native participant rows have grant-scoped
identities; names never merge organisations. Location fields are region names,
not manufactured NUTS codes. The NUTS version remains unknown.

Semantic hashes exclude only `LOAD_DATE`, ignore row order, and retain duplicate
multiplicity. Publication uses T's dataset/edition/reading APIs under a source
lock; the same semantic content and parser configuration reuse a published
reading. Evidence and typed rows publish atomically. Fiche refs identify their
original artifact and CSV cell. Records carry the frozen wire envelope only when
the host supplies actual reading/evidence IDs and clocks.

A notice identity is scoped to its published notice; procedure/publication IDs
remain typed. Award values and estimated budgets are separate canonical kinds,
with publisher currency and exact XPath evidence. No total project cost, payment,
legacy contract or accepted cross-source link is inferred.

News retains full bytes and exposes excerpts, following F19. Feed candidates are
registered as `acq.link_ref` rows (the frozen cut has no news-candidate table).
There is no broad article crawl. Document manifests contain handoffs and hashes;
PDF inspection is an acquisition predicate, not E's document parser. A scan
needs a majority of pages without text and page-sized raster resolution; an
accepted scan still needs visual readability review. Rejected scans remain
explicitly unavailable, with their captured hashes.

## Known provider acceptance blockers

The merged T writer rejects `record_kind` even for the required funding-record
business field. The three grant publication/idempotency/rollback checks fail on
that exact guard. R rejects standard `application/rss+xml` / `application/atom+xml`
media; two feed conformance checks fail there. Tests retain these real failures;
no provider stand-in, grant widening or foreign-file edit hides them. Separate
participant and generic-XML feed tests prove the downstream B paths.

Production role composition also needs integration: S/R do not yet grant all raw
source/link lookup and registration operations to an acquisition runtime role.
B's acceptance uses a disposable bootstrap database, never claims runtime-role
qualification. No new B migration is reserved or necessary. Tests use P's
manifest runner with the actual DA/DB/DC/T/S/R/J owner closure.

Integrated role setup: deployment calls `registry.install` with the deployment
connection before acquisition. The acquisition CLI uses `RAIL_DATABASE_URL` as
`acq_writer`; processor registration is not a runtime privilege. R uses the
separate `RAIL_JOB_DATABASE_URL` for host-budget operations. Canonical publication
still uses T, with source/fetch/link registrations restricted to S-granted fields.
The retained fixtures now exercise RSS under the registered ORF feed identity
and exact URL, rather than expecting any arbitrary host to accept feed media.
