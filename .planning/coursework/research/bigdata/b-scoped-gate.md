# Scoped statistics sealed-group gate — 2026-11-17

Lane: `b-scoped-gate`; original base: `32b2fb5` (`engine/integration`).
Integrated base after refresh merged: `31b6337`; final verification base:
`875b7d4` (statistics-profile integration).
Evidence directory: `<home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/b-scoped-gate/a1/`.

## Local research

- `contracts/ownership.json` assigns both `0040c_scoped_statistics.sql` and
  `0040b_scoped_manifest.sql` to SS. The new migration must therefore be SS-owned.
- BG's `0043b_stats_group_visibility.sql` gates each occurrence on the matched
  `acq.stats_input_group`: seal time, data fetch identity, and input manifest.
  Its newer-reading check is limited to the matching group manifest. Ungrouped
  occurrences retain the `g.id IS NULL` branch.
- `0040c`'s `serve._statistics_memberships` lacks all these conditions and
  chooses the newest reading across an edition before matching occurrences.
- `0040b` duplicates that ungated logic in `serve._manifest_captures`, called
  by `_manifest_capture` and `_manifest_selected_candidates` during registration.
  Both selection functions need the same correction; the remaining helpers
  consume these selections or handle non-statistics publication identities.
- Existing BG chain fixtures exercise real acquisition jobs and PostgreSQL,
  replaying only HTTP. They own the grouped-window boundary and will host the
  parity regression. SS's existing tests guard scoped preparation and bounds.
- No external API or dependency change is needed; the reference behavior is
  the repository's locked BG SQL, so local research is sufficient.

## Implementation and verification plan

1. Reproduce BG failures before changing SQL and add failing parity tests for
   scoped preparation and registration across grouped and legacy occurrences.
2. Append `0046a_scoped_group_gate.sql`, replacing the two ungated functions
   while retaining series/grain filters and non-statistics behavior. Append
   SS ownership, migration manifest and checksum; regenerate contracts.
3. Fix BG's stale tail assertion by finding `0043a` by index; recheck the
   integration ref before committing in case the refresh fix has landed.
4. Run BG, SS, LU, RR, RL, DV, P and check-contracts against disposable
   databases at localhost:55430 using the provided shared venv. Record exact
   results, update both progress logs, write the report/PR body and commit.

## Executed red/green evidence

- Baseline on `32b2fb5`: BG **82 passed, 3 failed** (102.21 s).
  The failures were the reported stale migration tail assertion,
  `test_system_driver_contract`, and
  `test_u21_u23_return_to_a_waits_and_task_stays_frozen`. Both runtime failures
  raised `uncommitted or duplicate manifest identity` in registration.
  Command: `./scripts/check BG -q` with the three reported node IDs also passed
  as arguments (the wrapper selects the whole BG suite; pytest deduplicated).
  Full output: `baseline-bg.log` in the evidence directory.
- New BG/SS parity regression before SQL changes: **4 failed, 85 deselected**
  (9.10 s), using `./scripts/check BG -q -k scoped_candidates`.
  Preparation and registration both failed at a pending return-A capture;
  both also failed when a historical source cutoff selected metadata-A after
  metadata-B had published a newer recipe for the same edition.
  Full output: `red-scoped-parity.log`.
- The same regression after the migration: **4 passed, 85 deselected**
  (10.71 s). Checks include sealed A, repeated A, revised B, pending return-A,
  completed return-A, historical source/system cutoffs and a legacy ungrouped
  capture that correctly selects the latest edition recipe.
  Full output: `green-scoped-parity.log`.
- Integration advanced to `31b6337` during an initial broad check. That run
  was interrupted and its partial log retained as `pre-refresh-incomplete-BG.log`.
  The branch was fast-forwarded, refresh's existing migration-index test fix
  retained, and unpublished `0046a` appended after `0041a_refresh_schedule.sql`.
  The upstream applied prefix and checksums are unchanged. Contracts were
  regenerated after resolving the append conflict.
- Full merged-tree BG on `31b6337`: **89 passed** (112.48 s),
  `pre-profile-check-BG.log`.
- All required checks passed on `31b6337`: BG 89, SS 64, LU 138, RR 61,
  RL 69, DV 54, P 140, contracts 64. Before committing, the integration ref
  advanced to `875b7d4`, bringing parser changes and
  `0046a_statistics_profile_dispatch.sql`. Fast-forwarded again and appended
  this lane's unpublished migration after that unchanged upstream prefix.
  The previous complete logs are preserved as `pre-profile-check-*.log` and
  `pre-profile-check-results.json`; final checks rerun on `875b7d4`.
- An auxiliary performance script initially assumed TE's small fixture had
  over 8,000 observations. Snapshot creation completed, but that incorrect
  fixture-size assertion failed (`pre-profile-performance.log`). The scoped
  EXPLAIN probe now only measures its actual one-series fixture; full-volume
  verification uses the existing TF retained replay with exactly 8,490 rows.

The new SS migration replaces both selection functions. Preparation still
restricts editions and both membership arms by the requested series; admission
still selects only submitted grains/lineages. Admission separates statistics
from non-statistics eligibility within the selected datasets so the BG gate
does not change non-statistics lineages. No global collector was introduced.

## Final verification on `875b7d4`

Environment: provided shared venv on PATH;
`RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres`;
`RAIL_TEST_LANE=b-scoped-gate`. Each scope used `./scripts/check <SCOPE> -q`;
contracts used `./scripts/check-contracts -q`.

| Check | Passed |
|---|---:|
| BG | 89 |
| SS | 64 |
| LU | 138 |
| RR | 61 |
| RL | 69 |
| DV | 54 |
| P | 140 |
| check-contracts | 64 |

All eight commands exited zero: **679 passed**, no skips or failures.
Logs: `check-<scope>.log`; exact commands/exits: `check-results.json`;
tested file hashes: `verification.json` in the evidence directory.

Additional performance evidence:

- `python -m pytest -q -s 'db/tests/TF/test_full_statistics.py::test_full_retained_statistics_fit_original_metadata_and_statement_limits[fixture]'`:
  **1 passed**. Exactly **8,490 observations** and full capture/catalogue parity;
  registration **0.584 s**, total freeze **2.569 s**, every statement under the
  unchanged **3 s** limit. Metadata **3,871,750 bytes**, below **8 MiB**.
  Output: `check-TF-full.log`.
- One-series EXPLAIN/legacy parity probe: **22 rows**, identical to the old
  scoped function; old execution **0.132 ms**, new **0.191 ms** in this single
  local run. These are smoke timings, not a general benchmark. Output:
  `performance-result.json`, `performance-plans.json`, `check-performance.log`.
- Removed 29 inactive, unleased test databases carrying this lane's explicit
  ownership marker, using the repository's non-forcing reaper. See `cleanup.json`.
  No containers were started or stopped.

The integration ref was checked again before committing and remained `875b7d4`.
No locked migration changed; no hosted model calls, GitHub actions, live data
collection or demo changes were made. Report and PR body are in the evidence
directory. Status: done locally; orchestrator owns publication.
