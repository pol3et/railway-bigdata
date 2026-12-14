# A1 sampled parsing score

- Ten development pages, 37 sampled snippets and 17 numeric annotations; not a held-out or exhaustive table benchmark.
- Text-layer cell scores are conditional on human-selected boxes and coordinates, not table detection accuracy.
- Snippet hits mean normalized text containment at the labelled location; cell exact means identical normalized printed text.
- Cell precision is restricted to predicted cells overlapping labelled numeric boxes (IoU >= 0.5); unlabelled page content is excluded.
- Metric-name extraction is unscorable: this reader has no metric-name output. Human metric descriptions are retained without semantic guessing.
- The human notes flag non-table numbers, a formula caveat and a quarter. Labels are preserved verbatim, not silently corrected.
- Native HTML controls are unsupported by this PDF reader. Empty scans are scored as misses when the reader completes.
- Zero denominators are null (unsupported), never perfect scores. Overall rates pool counts over scored pages only.

| Page | Physical page | Status | Snippet hits | Cell exact | Value precision | Value recall |
|---|---:|---|---|---|---|---|
| DE1 | 45 | scored | 5/5 (100.0%) | 0/2 (0.0%) | 0/0 (N/A) | 0/2 (0.0%) |
| DE2 | 44 | scored | 2/3 (66.7%) | 0/0 (N/A) | 0/0 (N/A) | 0/0 (N/A) |
| HU1 | 8 | scored | 3/6 (50.0%) | 0/4 (0.0%) | 2/2 (100.0%) | 2/4 (50.0%) |
| HU2 | 9 | scored | 2/6 (33.3%) | 0/6 (0.0%) | 2/2 (100.0%) | 2/6 (33.3%) |
| EN1 | 16 | scored | 4/5 (80.0%) | 0/5 (0.0%) | 0/0 (N/A) | 0/5 (0.0%) |
| EN2 | 51 | scored | 3/3 (100.0%) | 0/0 (N/A) | 0/0 (N/A) | 0/0 (N/A) |
| SC1 | 3 | scored | 0/1 (0.0%) | 0/0 (N/A) | 0/0 (N/A) | 0/0 (N/A) |
| CH1 | 3 | Unscorable: encrypted_document_unsupported | N/A | N/A | N/A | N/A |
| WEB1 | 1 | Unscorable: native_control_unsupported_by_pdf_reader | N/A | N/A | N/A | N/A |
| WEB2 | 1 | Unscorable: native_control_unsupported_by_pdf_reader | N/A | N/A | N/A | N/A |

## Overall

Scored 7/10 assigned pages.

- snippets_found: 19/29 (65.5%)
- snippet_tokens: 40/50 (80.0%)
- snippet_numbers: 10/17 (58.8%)
- associations: 0/15 (0.0%)
- cell_exact: 0/17 (0.0%)
- cell_value_precision: 4/4 (100.0%)
- cell_value_recall: 4/17 (23.5%)
- cell_association_recall: 0/17 (0.0%)

## Human problem notes

| Page | Note | Status |
|---|---|---|
| DE1 | It is alias of subsection 2 of section 7 not table content | requires adjudication |
| HU1 | Some change in metric formula is mentioned in caption for the table | requires adjudication |
| HU2 | It is not from table  | requires adjudication |
| CH1 | It is second quarter of year 2017 | requires adjudication |

## Provenance

Bundle SHA-256: `e82cdb0b2fd101fc8e44d9c69be1dc4a7f7323a7ffdb21c39abdb4dea6997155`.
Return SHA-256: `8c515ce251fb9f16c1171c9f04bd2d17b57c3fd09a2b5bebbd4a6e465b458b36`.
JSON retains source identities, reader outputs and human metric descriptions.
