# Parsing score on the labelled sample

The unchanged scorer recovers **19/29 snippets (65.5%)** and **4/17 numeric
cells (23.5% recall)** both before and after the reader merge. There is no
measured improvement on this sample. This is a development sample with human
selected cell boxes, not an automatic table detection or release qualification
result. No hosted model, OCR model, database or network is used by the scorer.

The before code is `8ea5260fe4fc16d3b11f4e05567b01e4f33935ba`. The after
code is `ede9b3987839ed30cbf1ee679699c3e76d54e59b`, which includes the reviewed
reader merge `0ef68a9250da31333c34ad711e38c5b3a8fb5381`. Both versions use
the same `a1_score.py`, assignment, human return, source manifest, retained
source bytes and Python environment. The before probe also reproduced the
earlier A1 run's complete page results and aggregate counts.

| Measure | Before | After | Change |
|---|---:|---:|---:|
| Assigned / confirmed pages | 10 / 10 | 10 / 10 | 0 |
| Scored pages | 7/10 | 7/10 | 0 |
| Snippets found | 19/29 (65.5%) | 19/29 (65.5%) | 0 pp |
| Snippet tokens recovered | 40/50 (80.0%) | 40/50 (80.0%) | 0 pp |
| Snippet numbers recovered | 10/17 (58.8%) | 10/17 (58.8%) | 0 pp |
| Snippet row/column associations | 0/15 (0.0%) | 0/15 (0.0%) | 0 pp |
| Printed cell exact match | 0/17 (0.0%) | 0/17 (0.0%) | 0 pp |
| Numeric cell precision | 4/4 (100.0%) | 4/4 (100.0%) | 0 pp |
| Numeric cell recall | 4/17 (23.5%) | 4/17 (23.5%) | 0 pp |
| Full cell association recall | 0/17 (0.0%) | 0/17 (0.0%) | 0 pp |

Overall rates pool numerators and denominators over scored pages. Snippet hits
mean normalized text containment at the labelled location. Printed cell exact
match compares normalized printed text; numeric equality compares decimals.
Precision counts predictions overlapping labelled numeric boxes at IoU >= 0.5,
with one-to-one matches. It excludes unlabelled page content. Full association
recall also requires units, row/column headers and any required year. Null
denominators mean unsupported, never perfect scores.

| Page | Physical page | Snippets before → after | Numeric cells before → after | Status in both runs |
|---|---:|---|---|---|
| DE1 | 45 | 5/5 → 5/5 | 0/2 → 0/2 | scored |
| DE2 | 44 | 2/3 → 2/3 | 0/0 → 0/0 | scored; no numeric labels |
| HU1 | 8 | 3/6 → 3/6 | 2/4 → 2/4 | scored |
| HU2 | 9 | 2/6 → 2/6 | 2/6 → 2/6 | scored |
| EN1 | 16 | 4/5 → 4/5 | 0/5 → 0/5 | scored |
| EN2 | 51 | 3/3 → 3/3 | 0/0 → 0/0 | scored; no numeric labels |
| SC1 | 3 | 0/1 → 0/1 | 0/0 → 0/0 | scored scan; no text recovered |
| CH1 | 3 | N/A | N/A | excluded: `encrypted_document_unsupported` |
| WEB1 | 1 | N/A | N/A | excluded: `native_control_unsupported_by_pdf_reader` |
| WEB2 | 1 | N/A | N/A | excluded: `native_control_unsupported_by_pdf_reader` |

The assignment contains 37 snippets. Excluding the encrypted PDF and two HTML
controls removes eight from snippet scoring, leaving 29. All 17 numeric
annotations remain in the scored denominator. The scan is a measured miss,
not an exclusion. Human metric descriptions are retained but metric-name
extraction is unscorable: this reader has no metric-name output.

## What the reader merge changes

The merge adds native-document parsing/publication, legacy Office conversion
and PDF fallback paths, and native grounding in table normalization. The
`evaluation/documents/readers.py` text-layer adapter is unchanged between these
two code versions. Its PDF normalization path produces identical predictions
here. The scorer explicitly selects `TextLayerReader` in both runs; it does
not route the HTML controls through the new native service or invoke legacy
conversion. Thus this comparison tests the existing PDF text-layer path on
the merged code, and does not measure the new readers' native-format quality.

