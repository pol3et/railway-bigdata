# Parser handoff Task 1 — 16 November 2026

User authorised implementation under `docs/handoff/parsers.md`. Research was
local-first: acquisition handlers/handoff, E configured service/manifest, N reader
and publisher, J publication/complete, T writer, C schemas and E/N/F/R fixtures.
The historical research-orchestrator skill is unavailable in this environment.
The reviewed base is integration archive `34b4387`; this is a source copy, not a
Git checkout. No upstream ancestry or PR is claimed.

Decision: dispatch the existing batch/on-request jobs by WARC media type. Capture
already wraps HTML as WARC. The existing news publisher accepts the two reading
contexts, but its former result was too small for Jobs.complete. Persist a closed
result during initial publication and reuse a prepared parse outside J's fence.
Do not weaken the image contract, invent pages or alter applied migrations or
installed processor manifests. PDF service otherwise remains unchanged.

The two press source seeds used kind=document, causing full display while N
requires excerpt display. Added explicit source_kind=news configuration and
generic seed handling. Existing metadata/capture rights are not rewritten;
older deployments require a reviewed new source identity and recapture (raw.source
is append-only; no in-place metadata update).

Tests first: three failing news regressions saved in red.txt; source-kind failure
in red-source-kind.txt; launcher failures in red-launcher.txt, all under
output/evidence/parser-handoff/task1/. Successful deterministic subset: 72 tests.
Contract scope: 62 tests, including generated outputs and TypeScript compilation.
Python 3.12.15 and frozen document/dev dependencies installed in the isolated
engine environment; local TypeScript 5.9.3 matches the web lock, Node is 24.19.0.
The prepared Linux image uses the repository's pinned Node 24.22.0/Python images.

Full E/N/F Windows attempt records passing cases and setup errors for POSIX
fcntl and absent pinned offline embedding assets; it is not scope acceptance.
User started/unpaused Docker, but both Docker named pipes remain permission
denied to the agent. No image build/database/Linux test execution succeeded.
Original Windows PowerShell invocation rejected scripts under its policy; this
was reproduced. The tested .cmd launcher calls installed Python directly,
retains errors and keeps the interactive window open. No policy changes.

Prepared real integration regressions cover capture -> queued job -> canonical
news/passages, exact locator replay, duplicates, on-request routing and rollback.
They require successful Linux/PostgreSQL execution before Task 1 can close.
The isolated harness never touches shared/production services; its raw store is
explicitly synthetic, its network internal and model cache optional/read-only.
Missing model assets fail F checks; they are not replaced or silently skipped.

Status: in progress. Full detail/next steps: docs/PARSER_HANDOFF_STATUS.md.
No paid calls, live collection, contracts/migration edits, Git commits, push, PR
or merge. Native formats, legacy conversion and gated dataset profiles pending.

## 17 November — verified acceptance

The user's desktop session completed the isolated Linux checks. E 49, N 55, F 34, R 71 and contracts 62 pass (271 total). N was rerun after two existing cached-response regressions were exposed by the now-integrated model ledger: ClaimExtractor must explicitly pass reuse=True to G's current API. A failing unit regression and both real database failures were saved before this fix. All 92 source/test hashes in the final N receipt match current code. Combined log digests/counts: output/evidence/parser-handoff/task1/verification.json.

Other executed fixes: closed ParseResult telemetry must use T's JSON publication API (same as E) rather than the exact-decimal DTO encoder; N's old owner-filtered fixture missed BR reconciliation prerequisites, so it now uses the complete manifest like G; raw.source fixture records must be created correctly rather than updated; unembedded Helvetica glyph bounds differ ~0.05 pt across platforms, so that synthetic PDF anchor test uses 0.1 pt tolerance while preserving exact dimensions/text/normalized checks. No production PDF code/fixture, generated/shared contracts, installed manifests, applied migrations or frozen dependencies changed.

The exact public BGE-M3 revision was downloaded anonymously into a test-only workspace cache, verified against sizes/LFS SHA-256 and inventoried with actual hashes. All three local embedding tests pass; Linux F passed all 34 with the cache mounted read-only. Tests use internal-network PostgreSQL and a labelled synthetic store; this does not establish production/T9 readiness or human/live accuracy. No paid calls or source collection. Task 1 is verified locally; a genuine Git integration checkout/PR remains pending because agent credential access is denied. Native/legacy work and gated Task 3 remain outstanding. Status: docs/PARSER_HANDOFF_STATUS.md.
