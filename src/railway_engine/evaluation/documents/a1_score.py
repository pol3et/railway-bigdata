"""Import A1's blind return and measure sampled parsing with the existing R1 reader.

Run ``python -m railway_engine.evaluation.documents.a1_score --help``.
No network, database, model calls, or new parsing heuristics are used.
"""
from __future__ import annotations

import argparse
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
from time import monotonic

from .metrics import correct, count, match, normalized
from .snippets import score_snippets, unpack_snippet_export

FIXTURES = Path(__file__).with_name('fixtures')
IDENTITY = ('page_id', 'page_no', 'artifact_sha256', 'image_sha_view', 'language', 'page_kind')
METRICS = ('snippets_found', 'snippet_tokens', 'snippet_numbers', 'associations',
           'cell_exact', 'cell_value_precision', 'cell_value_recall', 'cell_association_recall')
LIMITATIONS = [
    'Ten development pages, 37 sampled snippets and 17 numeric annotations; not a held-out or exhaustive table benchmark.',
    'Text-layer cell scores are conditional on human-selected boxes and coordinates, not table detection accuracy.',
    'Snippet hits mean normalized text containment at the labelled location; cell exact means identical normalized printed text.',
    'Cell precision is restricted to predicted cells overlapping labelled numeric boxes (IoU >= 0.5); unlabelled page content is excluded.',
    'Metric-name extraction is unscorable: this reader has no metric-name output. Human metric descriptions are retained without semantic guessing.',
    'The human notes flag non-table numbers, a formula caveat and a quarter. Labels are preserved verbatim, not silently corrected.',
    'Native HTML controls are unsupported by this PDF reader. Empty scans are scored as misses when the reader completes.',
    'Zero denominators are null (unsupported), never perfect scores. Overall rates pool counts over scored pages only.',
]


def import_return(issued, returned):
    """Validate identities, geometry, annotation hashes and human confirmation."""
    labels = [row for s in returned['labels']['sessions'] for row in s['labels']]
    if set(returned['pages']) != {r['item_id'] for r in labels}:
        raise ValueError('saved pages and returned labels differ')
    result = unpack_snippet_export(issued, returned)
    result['error_analysis'] = [
        dict(item_id=row['item_id'], page_id=returned['pages'][row['item_id']]['page_id'],
             page_no=returned['pages'][row['item_id']]['page_no'],
             problem=row['problem'], status='human_note_requires_adjudication')
        for row in labels if row.get('problem')
    ]
    return result


def reader_input(gold):
    """R1 needs geometry; never pass human text, headers, units or metric names."""
    return {**{k: gold[k] for k in IDENTITY}, 'regions': [],
            'cells': [{k: cell[k] for k in ('table_id', 'r', 'c', 'bbox_norm')}
                      for cell in gold['cells']]}


def same_number(a, b):
    try:
        return a is not None and b is not None and Decimal(a) == Decimal(b)
    except (InvalidOperation, TypeError, ValueError):
        return False


def score_cells(gold, prediction):
    """One-to-one geometry matches, restricted to labelled numeric support."""
    from .metrics import iou

    gs = gold.get('cells', [])
    ps = [p for p in prediction.get('cells', [])
          if any(iou(g['bbox_norm'], p.get('bbox_norm')) >= .5 for g in gs)]
    pairs = match(gs, ps)
    exact = sum(normalized(gs[i]['text']) == normalized(ps[j].get('text', ''))
                for i, j in pairs.items())
    values = sum(same_number(gs[i]['value_num'], ps[j].get('value_num'))
                 for i, j in pairs.items())
    associations = sum(correct(gs[i], ps[j]) for i, j in pairs.items())
    return dict(cell_exact=count(exact, len(gs) + len(ps) - len(pairs)),
                cell_value_precision=count(values, sum(p.get('value_num') is not None for p in ps)),
                cell_value_recall=count(values, len(gs)),
                cell_association_recall=count(associations, len(gs)))


def source_path(root, sha):
    if len(sha) != 64 or any(c not in '0123456789abcdef' for c in sha):
        raise ValueError('invalid artifact hash')
    return Path(root) / 'raw' / 'sha256' / sha[:2] / sha[2:4] / sha


def load_source(root, sha):
    path = source_path(root, sha)
    if not path.is_file():
        raise ValueError('source_missing')
    if path.stat().st_size > 100_000_000:
        raise ValueError('source_exceeds_reader_limit')
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise ValueError('source_hash_mismatch')
    return data


