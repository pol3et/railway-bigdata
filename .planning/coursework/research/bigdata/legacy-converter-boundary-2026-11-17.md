# Legacy converter boundary — implementation preparation

User authorised all parser handoff work, with one final PR. Existing native
acceptance runs on the user's desktop; keep its engine source stable while it
runs. Develop the conversion boundary in work/legacy-converter-staging/ first.
Research-orchestrator remains unavailable; existing handoff, PRD, source and
legacy-conversion research were read locally.

The conversion process must not receive the job/database/model credentials or a
Docker socket. A trusted operator-side runner can launch one digest-pinned,
preprovisioned OCI image per input, with network none, read-only original input
and root, fresh bounded tmpfs profile/output, no capabilities, no-new-privileges,
memory/CPU/PID/file/time limits and a unique cleanup target. It never installs or
pulls an image during a parse. The normal parse worker must never invoke Docker.

Boundary implementation will validate type/signature, exact request/response
hashes, native target MIME and a closed conversion receipt. Macro execution must
be disabled globally in a fresh LibreOffice profile, not merely set to high
security. Native conversion first; PDF fallback is explicit with its native
failure reason. Do not copy command stderr/source text into logs.

First add executable conformance tests for the command boundary, macro config,
cleanup/timeout, and receipt tampering. Fake boundary tests do not qualify actual
LibreOffice isolation or extraction. Real DOC/XLS/PPT fixtures, a provisioned
version-pinned image, malicious macro/network fixtures, resource tests and the
publication adapter remain required before engine integration.

Converted paragraph/cell locators bind the retained converted artifact, while
original capture URL/date and both input hashes stay in lineage. They cannot be
labelled verified original text without independent original replay. Legacy
numeric values remain unqualified, especially because conversion can recalculate
formulas. Never fabricate a second publisher fetch for a derived document.

Prototype checkpoint: 14 simulated boundary/profile tests pass; native-first/fallback, hash binding, macro settings, no-credentials flags and cleanup refusal are covered. Staged Dockerfile uses pinned Python base plus Debian LibreOffice 4:7.4.7-1+deb12u14 no-GUI packages. Separate test-image authoring exports owned controls via the official legacy filters. check-legacy.cmd is prepared but has not run; build/roundtrip/malicious-input/publication acceptance remains pending. Native E/R acceptance finished while this prototype stayed outside engine source.

## Executed conversion and staged canonical qualification, 17 November

The real roundtrip receipt is sealed at
output/evidence/legacy-conversion-2026-11-17/first/verification.json. All three
owned synthetic OLE controls pass conversion, actual model-free native reading
and exact converted-member replay. Runtime LibreOffice identifies as 7.4.7.2
40(Build:2); dependency pin is Debian 4:7.4.7-1+deb12u14. This supersedes the old
unbuilt-image note above, without changing its historical report.

Security runs: 20261117T131143Z-797c24ad and 20261117T132120Z-6ec1b391. Network,
root/input writes, file limit, timeout and bounded-output cleanup were observed.
Neither original result is a full pass. The application macro control in run 2
created its scratch marker with execution enabled, and no marker with execution
disabled. The old assertion additionally required document export; this does not
apply to the new global user-profile Basic control. Revised verdict checks require
the exact control scope and application liveness, and reject crashes/wrong scope.
Local reanalysis is passing; a fresh current run remains pending. This does not
establish exhaustive embedded VBA, XLM, link or encryption coverage.

Critical canonical guard: core._evidence in applied 0018a accepts evidence tied
to the original capture (or its same-edition document), not arbitrary converted
bytes. No migration was changed. The private publisher therefore retains original
artifact evidence with weak text_span transcription locators. The versioned
transcription view prefixes hashes of original, converted bytes, converter receipt,
native source map and source context, followed by source block text. The prefix
is metadata, never passage content. It avoids conflating identical words from
different converters/readers/capture contexts. The derived view is reconstructed
and hashed on replay, alongside exact converted package-member quotation replay.
This proves transcription provenance, not original binary rendering fidelity.

Original URL, capture date, rights, document identity and edition remain intact;
there is no fabricated fetch of the converted file. Input manifests pin original
data plus five attachments: converted file, receipt, outer map, native map and
projection. Converted bytes/receipt are unique_derived; deterministic sidecars are
regenerable. All are parented by the original. Sidecars and canonical writes share
the publication connection; retry and rollback must pass actual PostgreSQL.
Numeric cells remain held and passage/evidence strengths text_layer_unchecked.

Local evidence: 34 passed in work/legacy-converter-staging/conformance.txt;
three tests collected in database-collection.txt. The private schema/publisher
are not installed. Sequential check-legacy-acceptance.cmd snapshots staged test
source read-only, builds the existing pinned engine environment, runs corrected
isolation and three DB tests, records hashes, and stops its isolated DB in finally.
The parser cap is 2 GiB/one CPU and DB cap 512 MiB/one CPU. Builds and VM totals
are outside those caps; no model weights are loaded. Linux execution is pending.

