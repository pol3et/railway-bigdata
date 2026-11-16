"""Read-only provenance for golden-case evidence: where each value came from.

The issued bundle stays unchanged. This module looks up, for every evidence
entry, the publisher, dataset, recorded download address and capture time in the
review database, then reads the retained capture (verified by SHA-256) to cut out
the exact rows around the cited cell. Nothing is fetched from the network and no
address is invented: a missing address stays ``None`` and the page says so.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import xml.etree.ElementTree as ET
from pathlib import Path

SCHEMA_VERSION = 'railway-golden-source-context-v1'
TIME_COLUMNS = ('TIME_PERIOD', 'Year', 'TIME', 'year', 'period')
FLAG_COLUMNS = ('OBS_FLAG', 'CONF_STATUS')
NEIGHBOURS = 3
LONG_FIELD = 300


def capture_path(raw_roots, sha):
    """Return the first retained capture whose bytes hash to ``sha``."""
    for root in raw_roots:
        path = Path(root) / 'sha256' / sha[:2] / sha[2:4] / sha
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == sha:
            return path
    return None


def _rows(data: bytes, encoding: str):
    text = data.decode(encoding or 'utf-8')
    first = text.split('\n', 1)[0]
    delimiter = ';' if first.count(';') > first.count(',') else ','
    return list(csv.reader(io.StringIO(text), delimiter=delimiter))


def file_title(data: bytes, encoding: str):
    """A leading title line (one non-empty cell) is the publisher's table title."""
    rows = _rows(data, encoding)
    if rows and len([c for c in rows[0] if c.strip()]) == 1 and len(rows) > 1:
        return rows[0][0].strip() or None
    return None


def catalogue_title(data: bytes, code: str):
    """English dataset title from a captured publisher table of contents."""
    for _, element in ET.iterparse(io.BytesIO(data)):
        if element.tag.endswith('leaf'):
            codes = [c.text for c in element if c.tag.endswith('code')]
            if code in codes:
                titles = {c.get('language'): (c.text or '').strip() for c in element if c.tag.endswith('title')}
                return titles.get('en') or next(iter(titles.values()), None)
            element.clear()
    return None


def excerpt(data: bytes, locator: dict, expected: str | None):
    """Cut the cited row (and neighbours sharing its series key) out of a CSV capture."""
    if locator.get('selector_type') != 'csv_cell':
        return None
    rows = _rows(data, locator.get('encoding'))
    key, column = locator.get('key') or {}, locator.get('column')
    header_at = next((i for i, row in enumerate(rows) if column in row and all(k in row for k in key)), None)
    if header_at is None:
        return None
    header = rows[header_at]
    body = [dict(zip(header, row)) | {'__row': n} for n, row in enumerate(rows[header_at + 1:], 1) if any(c.strip() for c in row)]
    match = [r for r in body if all(r.get(k) == v for k, v in key.items())]
    if len(match) != 1:
        return None
    target = match[0]
    cell = target.get(column, '')
    matches = expected is None or cell.strip() == (expected or '').strip()
    time = next((k for k in key if k in TIME_COLUMNS), None)
    if time is None:
        fields, omitted = [], []
        for name in header:
            value = target.get(name, '')
            if len(value) > LONG_FIELD:
                omitted.append(name)
                continue
            fields.append([name, value, name == column])
        links = [dict(label=name, url=target[name]) for name in header
                 if target.get(name, '').startswith(('https://', 'http://')) and len(target[name]) <= 2000]
        return dict(kind='record', row=target['__row'], fields=fields, omitted_fields=omitted,
                    links=links, highlight_column=column, cell=cell, cell_matches=matches)
    series = [r for r in body if all(r.get(k) == v for k, v in key.items() if k != time)]
    position = series.index(target)
    window = series[max(0, position - NEIGHBOURS):position + NEIGHBOURS + 1]
    columns = [k for k in key if k != time] + [time, column] + [c for c in FLAG_COLUMNS if c in header and c != column]
    table = [dict(row=r['__row'], cells=[r.get(c, '') for c in columns], highlight=r is target) for r in window]
    return dict(kind='table', columns=columns, rows=table, highlight_column=column,
                time_column=time, cell=cell, cell_matches=matches)