The ten development pages contain no Office-format cases. Only seven PDF
pages are scorable by this command, and the boxes are human selected. The
sample cannot establish whole-corpus performance, complete-table accuracy,
automatic table discovery, OCR quality, reading order, or held-out quality.
The 100% numeric precision has support of only four recovered values; 13 of
17 labelled values are missed. The zero association scores and human caveats
remain open. Labels were preserved without correction or adjudication.

## Human annotation caveats, verbatim

| Page | Original note | Status |
|---|---|---|
| DE1 | `It is alias of subsection 2 of section 7 not table content` | requires adjudication |
| HU1 | `Some change in metric formula is mentioned in caption for the table` | requires adjudication |
| HU2 | `It is not from table ` | requires adjudication |
| CH1 | `It is second quarter of year 2017` | requires adjudication |

The HU2 note includes its original final space. These notes do not silently
change the scoring denominators; CH1 is excluded for encryption independently
of its note. Gold text, values, headers, units and metric descriptions never
enter the reader. Only document identity and numeric-cell geometry do.

## Reproduce both versions

Run from the repository root with retained originals under
`RAIL_DATA_ROOT/raw/sha256/<first two>/<next two>/<artifact hash>`. The scorer
checks every PDF's SHA-256 before parsing. The source manifest and label
fixtures are committed; original documents must already be available locally.

```bash
set -euo pipefail
uv sync --python 3.12.15 --frozen
uv pip install --python .venv/bin/python \
  pdfplumber==0.11.10 lingua-language-detector==2.2.0 numpy==2.5.5
export RAIL_DATA_ROOT="${RAIL_DATA_ROOT:-$HOME/railway-data}"
PYTHON="$PWD/.venv/bin/python"
scratch="$HOME/.cache/agents/codex/parsing-score"
mkdir -p "$scratch"

score_revision() {
  revision="$1"
  name="$2"
  tree=$(mktemp -d "$scratch/$name.XXXXXX")
  git archive "$revision" src/railway_engine contracts labelling config |
    tar -x -C "$tree"
  # Overlay only the identical measurement code and blind-label fixtures.
  git archive HEAD \
    src/railway_engine/evaluation/documents/a1_score.py \
    src/railway_engine/evaluation/documents/fixtures/a1-assignment.json \
    src/railway_engine/evaluation/documents/fixtures/a1-snippet-labels.json \
    src/railway_engine/evaluation/documents/fixtures/a1-sources.json |
    tar -x -C "$tree"
  RAIL_MODEL_PROFILE=scripted PYTHONPATH="$tree/src:$tree" \
    "$PYTHON" -m railway_engine.evaluation.documents.a1_score \
    --data-root "$RAIL_DATA_ROOT" \
    --out "$PWD/output/evaluation/parsing/$name"
  rm -rf "$tree"
}

score_revision 8ea5260fe4fc16d3b11f4e05567b01e4f33935ba before
score_revision ede9b3987839ed30cbf1ee679699c3e76d54e59b after
```

This uses the same scoring command against archived runtime paths from each
version, without changing branches or modifying either runtime. Each run
writes `results.json` and `results.md`. The committed
[comparison.json](../../output/evaluation/parsing/comparison.json) records
runtime versions, code/input identities and output hashes. Timestamps vary
on rerun; every other result field and the Markdown output agree between
the two versions. The committed scorer and fixture hashes identify the
measurement overlay; keep them fixed for later comparisons.

Full result artifacts: [before JSON](../../output/evaluation/parsing/before/results.json),
[after JSON](../../output/evaluation/parsing/after/results.json).
The JSON retains predictions, all exclusions and original human notes.

Bundle SHA-256: `e82cdb0b2fd101fc8e44d9c69be1dc4a7f7323a7ffdb21c39abdb4dea6997155`.
Return SHA-256: `8c515ce251fb9f16c1171c9f04bd2d17b57c3fd09a2b5bebbd4a6e465b458b36`.

Run the full evaluation suite against an isolated PostgreSQL 18/pgvector
fixture by setting `RAIL_TEST_DATABASE_URL` and `RAIL_TEST_POSTGRES_PORT`, then
running `RAIL_MODEL_PROFILE=scripted ./scripts/check ED -q`.
