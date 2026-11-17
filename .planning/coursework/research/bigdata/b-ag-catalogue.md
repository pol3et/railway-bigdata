# A1 catalogue lookup research (2026-11-17)

Local evidence: `catalogue/service.py` owns accepted native binding selection,
coverage and period validation; `tools/evidence/snapshot.py` packs the frozen
catalogue; `contracts/tools/profiles.json` is the tool registry. The existing
40-code geography table pins CLDR 48.0.0 and maps EL/UK to GR/GB. Aggregates
have `iso: null`. Existing catalogue search remains unchanged for wave 1.

Plan: add a pure lookup module and schema-validated offline data, freeze that
data with each catalogue snapshot, expose batch search and per-country coverage
through TE and the catalogue CLI. Add red tests first, regenerate contracts,
then check K, TE, RL and contracts. No imports are moved or files relocated.
Country sets expand inside one accepted binding; fixed EU compositions are data.

External research: Ref returned “Not enough credits”; DuckDuckGo found the
primary CLDR documentation: https://cldr.unicode.org/translation/displaynames/countryregion-territory-names.
Pinned source files are read from
https://raw.githubusercontent.com/unicode-org/cldr-json/48.0.0/cldr-json/ .
The generator records content hashes and never downloads at runtime.

Reports and executed logs go to
`<home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/b-ag-catalogue/a1/`.

Executed outcome: K 74, TE 18, RL 157, contracts 68 passed. All 14 lookup
probes ranked the target first; inflected recall 4/4 at rank 1. Generator
`--check` reproduced the checked-in bytes. CLI coverage returned 32 observed
countries from 35 series in the synthetic fixture. No live-model recall or
demo-database claim is made. The shared venv resolves subprocess imports to
eng-int unless PYTHONPATH explicitly points to this lane's src; final checks
used that prefix. A partial-binding regression failed first and was corrected.
