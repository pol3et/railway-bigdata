> Historical implementation notes. The reconciled checkout and current acceptance
> state are recorded in [PARSER_HANDOFF_CURRENT_STATUS.md](PARSER_HANDOFF_CURRENT_STATUS.md).

> Current consolidated status: [PARSER_HANDOFF_CURRENT_STATUS.md](PARSER_HANDOFF_CURRENT_STATUS.md). Actual installed PDF replay and all five safeguards pass; upstream checkout/reconciliation and current full-F remain pending. Historical checkpoints below are preserved.

> **Latest 18 November:** the real local OCR retry passes Q41/C64, all
> 398 production sources match the earlier installed run, and the DB stopped.
> Source hashes/peak: 1,430 matched / 944.14 MiB. PDF exports exist, but two replay
> harness failures are retained; per-format content diagnostics/reuse are pending
> desktop execution. Twenty-two local harness/setup checks pass. No full handoff,
> current full-F or PR acceptance. OCR receipt: `output/evidence/legacy-integration-2026-11-18/linux-fallback-ocr/`.

> **18 November installed fallback checkpoint:** E358/N56/light-F31/R75/C64/
> J46/JS25/Q40/TF65/K43 passed; Q has one OCR environment failure, TF one retained-
> data skip, F three model tests deselected. 1,404 hashes matched, DB stopped,
> parser peak 1,283.14 MiB. Actual PDF child/publication/queue cases now pass.
> The explicit local-OCR test setup has 16 local launcher checks; Q/C and the
> unreached converter/security phases are being retried. No full acceptance or PR.
> Receipt: `output/evidence/legacy-integration-2026-11-18/linux-fallback-first/`.

> **18 November latest local state:** retained PDF fallback and v2 native-reader
> failure packets are installed behind the off-by-default gate. 212 local checks
> pass; four Linux-only checks skipped. Current Linux/DB/converter qualification
> is requested, not yet verified. The sealed 437-pass checkpoint below predates
> the binary guards and PDF fallback. Browser access works at fc60e39, but the
> working copy is still the 63d382d archive base; no current checkout or PR.
> See [fallback research](../.planning/coursework/research/bigdata/legacy-pdf-fallback-2026-11-18.md).

> **18 November installed Linux checkpoint:** E 286, N 56, light F 31 and
> contracts 64 pass; three real model checks excluded. 1,383 image hashes match;
> DB stopped, parser peak 1,277.61 MiB. Legacy queued intake/reader/publication,
> rollback/retry and expanded native lexical reads pass. Later BIFF/PPT guards
> have 68 related local checks but await their DB rerun; PDF fallback remains
> separate and unqualified. All tasks precede one PR. Receipt:
> `output/evidence/legacy-integration-2026-11-18/linux-first/verification.json`.

# Legacy Office parsing — 17 November 2026

Status: integrated locally behind `RAIL_LEGACY_FORMATS_ENABLED=1`; deployment is
off by default. The whole handoff and single final PR remain unfinished.

Executed prototype evidence:

- Three real owned DOC/XLS/PPT conversions through pinned LibreOffice 7.4.7.2,
  actual model-free native readers and exact converted-member quotation replay.
- Five current isolation controls pass: blocked network/root/input writes and
  file limit, wall timeout/cleanup, output cap/cleanup, positive application macro
  marker, and absence of that marker under disabled macros. Earlier failed runs
  and corrected test assertions remain preserved; this is not exhaustive VBA/XLM
  or arbitrary-hostile-document qualification.
- Three real PostgreSQL publication tests pass: original edition/capture, weak
  transcription evidence, retained dependencies, rollback and duplicate retry.
  Test database stopped; parser peak was 225,775,616 bytes (about 215.3 MiB),
  excluding the database, VM and build. These ran against the prototype, before
  installation and the new queued-intake adapter.

Earlier 17 November engine checkpoint: **148 local tests passed**, including the closed C contracts,
native read/search projections, legacy parser/publisher, immutable packet checks,
intake/identity guards, bootstrap registration and bounded test-launcher controls.
All 196 locked package versions/sources are unchanged; olefile 0.47 is now a direct
document requirement. The editable project was rebuilt offline. Source fixtures
and tests no longer depend on the separate prototype folder.

