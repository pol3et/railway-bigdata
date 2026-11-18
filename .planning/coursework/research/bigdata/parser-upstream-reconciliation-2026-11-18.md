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


## 2026-11-18 - Preserve original transitive tool-contract bytes

Status: in progress; focused Linux retry and full F pending.

The first reconciled Linux run completed with 1,051 passing checks, four JS setup
errors, three explicitly deselected model checks and one retained-T9-only skip.
Counts: A134/E385/N57/F31/R76/C70/J46/JS51+4errors/Q58/TF65+1skip/K78.
Its 1,799 recorded input hashes were verified (the later red regression and
attribute rule were checked against recorded commit 31a7440), and DB stop confirmed.
The immutable original receipt is under
output/evidence/reconciliation-2026-11-18/linux-first/. It is not an all-green run.

Root cause: the Windows contract generator had written CRLF instead of the repository's LF
in 11 existing contracts whose bytes participate in published skill pins. A temporary-copy
control proved all 12 original skill bundles validate when those bytes are restored.
No published pin was overwritten or version guessed. The existing Git blobs are
correct; this was a working-tree byte-preservation error. Explicit contracts/config
attributes now preserve committed bytes. Current canonical bindings were generated
again through the generator's outputs API with UTF-8/LF output encoding.

Tests first: the new lightweight registry regression failed with the same refusal
pin error. After restoration, 110 local parser-resource, contract and skill-registry
checks pass. The first local follow-up also exposed stale generated output and an
inaccessible default pytest temp directory; its failed log is retained. The successful
run uses UTF-8 and an owned workspace temp directory. No production parser code or
schema semantics changed. Conversion controls remain source-matched.

Next: scripts/check-handoff-retry.cmd runs E/JS/C at 2 GiB parser/512 MiB DB, then
full F with existing offline weights at 6 GiB/512 MiB. Frozen dependency sync stays
offline; no apt refresh, provider call or model download. Preserve successful
unaffected scopes with an explicit byte-delta proof rather than repeating them.
Final acceptance must disclose the two images and original JS errors. No push,
PR, merge, source collection or deployment.


## 2026-11-18 - Fix standard contract generation on Windows

Status: in progress; E/JS/C retry and full F pending.

The byte audit clarified the direction of the earlier diagnosis: original Git
contracts use LF. The generator's default text writer produced Windows CRLF,
not the other way around. The contract generator now explicitly reads UTF-8 and
writes UTF-8/LF. Standard generation preserves published transitive skill pins;
there is no pin replacement or schema-semantic/runtime-parser change.

Tests first: a generated multilingual wire contract failed its byte oracle on
Windows (CR instead of LF). After the writer fix, 110 parser-resource, contract
and registry checks pass. After explicit UTF-8 reads, the standard generator
--check and its new byte test also pass with Python UTF-8 mode disabled, proving
the command no longer depends on that environment setting. Actual outputs:
output/evidence/reconciliation-2026-11-18/generator-byte-{red,fixed}.txt and
generator-default-locale-{check,test}.txt. Earlier failed logs remain intact.

The focused desktop retry is scripts/check-handoff-retry.cmd. It uses frozen
offline dependencies, no apt refresh, no model download and sequential E/JS/C
then full F with the verified local cache. Keep the earlier successful scopes
and original four JS setup errors as a multi-image evidence trail. No PR yet.


## 2026-11-18 - Parser handoff checks verified; combined PR ready

Status: implementation and affected-scope verification done; publication pending.

Final retained scope counts: A134/E386/N57/full-F34/R76/C71/J46/JS55/Q58/TF65/K78,
1,060 passing scope checks across the original run and focused retries. One TF
retained-original-T9-only case skips. This is not one all-green invocation. Original
four JS setup errors are preserved. The standard generator now reads UTF-8 and
writes UTF-8/LF; published skill pins remain intact. 110 related local tests pass;
normal generation check/new byte test also pass with UTF-8 mode disabled.

Sealed evidence: output/evidence/reconciliation-2026-11-18/final-linux/verification.json.
Both current retry phases match all 1,801 recorded input hashes and each other.
Compatibility with unaffected prior scopes is checked explicitly: sixteen EOL-only
differences, checkout policy, encoding-only generator AST change, added regression
guards/launcher. No production parser/runtime change or weakened existing assertion.
All 37 converter-control source inputs still match the earlier real qualification.

Retry parser peak 1,371.14 MiB; full F 2,550.11 MiB, within 2/6 GiB limits. Both
test DB stops confirmed. No model download/provider call/deployment/production
import. Native numeric/viewer/catalogue rollout gates remain with owners.

Next: publish codex/parser-handoff as one PR into engine/integration. GitHub CLI
2.105.0 is now installed only under the outer workspace from the official release
and verified checksums. Agent CLI authentication is unavailable; Git wincredman
also remains inaccessible. Normal desktop publication may still be required.
No push, PR or merge is claimed at this checkpoint.


## 2026-11-18 - Carry tested source bytes into the PR

After successful checks, Git storage was aligned with the exact tested working
bytes. The new global byte-preservation attribute prevents automatic newline
conversion of source/recipe/evidence identities. No executable input changed;
all 1,800 other recorded inputs remain byte-identical to the successful run.
Only .gitattributes changed after testing, as a checkout/storage policy. The
publication proof records its old/new hashes and verifies all tracked working
bytes match staged Git blobs. All 55 stored differences are EOL-only except that
attribute policy. No untouched upstream file was altered and no tests repeated.
Proof: output/evidence/reconciliation-2026-11-18/git-byte-publication.json.
Native/legacy/canonical held-data boundaries remain unchanged. One PR pending.
