"""Repeat the A1 numeric-cell test through the retained-PDF production reader."""
import argparse
import json
from pathlib import Path
from time import monotonic
from uuid import uuid4

from railway_engine.documents.parse import DocumentParser
from railway_engine.documents.parse.service import empty_or_normalize
from railway_engine.evaluation.documents import a1_score as a1
from railway_engine.evaluation.documents.metrics import match, normalized
from railway_engine.evaluation.documents.readers import BytesSource, TextLayerReader, handoff


def production(data, page):
    source = BytesSource(data)
    metadata = handoff(data, page)
    parser = DocumentParser(source, metadata, run_id=str(uuid4()), artifacts_path=None)
    hints = dict(media_type='application/pdf', language_hint=page['language'],
                 doc_type_hint='report', page_range=[page['page_no']])
    draft = parser.parse_structure(metadata['artifact_sha256'], hints,
                                   dict(mode='batch', max_rung='R1', vision_token_budget=0, deadline_s=120))
    selected = next(p for p in draft['pages'] if p['page_no'] == page['page_no'])
    if selected['status'] not in ('accepted', 'needs_review'):
        raise ValueError(f"Page failed: {selected['status']}")
    tables = empty_or_normalize(draft, publisher_family='retained', locale=page['language'])
    cells = [dict(cell, text=cell['text_raw']) for t in tables['tables'] for cell in t['cells']]
    return dict(cells=cells, tables=len(tables['tables']), status=selected['status'],
                text_available=selected['text_available'], route=selected['route']['reader'])


def score(gold, cells):
    pairs = match(gold, cells)
    return dict(labels=len(gold), predictions=len(cells), matched=len(pairs),
                exact=sum(normalized(gold[i]['text']) == normalized(cells[j]['text'])
                          for i, j in pairs.items()),
                numeric=sum(a1.same_number(gold[i]['value_num'], cells[j].get('value_num'))
                            for i, j in pairs.items()))


def evaluate(root):
    issued, returned, manifest = [json.loads((a1.FIXTURES / name).read_text(encoding='utf8'))
                                  for name in ('a1-assignment.json', 'a1-snippet-labels.json', 'a1-sources.json')]
    imported = a1.import_return(issued, returned)
    sources = {p['page_id']: p for p in manifest['pages']}
    rows = []
    control = TextLayerReader()
    for gold in imported['confirmed_pages']:
        if not gold['cells']:
            continue
        page = sources[gold['page_id']]
        if page['media_type'] != 'application/pdf' or any(page[k] != gold[k] for k in a1.IDENTITY):
            raise ValueError('Mismatched source page')
        data = a1.load_source(root, page['artifact_sha256'])
        # Give production only unlabelled document metadata. Score geometry afterwards.
        result = production(data, {k: page[k] for k in ('language', 'page_no')})
        cells = result.pop('cells')
        baseline = control.read(data, a1.reader_input(gold), deadline=monotonic() + 120)
        rows.append(dict(page=page['page_id'], physical=page['page_no'], sha256=page['artifact_sha256'],
                         **result, production=score(gold['cells'], cells),
                         conditional=score(gold['cells'], baseline['cells'])))
    if len({r['page'] for r in rows}) != len(rows) or sum(r['production']['labels'] for r in rows) != 17:
        raise ValueError('Incomplete A1 numeric sample')
    return dict(revision=control.revision, bundle=issued['bundle_sha256'],
                labels=imported['return_sha256'], pages=rows)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--data-root', type=Path, required=True)
    print(json.dumps(evaluate(cli.parse_args().data_root), indent=2))
