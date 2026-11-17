"""Analytic labels need no document corpus; reuse the offline compiler primitives."""
import json
from pathlib import Path

from labelling.portable import script_json
from .bank import ROOT, verify_bundle


def build_page(bundle, output):
    verify_bundle(bundle)
    catalogue = json.loads((ROOT / 'config/catalogue/reference.json').read_text())['tables']
    # Catalogue terms are display data, never an interpretation path.
    names = {}
    for term in catalogue['term']:
        if term['target_kind'] == 'code' and term['language'] == 'en' and term['term'] != term['target_key']:
            names.setdefault(term['target_key'], term['term'])
    choices = dict(measures=[dict(value=m['metric_key'], label=m['label']) for m in catalogue['metric']],
                   countries=[dict(value=code, label=f'{names.get(code, code)} ({code})')
                              for code in sorted({t['target_key'] for t in catalogue['term'] if t['target_kind'] == 'code'})])
    template = Path(__file__).with_name('page.html').read_text()
    head, tail = template.split('/* ISSUED_DATA */', 1)
    html = head + 'const bundle=' + script_json(bundle) + '; const choices=' + script_json(choices) + ';' + tail
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, encoding='utf-8')
    return target
