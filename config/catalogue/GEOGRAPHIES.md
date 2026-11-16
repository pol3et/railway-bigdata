The offline `geographies.json` list covers the union of geo codes in the retained
annual and quarterly Eurostat captures (40 codes). Names are extracted from
Unicode CLDR 48.0.0 `cldr-localenames-full/main/<locale>/territories.json`, using
English, German, Hungarian and the official/de facto official languages from
CLDR `territoryInfo.json`. Source URLs and SHA-256 hashes are recorded in the list.
CLDR data is used under the Unicode License v3: https://www.unicode.org/license.txt.

Reviewed Eurostat deviations from ISO territory codes are EL → GR and UK → GB;
XK uses CLDR's Kosovo entry. EU27_2007, EU27_2020 and EU28 are distinct published
aggregates, with composition-specific English labels; existing default EU aliases
continue to mean EU27_2020. No membership or observation is inferred from a name.
See https://ec.europa.eu/eurostat/statistics-explained/index.php?title=Glossary:Country_codes.

Run `python scripts/catalogue-geographies.py` to add missing proposed reference
terms and create their append-only migration. Running again is a no-op. Runtime
never downloads names or constructs country-specific answers. Normal reference
acceptance still checks published native binding metadata and records approval.
The retained CSVs independently establish coverage, including missing values.
