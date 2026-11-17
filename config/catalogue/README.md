# Agentic lookup data (A1)

`territories.json` contains all 249 ISO 3166 territories and the already held
CLDR Kosovo extension (`is_iso_3166: false`). `scripts/catalogue-territories.py`
reproduces it from **Unicode CLDR 48.0.0**, the release pinned by
`geographies.json`. Run with `--check` to compare bytes without writing.
Each downloaded source URL and SHA-256 is recorded; subsequent runs verify
those hashes, including the existing geography pins. Runtime is offline.

The source root is
https://raw.githubusercontent.com/unicode-org/cldr-json/48.0.0/cldr-json/ .
Inputs are `cldr-core/supplemental/{territoryInfo,codeMappings}.json` and
`cldr-localenames-full/main/{en,de,hu,ru}/territories.json`. Current territory
records with standard numeric codes below 900 identify the ISO set; held CLDR
extensions are added from the reviewed geography table. Primary names are
CLDR names, and aliases are **only** CLDR `-alt-` entries. `held` and
`catalogue_code` come from non-null ISO mappings in `geographies.json`, including
EL → GR and UK → GB. This flag means present in the reviewed geography catalogue,
not that any particular measure/period has a published value.

CLDR guidance: https://cldr.unicode.org/translation/displaynames/countryregion-territory-names.
Data license: Unicode License v3, https://www.unicode.org/license.txt.

`geo-sets.json` is reviewed data validated by
`contracts/schema/catalogue-geo-sets.schema.json`. The definitions are:

- `all_reporting`: in one accepted native binding, countries with at least one
  value in the requested periods. Membership is computed from the frozen
  catalogue observations for the requested metric and frequency.
- `eu_members`: explicitly references the fixed `eu27_2020` composition.
- `eu27_2020`, `eu28`, `eu27_2007`: fixed composition lists, never inferred from
  the year. The older lists include UK; EU27_2007 excludes HR. CY and MT remain
  expected EU members even without held railway series.

Sources: https://ec.europa.eu/eurostat/statistics-explained/index.php?title=Glossary:EU_enlargements
and https://ec.europa.eu/eurostat/statistics-explained/index.php?title=Glossary:Country_codes.
Codes with `iso: null` are aggregates and cannot be members. A set is never a
computed total. Search terms for sets are reviewed multilingual data.

# Lookup interface

`CatalogueLookup(snapshot).catalogue_search(text, kind)` returns at most eight
candidates for `metric`, `geo`, `geo_set`, or `publisher`. Model calls batch
1–8 lookups in `{"lookups":[{"text":"australia","kind":"geo"}]}`.
It combines accepted catalogue terms, labels and codes with territory names
and set names. Exact NFKC/case-folded code, name, and alias matches rank first,
then Sørensen–Dice character-trigram similarity (two leading spaces, one
trailing space; unique trigram sets). Ties use normalized term, language,
source, original term and candidate ID. Evidence records the original term,
language, source, match type and similarity (null for exact matches).
There are no score cutoffs, language rules, inferred aliases or selected IDs.

**Two-letter codes are case-sensitive after NFKC.** `AT` can be `exact_code`;
`at` cannot. It may still return AT as a similar candidate; retrieval never
decides what a word means. Longer identifiers and all names are case-folded.
ISO GR/GB lookups return the held catalogue IDs EL/UK with the matched ISO code
in their evidence; exact uppercase code matching applies to both spellings.

`catalogue_coverage(metric, geos, geo_set, period_from, period_to, frequency)`
requires exactly one of `geos` and `geo_set` (the other is null). It returns one
accepted binding, its version and publisher, expected countries with explicit
period cells (`has_value`, `missing_reason`), and `members`. For reporting sets,
`members` contains countries with values; `countries` also shows countries with
native series but no value in the window. For fixed/explicit sets, members
remain expected even if missing. It uses accepted native policies, comparable
class, requested coverage, history, existing cross-country preference and
policy order. Ties refuse; bindings never splice. No numbers are returned.

Both tools are in the evidence registry. Snapshot persistence pins the lookup
data together with catalogue rows; new tool calls reject older unpinned
snapshots. The config files also participate in the contract digest. Existing
grammar, skill selection and legacy `catalog_search` are unchanged in wave 1.

CLI inspection uses an explicit JSON catalogue snapshot (the object with
`metrics`, `bindings`, `terms`, `series`, `observations`, etc.). A snapshot without
`lookup_data` uses the checkout's reviewed config for offline inspection:

```sh
PYTHONPATH=src .venv/bin/python -m railway_engine catalogue lookup \
  --snapshot output/catalogue-snapshot.json --tool catalogue_search \
  --arguments '{"lookups":[{"text":"australia","kind":"geo"}]}'
PYTHONPATH=src .venv/bin/python -m railway_engine catalogue lookup \
  --snapshot output/catalogue-snapshot.json --tool catalogue_coverage \
  --arguments '{"metric":"rail.passenger_km","geos":null,"geo_set":"all_reporting","period_from":"2025","period_to":"2025","frequency":"A"}'
```

The 32-country proof is a deliberately synthetic test fixture: 35 country
series, BE/ME/UK missing in 2025, three separately excluded aggregates. It is
not a new measurement of the demo database. Retrieval recall is measured in
`tests/engine/K/test_lookup.py`; no live model is involved.
