# Native document formats — implementation research, 17 November 2026

Authority: user authorised all parser handoff tasks and now requests one final PR
after every task, overriding the handoff's separate-PR wording. Keep technical
isolation, independent evidence, tests-first, immutable originals and numeric
authority intact. Work in this engine copy; preserve original archive/demo and
Task 1 receipts. research-orchestrator is unavailable; inspect local code first.

Post-test WSL CPU: user confirms it stopped after the shutdown investigation.
Docker/WSL stay stopped during small native fixtures/unit checks; no large local
embedding rerun is needed for reader admission. Do not infer all-system CPU/peak
memory measurements or claim the agent performed a global shutdown.

Reviewed: existing PDF reader/structure/publication, N HTML/source locators, C's
closed doc-model and locator schemas, Q normalization's one-page assumption,
gateway media routing and the detailed parser plan. Installed locked Docling
2.150.1 explicitly has DOCX/XLSX/PPTX/ODT/ODS/ODP/HTML/MD/CSV/EPUB InputFormat
values and SimplePipeline format options/backends. Native backends must be chosen
explicitly and must not initialise PDF layout weights or fallback conversion.

First implementation slice: retained minimal synthetic fixtures for every native
format plus a generic MIME/signature/package-admission registry. Add tests before
code for declared-format mismatch, malformed/unsafe/ambiguous packages, encrypted
archives, expansion bounds, XML entities and missing package markers. No format
will be advertised or routed into canonical publication until its full
read->publish->replay->repeat path passes. Registry is per format, never per source.

Then source-bound fragments/locators (Unicode code-point spans, exact context,
package member and element identity) and explicit model-free Docling backends;
source-map/projection metadata lives outside closed doc-model blocks. Build a
generic native processor pair, publication and search integration using existing
ports and atomic writer/lease semantics. PDF/WARC paths and generated/shared
contracts remain unchanged unless an actual required owner-reviewed interface
change is established. Q native grounding/numeric eligibility remains a required
integration item, not permission to mark raw text as authoritative numbers.

Fixtures/oracles are independently authored synthetic conformance expectations,
not parser-derived expected outputs or a human golden set. Keep original bytes
immutable after creation; record hashes. Use existing frozen dependencies only.
Legacy Office conversion follows native readers under an isolated no-network,
no-macro process/container with time/memory/output limits and both hashes. Task 3
waits for the actual generic decoder and priorities. One final combined PR only.
