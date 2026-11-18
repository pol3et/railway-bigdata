# Linux parser acceptance — 17 November 2026

Status: in progress for the whole handoff. User ran the prepared desktop checks.
Statistics A: **135 passed**, including the 210-row Eurostat HU/AT import, rollback,
idempotent repeat, KM/base scale, 21 imputed flags and authorized source viewing.
All 1,206 built-image file hashes matched when sealed. Parser container peak was
355.79 MiB (not Docker/WSL or database total). The isolated database stopped.

Native rerun: **E 203 / R 75 passed**, including all eleven actual Linux readers,
PostgreSQL publication/source replay/retry/rollback and captured DOCX -> J -> parse.
All 1,208 recorded hashes matched when sealed; container lifetime peak 1,264.07 MiB.
The test database stopped. Initial E 11 / R 1 failures exposed the PDF-only page-
image publication port. Added a separate closed native-publication contract and a
publisher validation hook; existing PDF port, doc-model and applied SQL are
unchanged. Bindings were regenerated via contracts/generate.py. Local C + native
publication regressions: 92 passed (64 C plus 28 publication checks).

Evidence: work/engine/output/evidence/electrification-profile-2026-11-17/linux/ and
work/engine/output/evidence/native-formats-2026-11-17/linux-first|linux-second/.
Receipts remain immutable. Profile README is updated after these receipts;
statistics runtime/profile/oracle hashes stay unchanged. Catalogue remains
proposed, native gate default remains off and no production import is asserted.

Remaining: current-base N/F and further touched-scope acceptance, native numeric
serving/viewer qualification, and legacy conversion/publication. A separate
operator-side OCI prototype is now in work/legacy-converter-staging/ with 14
simulated boundary/profile/timeout/cleanup/hash tests passing. It has not been
built or exercised with LibreOffice; it is not installed in the engine. The
prepared check-legacy.cmd builds pinned no-GUI LibreOffice images and checks three
owned synthetic legacy roundtrips. Runtime conversions are network-none, read-only,
non-root and capped at 512 MiB/one CPU. Builds/host Python are outside that cap.
Real hostile inputs/resource limits/lineage still need qualification.

No remote model calls, embedding weights, production services, push, PR or merge.
Agent Docker access still denies both credential config and engine pipe; user
desktop execution is needed for Linux checks. One combined PR follows all tasks.

Research-orchestrator is unavailable; local-first source and receipts were used.
