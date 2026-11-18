# Native table grounding — implementation note

Authorization: all parser handoff tasks; one final combined PR. Local source base
63d382d; the current native draft remains unregistered. Research-orchestrator is
not available; local source/contracts were read first.

Findings: Q's normalizer and ED numeric serving require a real PDF page. Native
paragraphs already replay by original member/element and code-point span, while
sheet/CSV grids retain raw cells. DOCX/PPTX/ODF/HTML tables still need explicit
source-cell association. Docling's synthetic sheet page/box is not PDF geometry.

Implementation order: write red structural/replay tests; retain original grid
coordinates and header/span attributes separately from paragraph atoms. A cell
containing several paragraphs gets an explicit, replayable compound source map
with newline join semantics, not a fabricated paragraph selector. Only an exact
single-paragraph cell can reuse its office_paragraph canonical selector. Empty
and compound cells remain raw until a suitable canonical numeric citation exists.
Unsupported complex merging is disclosed/refused, never inferred from matching
text. Native passages continue to use the existing office/sheet selector kinds.
No source bytes, doc-model/1 schema, applied migration or generated binding is
changed. Preserve PDF normalization and mark native numeric acceptance pending
until Q, publication and database eligibility all agree.

Verification: bounded synthetic fixtures and hostile mutations, original quote
replay, grid positions/spans and unchanged PDF tests. Actual Linux/Postgres
acceptance is still required before enabling capture routing. Do not start WSL
or models for unit work.

Integration choice after reading R/J: `acq.fetch@1` permits only the existing
doc.parse and doc.parse_on_request continuations. A separate native pair would
require replacing that immutable acquisition definition or coordinating a new
acquisition processor. Use the existing parse dispatch, as Task 1 does, with a
trusted, default-off native gate. Remove the locally drafted, never-registered
native pair; retain the native service and publisher. Reuse the same public parse
configuration and retain explicit native code/backend identity in input recipes.
No installed processor manifest is changed. This supersedes the earlier plan's
preference for a new generic pair, based on the actual current continuation list.