That checkpoint prepared the later, now sealed, Linux E/N/F/contracts check. It added
actual retained-intake -> native reader -> J/T completion, rollback and duplicate
submission tests, plus expanded native keyword indexing/read checks. Collection
is not execution; no installed queued-path acceptance is claimed yet. Light F
excludes the separately marked real embedding-model test.

## Operator workflow

1. Provision the LibreOffice image explicitly, never from a normal parse job:

   ```sh
   docker build -f infra/containers/legacy-converter.Dockerfile --target converter -t rail-legacy-converter:local .
   docker image inspect rail-legacy-converter:local --format '{{.Id}}'
   ```

   Use the inspected immutable image ID in the operator command and the approved
   image inventory after qualification. The default Dockerfile target is also the
   converter; permissive macro controls exist only in the qualification target.
   Builds are outside runtime resource caps. Runtime conversion uses no network,
   read-only input/root, a fresh macro-disabled profile, non-root UID, and one CPU /
   512 MiB with wall/PID/file/output bounds. It never mounts credentials or a daemon
   socket. Tests: `scripts/check-legacy-formats.cmd` and
   `scripts/check-legacy-security.cmd`; these new reproduction scripts are staged,
   not yet exercised as installed scripts.

2. Convert retained bytes once into a packet:

   ```sh
   python -m railway_engine documents.legacy convert --input /retained/source.doc --media-type application/msword --image sha256:<approved-image-id> --output output/legacy/example
   python -m railway_engine documents.legacy inspect --packet output/legacy/example
   ```

   Original bytes, converted bytes, canonical receipt and a content-hash manifest
   are retained. Reusing that output checks its content and requested image/source
   identity; it does not launch another converter. Altered files refuse, and
   existing packets are never silently overwritten. No capture, date or source
   authority is invented by conversion.

3. For an original already registered in R with its authoritative capture,
   edition and rights check, configure `RAIL_LEGACY_PARSE_CONFIG` and the default-off
   gate, then explicitly queue the retained packet:

   ```sh
   python -m railway_engine documents.legacy queue --packet output/legacy/example --handoff /retained/handoff.json --raw-root /retained/raw
   ```

   The operator supplies `RAIL_LEGACY_INTAKE_DATABASE_URL` for a preprovisioned
   connection with the existing intake capabilities. No role/grant is added by
   this code. The raw original, capture rights and derived registrations must
   match; retained attachments and J submission share one transaction. The new
   `doc.legacy_parse@1` / `doc.legacy_parse_on_request@1` definitions leave installed
   PDF/news/native and acquisition manifests unchanged. Automatic gateway
   conversion is not enabled.

The public parse config has exactly `policy`, `embedding`, `claims`, `output_dir`
and `approved_images`. Use zero vision budget and qualified pinned image IDs.
Worker configuration uses `RAIL_DATABASE_URL`, `RAIL_ADMIN_RO_DATABASE_URL`,
`RAIL_RAW_ROOT` and the existing drive marker. The envelope pins the configuration
and code identity, original handoff, converted SHA and receipt SHA. Changed inputs
refuse; the worker does not choose a latest conversion or invoke Docker.

## Evidence and remaining work

The original remains the document/edition/data artifact. Converted bytes/receipt
are unique derived artifacts; source maps and the inert projection are explicit
retained dependencies. Weak transcription spans bind the original evidence ID and
carry both byte hashes and exact converted-native anchors. No original page or
geometry is invented; no converted-file publisher fetch is created. Replayed
conversion text establishes transcription provenance, not original binary rendering
fidelity. Converted numeric cells remain held.

Explicit PDF fallback retains a failed native-conversion reason and both hashes,
and fallback publication after native-reader failure is now installed locally;
actual Linux/DB qualification remains pending. Broader encrypted/XLM/link cases, native numerical eligibility, visual
inspection and final touched-scope checks also remain outstanding. They are not
silently treated as completed. Final PR needs a genuine Git checkout and review;
this engine folder remains an archive-derived working copy.

Local evidence: `output/evidence/legacy-integration-2026-11-17/`.
Immutable original prototype receipts are preserved in the workspace-level
`../../output/evidence/legacy-conversion-2026-11-17/`.