def build_source_context(db, bundle: dict, raw_roots) -> dict:
    """Return provenance keyed by evidence_id for every entry in the issued bundle."""
    entries = {}
    for entry in bundle['evidence']:
        content = json.loads(entry['content'])
        locator = json.loads(entry['locator'])
        row = db.execute(
            """SELECT s.publisher_label, s.home_url, d.publisher_code, d.title, d.id::text,
                      f.requested_uri, f.captured_at, f.capture_kind, f.artifact_sha, s.id::text
                 FROM core.reading r JOIN core.edition e ON e.id=r.edition_id
                 JOIN core.dataset d ON d.id=e.dataset_id JOIN raw.source s ON s.id=d.source_id
                 LEFT JOIN raw.fetch f ON f.source_id=s.id AND f.artifact_sha=%s
                WHERE r.id=%s ORDER BY f.captured_at LIMIT 1""",
            (entry['artifact_sha256'], entry['reading_id'])).fetchone()
        if row is None:
            entries[entry['evidence_id']] = dict(artifact_sha256=entry['artifact_sha256'], available=False)
            continue
        publisher, home, code, title, dataset_id, uri, captured, capture_kind, fetched_sha, source_id = row
        path = capture_path(raw_roots, entry['artifact_sha256'])
        data = path.read_bytes() if path else None
        title_value, title_basis = None, None
        if title and title != code:
            title_value, title_basis = title, 'dataset register'
        if title_value is None:
            for (toc_sha,) in db.execute(
                    "SELECT artifact_sha FROM raw.fetch WHERE source_id=%s AND requested_uri LIKE '%%/catalogue/toc/%%' AND artifact_sha IS NOT NULL ORDER BY captured_at DESC",
                    (source_id,)).fetchall():
                toc = capture_path(raw_roots, toc_sha)
                if toc and (found := catalogue_title(toc.read_bytes(), code)):
                    title_value, title_basis = found, 'publisher catalogue capture'
                    break
        if title_value is None and data is not None:
            found = file_title(data, locator.get('encoding'))
            if found:
                title_value, title_basis = found, 'title line of the captured file'
        metric = None
        if 'series' in content:
            dims = content['series'].get('dimensions') or {}
            for key, label, population, definition, comparability, native in db.execute(
                    """SELECT m.metric_key, m.label, b.population_note, b.definition_note, b.comparability_class, b.native_filter
                         FROM catalog.metric_binding b JOIN catalog.metric m ON m.id=b.metric_id
                        WHERE b.dataset_id=%s AND b.frequency=%s ORDER BY b.binding_key, b.version DESC""",
                    (dataset_id, content['series'].get('frequency'))).fetchall():
                if native.get('unit') == dims.get('unit'):
                    metric = dict(key=key, label=label, population_note=population,
                                  definition_note=definition, comparability_class=comparability)
                    break
        expected = content.get('value_raw', content.get('amount_raw'))
        entries[entry['evidence_id']] = dict(
            available=True, artifact_sha256=entry['artifact_sha256'], capture_verified=data is not None,
            publisher=publisher, publisher_home_url=home or None, dataset_code=code,
            dataset_title=title_value, dataset_title_basis=title_basis,
            source_url=uri if fetched_sha == entry['artifact_sha256'] else None,
            captured_at=captured.isoformat() if captured else None, capture_kind=capture_kind,
            metric=metric, excerpt=excerpt(data, locator, expected) if data is not None else None)
    return dict(schema_version=SCHEMA_VERSION, bundle_sha256=bundle['bundle_sha256'], entries=entries)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--raw-root', type=Path, action='append', default=[], help='Retained capture root (sha256/aa/bb/SHA)')
    parser.add_argument('--database-url-env', default='RAIL_SOURCE_DATABASE_URL', help='Environment variable holding a read connection')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
    import psycopg
    url = os.environ.get(args.database_url_env)
    if not url:
        parser.exit(78, f'missing {args.database_url_env}\n')
    bundle = json.loads(args.bundle.read_text())
    with psycopg.connect(url) as db:
        db.read_only = True
        context = build_source_context(db, bundle, args.raw_root)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(context, ensure_ascii=False, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    missing = [k for k, v in context['entries'].items() if not v.get('capture_verified')]
    print(json.dumps(dict(entries=len(context['entries']), without_capture=len(missing), out=str(args.out))))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
