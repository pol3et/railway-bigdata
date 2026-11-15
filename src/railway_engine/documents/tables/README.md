# Tables and scan enrichment

Q owns this package and `tests/engine/Q`. It consumes C's closed schemas,
D's coordinate conversion, E's document publication, T's canonical writer,
R's registered storage and J's publication fence. It adds no database schema,
numeric observations, model calls, chart estimates or source fetches.

## Ports

```python
from railway_engine.documents.tables import TableNormalizer, ScanReader

tables = TableNormalizer(storage, actor_context=actor)
normalized = tables.normalize_tables(
    draft,
    {
        "publisher_family": "german_official",
        "locale": "de",
        "symbol_policy_version": "1",
    },
)
scan = ScanReader(storage, actor_context=actor, run_id=run_id)
result = scan.read_scan_page(
    artifact_sha,
    1,
    {
        "engine": "tesseract",
        "version": "5.3.0",
        "languages": ["hun", "deu", "eng"],
        "dpi": 300,
    },
)
```

Dependencies are constructor-bound; the wire signatures stay frozen. The module
`normalize_tables(draft, options)` is a conservative unbound port: it normalizes
values but adds `grounding_unchecked`. Production character grounding requires
`TableNormalizer(storage, actor_context=actor).normalize_tables`. It reads the
registered original through R, converts pdfplumber word boxes with D's conversion,
and requires exact text inside the cell's own box. A word on another part of the
page cannot verify a cell. Missing boxes remain null and visibly flagged.

The module `read_scan_page` delegates to `ScanReader` within
`with bind_scan_reader(scan): ...`; otherwise it returns `unsupported_reader`.
E can also pass `scan.read_scan_page` to `DocumentParser(scan_reader=...)`.
**Integration action for E:** bind these dependencies in `configured_service`.
E's current direct module imports cannot supply storage/actor/run attribution.
Q's standalone service already binds both readers. No E file was edited.

Structural spans and raw strings are retained. Row/column headers are inferred
from their positions and spans, preserving supplied paths. Values use decimal
strings and exact Decimal scaling. Unit/scale precedence is cell, column header,
row header, title, attached caption, explicitly referenced footnote. Unknown
units are flagged. No automatic document-legend or footnote-status interpretation
is added. A single ambiguous `1.234` needs consistent column evidence; otherwise
it remains null with `ambiguous_number` and the original text.

Policy `1` supports `german_official`/`destatis`/`de` and
`hungarian_official`/`ksh`/`hu`. `austrian_official`/`statistik_austria` use the
specification's provisional German-family assumption. Unknown publishers retain
unresolved symbols, including dashes, without inventing zero. Ellipses, brackets,
preliminary and revised markers retain their publisher-specific meanings.
Totals and percentage shares use exact sums and printed-precision tolerance;
missing members produce `not_run`, never zero. Mismatches retain values and flags.
Multi-page merging, inferred legends, colour statuses and chart reads are deferred.

## OCR

The adapter explicitly constructs Docling's `TesseractCliOcrOptions` with all
three languages. It runs the same local Tesseract CLI through a bounded TSV
adapter to retain per-word confidence and avoid Docling temporary files outside
the raw root. This is OCR text, not trained layout inference. No weights are
downloaded. Version/language mismatches fail explicitly; engine absence returns
`unsupported_reader`. The byte limit is 100 MB, raster limit 40 million pixels,
word limit 50,000 and OCR subprocess timeout 120 seconds. Any PDF text layer
bypasses OCR, even when the caller misroutes the page.

Word JSON is registered as `ocr_words`, `regenerable`, `application/json`, with
source/run/parent-artifact attribution. It contains both boxes, per-word/page
confidence, reader configuration and Hungarian accent-suspect counts. Confidence
below 70, empty text or suspect `ô/õ/û/ũ` yields `needs_review`; NFC normalization
does not repair characters. OCR always has `ocr_read` strength and cannot support
a cost/outcome verdict without human confirmation. Dictionary-hit checks and
trained scan-layout inference are unqualified in this profile. Confidence is
not an accuracy estimate: the executed synthetic test misread `árvíztűrő` despite
a high page confidence. See the lane report for measured denominators.

## Standalone enrichment

The command queues `doc.tables_ocr@1`; existing J workers execute it. Register
with `register_processors(jobs, config)` from this package's `jobs` module.
Queue `documents`, two attempts, no network/model/continuations. E's original
reading remains unchanged. Selected tables and scan pages create a new reading
with the source role preserved, existing images and unselected tables retained.
The new reading, canonical cells/evidence and J success commit together. A killed
publication rolls back; reaping/retry publishes one replacement. Downstream F/N
work is separately scheduled by composition.

P's installed command spelling is:

```sh
python -m railway_engine component documents.tables --manifest output/checkpoint/documents.json
# Equivalent:
python -m railway_engine.documents.tables --manifest output/checkpoint/documents.json
```

The manifest is `{"documents":[{"artifact_sha":"<hash>","reading_id":"<published UUID>",
"pages":[1],"context":{"workspace_id":"<UUID>","request_id":"<UUID>"}}]}`.
It extends the acquisition manifest with the stored reading ID; acquisition
handoffs alone cannot identify a reading. Optional `priority_class` defaults to
`scheduled`. Optional `--wait` reports actual job state, up to 1200 seconds.

`RAIL_TABLES_CONFIG` names a public JSON file with exactly:

```json
{
  "publisher_family": "german_official",
  "locale": "de",
  "symbol_policy_version": "1",
  "ocr_config": {
    "engine": "tesseract", "version": "5.3.0",
    "languages": ["hun", "deu", "eng"], "dpi": 300
  }
}
```

Use `ocr_config: null` when unprovisioned; scan images remain and pages stay
`needs_review` with `scan_unavailable`. Worker connections come from
`RAIL_ADMIN_RO_DATABASE_URL`, `RAIL_DATABASE_URL`, `RAIL_RAW_ROOT`; the CLI uses
`RAIL_JOB_DATABASE_URL`. Storage/metadata connections must be autocommit outside
J's fence. Inside it, registration shares the publication connection. Production
workers need job_runner/doc_writer capabilities and the pending raw grants;
Q neither supplies credentials nor broadens grants. P owns dependencies and
package-data inclusion for the registry JSON and C schemas.

## Verification

```sh
uv sync --python 3.12 --frozen --group dev
uv pip install --python .venv/bin/python 'docling==2.150.1' 'pdfplumber==0.11.10' 'pypdfium2==5.15.2' 'lingua-language-detector==2.2.0' ruff
RAIL_TEST_POSTGRES_PORT=55450 docker compose --env-file /dev/null -p eng-q -f infra/containers/compose.test.yaml up -d --wait
docker compose --env-file /dev/null -p eng-q -f tests/engine/Q/compose.ocr.yaml up -d --build
./scripts/check Q -q -p no:cacheprovider --basetemp=<home>/.cache/agents/pytest/eng-q
```

The PostgreSQL tests apply the real manifest with DA/DB/DC/T/S/G/R/J/H migrations.
They use bootstrap privileges because runtime raw grants are an integration gap.
Unit grids and recorded OCR outputs are synthetic; `MemoryStorage` is confined
to unit tests. The Docker OCR test runs real Tesseract and language packs, with
no host port and networking disabled. Its reference text is synthetic, not human
course gold. No actual captured-corpus accuracy or trained layout is claimed.

Research: local contracts/specifications and pinned Docling implementation;
[Tesseract command-line documentation](https://tesseract-ocr.github.io/tessdoc/Command-Line-Usage.html)
for multi-language/TSV behavior (Ref was out of credits; DDG fallback).