Independent native check: eleven original fixture projections through F's chunk,
search-hit and passage-read contracts pass locally. Expanded actual DB keyword
index/retry and safe numeric downgrade assertions are staged in E, not executed.
No native numerical eligibility policy or new visual inspector is claimed.

## 2026-11-17 — Legacy safeguards and prototype DB pass; engine integration staged

Status: in progress. Three actual DOC/XLS/PPT round trips, five corrected isolated
safeguard controls and three prototype PostgreSQL publication/rollback/retry tests
pass. Latest DB parser peak: 225,775,616 bytes; database stop confirmed. Earlier
two DB fixture failures and two security failures are preserved separately.
Sealed receipts: output/evidence/legacy-conversion-2026-11-17/security-third/ and
database-third/. Prototype DB tested 22 staged source hashes; its base differs
from the subsequently installed engine. No installed-path result is inferred.

Installed documents/legacy in work/engine with owned fixtures, a closed legacy
publication port and a separate retained-input job pair. Original capture/rights
stay bound; converted text is a weak transcription and numbers remain held.
Operator convert/inspect packets are immutable and reusable; explicit queue
intake requires an already captured original and shares the J/R transaction.
Workers read pinned conversion/receipt/config identities and never run Docker.
Existing installed acquisition/PDF/news/native processor definitions and applied
SQL are unchanged; bootstrap discovers the new pair. Legacy routing remains off.

148 current local checks pass, including C, native search/read projections,
legacy parser/publication/packet/intake/identity and test-resource controls.
olefile==0.47 was declared directly; all 196 package versions/sources remain the
same. The editable project rebuilt offline. Three new queued-path tests collect,
but installed Linux/DB/job acceptance is pending. User was asked to launch
work/engine/scripts/check-legacy-integrated.cmd for E/N/F/contracts, no embedding
weights, 2 GiB parser / 512 MiB DB, stop in finally. An opt-in launcher pins and
reuses the existing environment, clears only the disposable image's old source
snapshot and runs frozen synchronization offline; it refuses missing cached
requirements instead of starting a large dependency download. This new reuse
build path has not yet executed with Docker.

Remaining: installed queued-path/role/search acceptance, PDF fallback publication
and native-reader-failure fallback, wider legacy input refusal cases, native
numeric/viewer dependencies and final related scope checks. No production import,
paid model calls, push, PR or merge. Docker access still denies the agent, and one
combined PR follows all tasks. Current details: work/engine/docs/LEGACY_PARSER_STATUS.md.


## 2026-11-18 — Installed legacy queue and parser/search regressions verified

Status: in progress for the full handoff. The user ran the installed engine check:
E 286, N 56, light F 31 and contracts 64 passed (437 total; three real embedding
checks explicitly deselected). All 1,383 recorded built-image hashes matched when
sealed. Parser lifetime peak was 1,277.61 MiB; 2,048 MiB cap. This excludes database,
Docker VM and build. The isolated DB stopped. The new reuse build executed frozen
offline synchronization on the pinned local environment instead of downloading
the dependency stack again. No embedding weights or provider calls were loaded.

Actual installed retained-intake -> real native reader -> J/T completion passes
for the batch/on-request legacy processor pair, including interrupted completion
rollback and duplicate submission. Weak transcription/source identity and held
numbers remain correct. Expanded native keyword indexing, no-model failure
reporting, exact read projections and safe numeric downgrade also passed in E.
This qualifies the tested synthetic engine path, not production corpus accuracy.

Immutable receipt: work/engine/output/evidence/legacy-integration-2026-11-18/linux-first/.
After sealing, added conservative BIFF8/PPT input guards. Sixteen pure marker/
bound tests were developed separately; four additional full-OOLE controls first
proved the old admission missed XLS/PPT encryption/macro markers. After wiring,
68 related local checks pass. Original fixtures stay unchanged. Genuine encrypted
corpora, exhaustive XLM/Office safety and the changed-admission DB rerun remain
unqualified. Research cites Microsoft primary format definitions.

Separate PDF-fallback prototype: ten local extraction/replay/refusal controls pass
in work/legacy-fallback-staging/. It produces weak unpaginated transcriptions and
records converted PDF page anchors without inventing original geometry or numeric
qualification. Its direct reader is currently used only on tiny owned controls;
bounded child execution, actual conversion/fallback-intake/publication and native-
reader-failure handling remain required before installation. No fallback rollout
or full task completion is inferred.

Remaining: complete and qualify fallback, final related scopes (J/JS/Q/TF/K as
applicable), explicit native numeric/viewer dependencies, final model check policy
and a genuine Git checkout for one combined PR. No production service/import,
push, PR or merge. Docker still requires the user's desktop session.
