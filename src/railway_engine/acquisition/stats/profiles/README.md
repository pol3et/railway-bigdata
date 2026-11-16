# Statistics profiles (PR 2)

`profile.schema.json` is a closed, fully expanded configuration contract. It
allows only lexical CSV, annual/quarterly Gregorian periods, explicit column or
constant dimensions, wide value emissions, frozen title/header rows, bounded
locale policies and consecutive-year change diagnostics. Decoder dispatch uses
trusted `(family, wire_version, version)` keys: `tabular/csv/1` and
`sdmx/csv-1.0/1` currently share the lexical evaluator. Unknown fields, executable
expressions, unqualified wire versions and unsupported periods fail closed.

`registry.Profile.from_config(config)` validates and snapshots the configuration;
`.config` returns a fresh copy. `registry.decode(bytes, structure_bundle, profile)`
returns the existing Batch/Cell representation. Decimal strings preserve scale,
raw values and flags; native dimension order and extra axes survive. Explicit
`registry.resolve(bytes, profile, locator, options)` returns raw CSV windows.
It rejects incompatible selectors and reports `ROW_ABSENT` for ordinal zero.

Each metadata bundle maps SHA-256 to retained bytes. Its exact set and every
byte hash must match `metadata_hashes`; references are never resolved online.
This pins the complete DSD, its ordering, representations and codelist references
without introducing another SDMX XML decoder. The two passenger profiles pin
their separate PR 1 DSD bundles. No retained freight DSD was supplied on this
baseline, so that legacy profile declares no metadata hash. Code membership can
be frozen with dimension `codes`; `syntax: geo-code` retains the legacy syntax
check. Unit scales and column constants are explicit configuration.

`compatibility-locks.json` maps the complete reviewed configuration hash to its
v1 digest and processor identity. Only an exact match gets that alias. Never
update an existing lock to bless changed semantics. Changed configurations use
their full SHA-256 identity, processor version `2`, ordered collision-safe JSON
series keys and strict known-flag semantics. Caller-supplied legacy digests or
processor overrides are rejected. Profiles include decoder/library versions and
all numeric, period, missing, flag, locator and metadata policies in their hash.

`ProfileRegistry` retains revisions by full digest (and the locked compatibility
alias). Dataset lookup refuses ambiguous revisions. Persist `.config` as JSON
and rebuild a registry from those snapshots for offline replay; callers should
resolve revisions by digest. The bundled JSON snapshots retain the four existing
datasets, including freight. `legacy.py` is the byte-for-byte pre-refactor decoder
and must remain unchanged; it is used only by regression tests.

The public parser, writer, jobs and evidence API retain their previous signatures
and identities. Metadata validation at that facade remains in the existing
collection path, so locked profiles alone may decode without a bundle. New pinned
profiles require their bundle. Acquisition recipes, job digest binding, database
unit registration and authorized API profile dispatch belong to PR 3. A new
profile can be decoded and explicitly resolved here; it is not automatically
registered for collection or publication. The v1 facade refuses a revised profile
until that profile-aware publication/job binding exists. Legacy API window sniffing remains
until that dispatch change. No new wire formats or document routes are enabled.

The A tests compare complete ordered batches against both the immutable decoder
and PR 1 byte oracles, resolve every frozen locator through both facades, and
publish/replay against the existing writer under fixed identities. Synthetic
tests demonstrate configuration-only onboarding with extra dimensions, locale
normalization, strict flags, partial/complete scope and drift rejection.
