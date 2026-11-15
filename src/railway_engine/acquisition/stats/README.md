# Checkpoint statistics

This component owns the two all-country Eurostat passenger datasets and the English KSH `sza0016` interurban table. It never creates roll-ups, catalogue rows, or substitute numeric values.

`parse_bytes(bytes, dataset)` validates the frozen publisher header, dimensions, grain, decimal syntax and cell uniqueness before returning a batch. Decimal transport uses strings and retains the original `value_raw`. Publisher status strings remain in `flags` and attributes; `z` means `not_applicable`, and confidentiality `C` means `suppressed`. An absent position within the complete snapshot's common period domain is an explicit null `not_observed`, with `row_absent=true`; positions outside that domain are left to the query layer. Such absence locators use ordinal zero as a table/header anchor, never as a claim that a publisher row exists. The window decoder refuses absent rows explicitly.

The annual and quarterly series remain distinct. The quarterly population note is **Detailed reporting only**; KSH's is **Interurban passenger transport**. No national values are spliced into Eurostat's annual series. National columns retain million passengers and million passenger-km with explicit unit multipliers. A change over 25 percent between consecutive national years emits a `possible_break` diagnostic containing both unchanged values and the locator.

Counters distinguish `publisher_rows` (physical CSV data rows), `source_rows` (selected source cells, two per KSH row), `source_values`, `source_missing`, `absent_cells`, and `observations`. Not-applicable cells are excluded from `expected_cells` and `gaps`. `flags_collected=1` means the parser read the publisher fields, not that every cell carries a flag.

Discovery supplies six item references: TOC, two dataflows with `references=descendants` (each raw XML includes its DSD and codelists), two complete SDMX-CSV responses, and KSH CSV. `collect_slice` reconciles numeric counts against the captured TOC before publishing a source. Async extraction responses/statuses/final data all pass through the same real capture gateway, with bounded polling. No response URL supplied by an XML document is followed. Repeated identical bytes/configuration reuse the edition and reading.

T's functions own publication clocks, record reuse, memberships and the transaction. `publish_batch` preserves an existing caller transaction; on an autocommit connection its transaction commits the publication. The J handler computes before entering the lease fence, then publishes facts and job success in the same transaction. The synchronous `StatisticsAdapter.parse(ctx, artifact)` uses `ctx.store.db`, publishes with T, then yields C's complete writer-shaped `Record` envelopes with actual clocks. Adapters never submit jobs. `register_sources(db, windows)` registers discovery and the decoder with R; final process composition belongs to the integrator.

`processors.json` embeds the frozen C job schemas for J's standalone registry validator; those schemas remain canonical under `contracts/jobs/`. Source/bootstrap and registry setup is explicit. A adds no migrations or grants. Current tests use a disposable bootstrap connection. S's restricted `acq_writer` grants alone do not cover source/registry setup and the table lookups; final service-role composition is not claimed.

Run the component through P's existing loader:

```sh
python -m railway_engine component acquisition.stats collect --slice checkpoint-statistics
```

It uses the supplied `RAIL_DATABASE_URL`, `RAIL_RAW_ROOT`, `RAIL_WORKSPACE_ID`, optional `RAIL_USER_ID`, and `RAIL_OUTPUT_ROOT`. The raw root must pass R's external-drive marker check. The default small evidence manifest is `output/checkpoint/statistics-capture.json`; `--manifest` changes its location. The proposed `railway_engine acq collect` alias is not supplied by P's current dispatcher.

Current provider integration blocker: R's `MEDIA` allowlist rejects Eurostat's `application/vnd.sdmx.structure+xml` and `application/vnd.sdmx.data+csv`, and KSH's `application/octet-stream`. Collection fails explicitly with `UNSUPPORTED_TYPE`. A does not modify or bypass the provider's media policy. R also requires `warcio==1.8.1`, absent from P's current lockfile; it was installed only in the lane environment for verification.

The small fixtures are public publisher extracts with full-capture and fixture hashes in `tests/fixtures/A/manifest.json`. They are development inputs, not held-out answers. The numeric oracles come from the approved plan. Actual CSV confidentiality overrides the plan's earlier `not_observed` description for Hungarian annual 2015–2023; the values remain missing with their published `C` codes.

Scoped checks:

```sh
RAIL_TEST_POSTGRES_PORT=55443 docker compose --env-file /dev/null -p eng-a -f infra/containers/compose.test.yaml up -d --wait
./scripts/check A
RAIL_TEST_POSTGRES_PORT=55443 docker compose --env-file /dev/null -p eng-a -f infra/containers/compose.test.yaml down -v
```

The A harness uses `infra/containers/test_support.py`, `RAIL_TEST_DATABASE_URL`, and the real manifest dependency closure `DA,DB,DC,T,S,R,J`. No private migration prefix or provider stand-in is used. Synthetic HTTP responses and test drive markers are explicitly test fixtures.

Sources: [Eurostat SDMX 2.1 data queries](https://ec.europa.eu/eurostat/web/user-guides/data-browser/api-data-access/api-detailed-guidelines/sdmx2-1/data-query), [structure queries](https://ec.europa.eu/eurostat/web/user-guides/data-browser/api-data-access/api-detailed-guidelines/sdmx2-1/structure-queries), [async protocol](https://ec.europa.eu/eurostat/en/web/user-guides/data-browser/api-data-access/api-detailed-guidelines/asynchronous-api), [KSH publisher CSV](https://www.ksh.hu/stadat_files/sza/en/sza0016.csv).
