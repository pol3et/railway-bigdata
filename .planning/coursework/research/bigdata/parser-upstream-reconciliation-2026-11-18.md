# Parser reconciliation — 18 November 2026

User authorised parser handoff implementation and requested one combined PR only
after all tasks. The user prepared a genuine current Git checkout. Research-
orchestrator is unavailable; use local source, the existing plan and saved tests.

Starting checkout: clean engine/integration at
defc84e88d005f6dfaa50e0b33a0afd0be2558fb. Working branch:
codex/parser-handoff. Git trust is scoped to this exact user-provided folder per
command; no global trust or credential changes. Original implementation and
immutable snapshots remain untouched.

The archived implementation base is 63d382d. A read-only three-way audit of 187
owned paths found 154 additions, 15 paths unchanged upstream, 11 genuine merges, three
generated files to regenerate and four progress/dashboard paths to update narrowly. Audit: workspace outputs/parser-handoff-review-2026-11-18/
reconciliation-defc84e.json. No applied migration changes are planned.

Implementation sequence:

1. Port owned tests/fixtures first and record failures against current upstream.
2. Copy only absent owned parser modules/configuration/support files. Review and
   merge each shared production path against base/local/upstream, preserving new
   upstream API, lifecycle, policy and metadata behavior. Do not overwrite the
   old full tree or its progress logs.
3. Merge hand-maintained canonical schema examples and ownership additively, then
   regenerate bindings with the current upstream generator. Never copy stale
   generated files over the newer generator's outputs.
4. Add only the required locked document requirements (odfdo and direct olefile),
   retaining new upstream ddgs/primp and every existing package version. Locked
   package differences are two upstream additions and local odfdo. Reuse the
   verified environment/cache; provision only missing locked packages when needed.
5. Run appropriate local deterministic checks, then bounded Linux/DB scopes on
   this checkout. Earlier archived receipts qualify the earlier source only.
   Keep default tests sequential at 2 GiB parser / 512 MiB DB with no model weights;
   arrange current full F once on the final checkout. Stop DBs and converter jobs.
6. Append current evidence to progress, update matching task/dashboard statements,
   then prepare the one PR into engine/integration after all required gates.

Preserve off-by-default native/legacy gates, original-bound exact locators, weak
conversion provenance and held numbers; no fake pages, geometry, capture dates or
publisher fetches. Production catalogue remains proposed. Native numeric/viewer
integration gates are explicit. No provider calls, model downloads, deployment,
unrelated collection, push, PR or merge has occurred at this starting checkpoint.

## 2026-11-18 - Parser handoff reconciled to defc84e

Status: in progress; current Linux/DB/full-embedding acceptance and one PR pending.

Changed:
- Reconciled parser/news/native/legacy/statistics changes onto the genuine
  `defc84e` integration checkout on `codex/parser-handoff`. Shared files were merged,
  canonical contracts regenerated, upstream v2 graph/policy behavior preserved.
- Added generic publisher-flags/2 and the proposed Eurostat electrification
  profile. Native/legacy gates stay off; converted numbers remain held.
- Added deterministic LF checkout policy and exact-byte exclusions for hash-locked
  fixtures/SQL. Applied migration contents were not changed. All 197 upstream
  locked entries retain versions/sources; the sole new entry is odfdo 3.27.3.

Findings and evidence:
- 375 local checks pass; four real Linux-child cases skip on Windows. Separately,
  71 contract/source metadata checks pass, including current generated bindings.
- Tests first: the new v2 graph cases recorded four failures before the fix.
  Actual red/green logs and lock comparison are in
  `output/evidence/reconciliation-2026-11-18/`.
- Retained older Linux/converter receipts are historical, source-bound evidence;
  they are not current-upstream acceptance. Docker named-pipe access remains denied
  to the agent even through cmd. No provider calls/model downloads or deployment.

Next:
- Run `scripts/check-handoff-final.cmd` in the desktop session: affected scopes
  at 2 GiB parser/512 MiB DB, then full F with existing offline weights at 6 GiB.
  Review exact source hashes, resource reports and stopped DB before the single
  PR into engine/integration. Native numeric/viewer and catalogue acceptance remain
  explicit owner gates. No push/PR/merge yet.