def evaluate(issued, returned, sources, data_root, *, reader=None):
    imported = import_return(issued, returned)
    confirmed = {p['page_id']: p for p in imported['confirmed_pages']}
    entries = {}
    for source in sources['pages']:
        if source['page_id'] in entries:
            raise ValueError('duplicate source page')
        entries[source['page_id']] = source
    rows = []
    for item in issued['items']:
        identity = item['payload']['data']
        page_id = identity['page_id']
        gold, entry = confirmed.get(page_id), entries.get(page_id)
        row = {**{k: identity[k] for k in IDENTITY}, 'item_id': item['item_id'],
               'status': 'unscorable', 'metrics': {},
               'metric_names': {'status': 'unscorable', 'reason': 'reader_has_no_metric_name_output',
                                'human_labels': imported.get('metrics', {}).get(item['item_id'], {})}}
        rows.append(row)
        if gold is None:
            row['reason'] = 'no_confirmed_human_return'
            continue
        if entry is None or any(entry.get(k) != identity[k] for k in IDENTITY):
            row['reason'] = 'source_identity_mismatch'
            continue
        row['document_title'] = entry.get('dataset_title')
        row['publisher'] = entry.get('publisher')
        if entry['media_type'] != 'application/pdf':
            row['reason'] = 'native_control_unsupported_by_pdf_reader'
            continue
        try:
            data = load_source(data_root, gold['artifact_sha256'])
        except ValueError as exc:
            row['reason'] = str(exc)
            continue
        if reader is None:
            from .readers import TextLayerReader
            reader = TextLayerReader()
        try:
            prediction = reader.read(data, reader_input(gold), deadline=monotonic() + 120)
        except (ValueError, RuntimeError, TimeoutError) as exc:
            # Exception text can contain host paths. Preserve the class only.
            row['reason'] = ('encrypted_document_unsupported'
                             if str(exc) == 'encrypted document unavailable'
                             else 'reader_error:' + type(exc).__name__)
            continue
        if prediction.get('status') not in ('accepted', 'needs_review'):
            row['reason'] = 'reader_status:' + str(prediction.get('status'))
            continue
        sampled = score_snippets(gold, prediction)
        row.update(status='scored', reason=None, conditional_on_gold_boxes=True,
                   reader_revision=reader.revision, reader_status=prediction['status'],
                   metrics={k: v for k, v in sampled.items() if k in METRICS},
                   prediction={k: prediction.get(k) for k in ('cells', 'regions', 'status', 'revision')})
        row['metrics'].update(score_cells(gold, prediction))
    overall = {k: count(sum(r['metrics'].get(k, {}).get('numerator', 0) for r in rows),
                        sum(r['metrics'].get(k, {}).get('denominator', 0) for r in rows))
               for k in METRICS}
    return dict(schema_version='railway-a1-score/1',
                generated_utc=datetime.now(UTC).isoformat(),
                bundle_sha256=issued['bundle_sha256'],
                return_sha256=imported['return_sha256'],
                export_sha256=hashlib.sha256(json.dumps(returned, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest(),
                reader='text_layer', measurement='sampled_conditional_on_gold_boxes',
                limitations=LIMITATIONS, pages=rows, error_analysis=imported['error_analysis'],
                overall=dict(assigned_pages=len(rows), confirmed_pages=imported['labelled'],
                             scored_pages=sum(r['status'] == 'scored' for r in rows),
                             unscorable_pages=sum(r['status'] != 'scored' for r in rows),
                             metrics=overall))


def format_count(metric):
    n, d, v = (metric[k] for k in ('numerator', 'denominator', 'value'))
    return f'{n}/{d} ({v:.1%})' if v is not None else f'{n}/{d} (N/A)'


def markdown(report):
    lines = ['# A1 sampled parsing score', '', *['- ' + s for s in report['limitations']], '',
             '| Page | Physical page | Status | Snippet hits | Cell exact | Value precision | Value recall |',
             '|---|---:|---|---|---|---|---|']
    columns = ('snippets_found', 'cell_exact', 'cell_value_precision', 'cell_value_recall')
    for row in report['pages']:
        values = [format_count(row['metrics'][k]) if k in row['metrics'] else 'N/A' for k in columns]
        status = 'scored' if row['status'] == 'scored' else 'Unscorable: ' + row['reason']
        lines.append(f"| {row['page_id']} | {row['page_no']} | {status} | " + ' | '.join(values) + ' |')
    lines += ['', '## Overall', '',
              f"Scored {report['overall']['scored_pages']}/{report['overall']['assigned_pages']} assigned pages.", '']
    lines += [f'- {k}: {format_count(v)}' for k, v in report['overall']['metrics'].items()]
    lines += ['', '## Human problem notes', '', '| Page | Note | Status |', '|---|---|---|']
    for row in report['error_analysis']:
        note = row['problem'].replace('|', '\\|').replace('\n', ' ')
        lines.append(f"| {row['page_id']} | {note} | requires adjudication |")
    lines += ['', '## Provenance', '', f"Bundle SHA-256: `{report['bundle_sha256']}`.",
              f"Return SHA-256: `{report['return_sha256']}`.",
              'JSON retains source identities, reader outputs and human metric descriptions.', '']
    return '\n'.join(lines)


def write_report(out, report):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'results.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    (out / 'results.md').write_text(markdown(report))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--assignment', type=Path, default=FIXTURES / 'a1-assignment.json')
    parser.add_argument('--labels', type=Path, default=FIXTURES / 'a1-snippet-labels.json')
    parser.add_argument('--sources', type=Path, default=FIXTURES / 'a1-sources.json')
    parser.add_argument('--data-root', type=Path, default=Path(os.environ.get('RAIL_DATA_ROOT', Path.home() / 'railway-data')))
    parser.add_argument('--out', type=Path)
    args = parser.parse_args(argv)
    report = evaluate(*(json.loads(p.read_text()) for p in (args.assignment, args.labels, args.sources)), args.data_root)
    out = args.out or args.data_root / 'defense' / 's-snippet' / 'run'
    write_report(out, report)
    print(markdown(report))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
