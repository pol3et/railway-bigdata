Latest Linux acceptance: 135 A checks passed, including real PostgreSQL import, rollback/retry, units, imputation and authorized source viewing. 1,206 file hashes matched when sealed; 355.79 MiB parser-container peak; isolated DB stopped. Receipt: work/engine/output/evidence/electrification-profile-2026-11-17/linux/verification.json. Catalogue remains proposed. Earlier pending-DB statements below are historical.

# Eurostat electrification configuration — 17 November 2026

User confirmed rail_if_line_tr first. Generic decoder landed in 63d382d and supports
CSV/SDMX-CSV, not every advertised future statistics format. Local-first code/schema
study precedes bounded official captures. Research-orchestrator is unavailable.

Retained originals, exact API queries, capture clocks, media and hashes are in
outputs/reference/eurostat-electrification-2026-11-17/ at the workspace root. The
CSV is 16,744 bytes / 210 rows; DSD 62.0 and referenced codelists are 84,789 bytes.
Six annual series cover HU/AT, 1990–2024, tracks TOTAL, KM, infrastructure
TOTAL/RL_ELC/RL_NELC. The publisher update text stays raw; it is not observation
time or our capture clock. Annual stocks must not be added over years. Exact
reference-day methodology is still under review, not assumed from another source.

Twenty-one AT values (2003–2009 across three categories) carry `i`. The retained
current codebook says receiving-agency imputation. Frozen publisher-flags/1 did
not support it: added an explicit generic publisher-flags/2 profile protocol,
with hash-bound whole-code status/missing/flag effects and labels. Unknown codes
refuse, no concatenated-code guessing, and frozen v1 policies/oracles remain intact.
Numbers stay printed KM; series multiplier and proposed semantics use 1000 to m.

Config: work/engine/config/statistics/rail_if_line_tr/. Proposed catalogue JSON
is held outside accepted reference rows; dataset identity is resolved by exact
source/code/release, not a fabricated UUID. Translations and reference-day scope
need lead review. The independent 210-cell oracle uses stdlib CSV/Decimal/date;
production decoder was not used to author it. It is not human golden labelling.

Executed: all 99 A unit tests pass; 17 new flag/profile tests and nine launcher
tests also have focused reports. Staged DB import/rollback/retry/unit/imputation/
authorized source-window test has not run; Windows collection fails on POSIX fcntl.
scripts/check-stats.cmd runs A only under existing 2 GiB/512 MiB container caps,
without embedding weights and stops its database. Agent Docker access is denied;
user was asked to launch it. No import/catalogue acceptance is inferred.

Precise official references are linked in the profile README. Direct frozen
capture provenance and independent oracle remain in tests/fixtures/A/rail_if_line_tr/.
No schedule, global dataset default, broad collection, model call or PR was made.
