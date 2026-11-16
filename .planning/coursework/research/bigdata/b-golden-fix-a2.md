# Project naming and v3 redo

Local research (2026-11-17): `checkpoint/redo.py` selects PROJECT_ACRONYM
before PROJECT_TITLE, so CEF action codes survived a1. `golden_model.js`
matches exact displayed names; shortened titles need a capture-bound alias.
`eval.import_truth` rejects newer existing truths but not newer issued drafts.
The a1 operator issuance contains twelve v2 cases and remains immutable.

Plan: keep the original and a1 bundles; add a projects-only redo accepting
the prior issuance. Verify names against all rows of the SHA-verified capture,
document aliases, select six v3 projects plus six untouched v2 attacks and seven
v1 items. Add SQL supersession checks at intake, preserving issuance history.
Test rejection before import and atomic mixed returns, then browser-label all
19 on a template copy and compare the 25 retained truth rows as bytes.
Run EH, LA, labelling and contract scopes; capture six questions at both widths.
No file moves, hosted calls, GitHub operations or writes to the retained review DB.

MCP: Ref available but returned “Not enough credits”; fallback official docs:
https://www.postgresql.org/docs/current/sql-createdatabase.html — TEMPLATE
copies an existing DB; source sessions must be closed and CREATE DATABASE must
run outside a transaction. Do not terminate source sessions or alter the source.

Attempt evidence: `<home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/b-golden-fix/a2/`.
Generated artifacts: `<data-root>/b-golden-fix/a2/`.
Mounted T9 verified; pre-existing Mac disk use is 58%, so bulk stays on T9.

Executed results: six names each resolve to one of 8,082 capture rows, with
no code in the question. Disposable-copy browser proof imported 19 truths
(7 v1, 6 attack v2, 6 project v3), replay inserted zero, all 25 prior truth
rows were byte-identical. A stale v2 project return and a mixed batch both
rejected with no persistence. Original and a1 issuance hashes stayed intact.
Twelve desktop/phone screenshots were inspected; all questions and source
records wrap within the page. No HTTP requests or browser errors occurred.

Checks: EH 199 passed, 2 explicit opt-in skips; LA 50 passed; labelling 80
passed; contracts 62 passed after adding migration ownership and regenerating
contract digests. RED regression evidence precedes implementation.

Historical DB caveat: its 42-step ledger places unchanged 0025a at position 41;
the modern manifest places it at 42. Full migration correctly refused the copy.
The tested narrow installer verifies that baseline checksum and installs only
the supersession guard, preserving history. See a2/operator-commands.md.
The explicitly requested a1 template-copy method temporarily used the existing
Docker volume (161 MB, below 1 GB); every disposable copy was dropped. All
exported pages, source data and screenshots stayed on T9. The retained review
database was read-only throughout this lane; the demo stack was not touched.
