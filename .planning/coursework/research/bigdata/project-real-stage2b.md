# T72 stage 2b: structural publication and existing reviewer

2026-11-17. Base `fbdcc0b9f18b795884df665c626f0958a2e3eb36`; clean branch already
matches `refs/remotes/origin/engine/integration` (fast-forward command executed).

Local research: `documents/load/service.py` constructs `DocumentParser` without
`artifacts_path` and hardcodes `max_rung=R1`. `documents/parse/structure.py`
explicitly uses line items for R1, even with a reader. Reader availability alone
therefore cannot activate structural extraction. The user authorizes the local
model path; the shared parser and selection rules must remain unchanged.

Plan: add an optional absolute `docling_artifacts_path` to the retained loader;
select R2 when explicitly configured, record it in the recipe/idempotency key,
and pass it to the existing parser. Cover configuration validation and an
R1-to-R2 publication/retry with synthetic structural-reader output before the
real run. Use the available built document image and T9 models read-only. Restore
the existing reviewer identities into only the lane database. If registered
selection still refuses with Docling loaded, stop and record page state/items.
Only after selection succeeds, activate identity/claims/packet with the existing
profile and cumulative USD0.50 gate, then stop before the person's return.

External research: Ref MCP returned “Not enough credits”; Context7 succeeded.
[Docling advanced options](https://github.com/docling-project/docling/blob/main/docs/usage/advanced_options.md)
documents `PdfPipelineOptions(artifacts_path=...)` and `DOCLING_ARTIFACTS_PATH`
for prefetched models. The local wrapper additionally requires an explicit path;
it does not read that environment variable. No models are downloaded or copied.

Evidence and progress ledger:
`<home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/b-project-real/a4-stage2b/`.
Bulk evidence/database data:
`<data-root>/b-project-real/`.
No new lane, worktree, network acquisition or reviewer identity is needed.

Executed outcome: the explicit path/R2 wiring passed 17 DL tests, including an
R1-to-R2 generation change and stable retry. Local Docling 2.150.1 returns the
whole 277-code-point paragraph. The unchanged parser still marks it
`text_layer_unchecked`; PDF pages 42–43 remain `needs_review` with
`quote_not_unique_or_mismatched`. Registered selection refuses with “Selected
paragraph is unqualified”. The parser's exact substring check sees 0 matches in
the newline-bearing text layer; a diagnostic whitespace comparison sees 1.
No normalization was applied to publication or selection.

The full-audit attempt was stopped once the two-page diagnostic established the
required stop condition. Its transaction rolled back. For registered proof, an
unchanged source copy of the handoff used its existing `pages=[42,43]` field;
all other capture fields and source bytes were unchanged. The shared loader
published 30 blocks, 124 page records and both rasters; 122 unrequested pages
remain explicitly unqualified. This is bounded target proof, not a completed
124-page structural pass. `before-after.json` preserves both registered and
doc-model evidence, including the old artifact's actual 113 needs_review /
11 failed count (both target pages were needs_review).

Restored Andrey's reviewer, issuer and workspace IDs from the original read-only
backup into only the lane database. No hosted calls, claims, project identity,
review bundle or simulated return. Ledger: USD0.00 of USD0.50.

Checks: PR40, DV54, DL17, contracts64 and EP25 pass. The additional E suite has
40 passes and one failure in unchanged `test_actual_docling_rotated_cropbox_adapter`:
x=169.87399291992188 versus 169.923±0.01 in the built Linux document image.
Its isolated repeat reproduces the mismatch. No shared-parser repair is within
this continuation's stop condition. Source/config/tests are self-reviewed
(work-alone brief); no delegated review.
