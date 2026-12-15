# Eurostat railway electrification — retained HU/AT profile

`profile.json` and `recipe.json` use the generic SDMX-CSV registry. Imports use an explicit manual recipe; catalogue acceptance and scheduling are separate.

The retained source contains 210 rows: HU and AT, 1990–2024 inclusive, total,
electrified and non-electrified railway line lengths with `n_tracks=TOTAL` and
`unit=KM`. These are annual stocks. They are not kilometres built each year, and
differences between stocks need not equal gross construction/electrification.
The exact annual reference-day methodology remains an owner-review item; the
profile does not invent a reference date. Catalogue time roll-up is `none`.

Original labels: `TOTAL` = Total; `RL_ELC` = Electrified railway lines;
`RL_NELC` = Non-electrified railway lines. Russian proposed metric labels use
«протяжённость железнодорожных линий», including «электрифицированных» and
«неэлектрифицированных» as appropriate. Route length and individual track length
must remain distinct. The proposal also includes English, German and Hungarian
terms, pending the lead's terminology review.

Austria's 2003–2009 rows have flag `i`: the retained current codebook defines a
receiving-agency imputation. All 21 such values retain raw `i`, carry the canonical
`estimated_publisher` status and show an imputation legend. This is not a forecast.
The new generic `publisher-flags/2` policy binds explicit whole-code effects in
the profile hash. Unknown codes fail closed; v1/legacy policies and oracles stay
unchanged. Values and flags are never repaired or cleared. The remaining 189 rows
have no publisher flag in this capture.

Data remains in printed kilometres; `unit_multipliers.KM=1000` records metres as
the physical base, matching proposed semantics `scale_to_base=1000`. Read/import
tests must confirm both raw numbers and scale. No percentage is stored as a source
observation; any electrification share must be calculated deterministically using
matching total and electrified series/periods.

Exact sources:

- [Data table](https://ec.europa.eu/eurostat/databrowser/view/rail_if_line_tr/default/table?lang=en).
- [Captured CSV slice](https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/data/rail_if_line_tr/A.TOTAL+RL_ELC+RL_NELC.TOTAL.KM.AT+HU?format=SDMX-CSV&compressed=false&startPeriod=1990&endPeriod=2024&returnData=DATA_ONLY).
- [Captured metadata](https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/dataflow/ESTAT/rail_if_line_tr/1.0?references=descendants&detail=referencepartial): dataflow 1.0, DSD 62.0, exact codelists/concepts retained.
- [Official API query specification](https://ec.europa.eu/eurostat/en/web/user-guides/data-browser/api-data-access/api-detailed-guidelines/sdmx2-1/data-query).

The CSV's `LAST UPDATE` is preserved verbatim. Observation year, publisher revision
and our capture clock are separate. Latest historical values do not prove what a
past publication contained; replay uses these retained bytes. Fixtures, manifests,
independent oracle and source receipts: `tests/fixtures/A/rail_if_line_tr/`.
The oracle was authored with stdlib CSV/Decimal/date, without importing the product
decoder, and supplemented by manually inspected historical endpoints. It is not a
human-labelled course golden set. Tests never regenerate it.

Reviewed catalogue seed: `db/migrations/0055a_line_length_reference.sql`, mirrored in
`config/catalogue/reference.json` and `config/catalogue/proposals/rail_if_line_tr.json`.
The seed adds proposed stock semantics, three metrics and default bindings, policies
and multilingual terms. Quickstart imports the pinned recipe in
`bootstrap/demo-captures.json` through the existing original-byte importer, then
validates and records audited acceptance. Scheduling remains manual. The retained
annual reference day is not asserted; no time roll-up or daily comparison is allowed. The PostgreSQL fixture test in `db/tests/A/test_electrification_intake.py` covers rollback, repeat imports, units, flags and source replay.
