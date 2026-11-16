#!/usr/bin/env python3
"""Generate proposed terms from the reviewed offline geography list (no network)."""
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

ROOT = Path(__file__).resolve().parents[1]


def generate():
    path = ROOT / 'config/catalogue/reference.json'
    reference = json.loads(path.read_text())
    terms = reference['tables']['term']
    existing = {(t['term'].strip().lower(), t['language'], t['target_kind'], t['target_key']) for t in terms}
    added = []
    geos = json.loads((ROOT/'config/catalogue/geographies.json').read_text())['geographies']
    for geo in geos:
        names = {'en': [geo['code']]}
        for language, values in geo['names'].items():
            names.setdefault(language, []).extend(values)
        for language, values in sorted(names.items()):
            for name in values:
                key = (name.strip().lower(), language, 'code', geo['code'])
                if key in existing:
                    continue
                existing.add(key)
                term = dict(id=str(uuid5(NAMESPACE_URL,'railway:geography:'+json.dumps(key,ensure_ascii=False))),
                    version=1,status='proposed',term=name,language=language,target_kind='code',
                    target_key=geo['code'],is_default=True,weight='2',origin='curated')
                terms.append(term)
                added.append(term)
    path.write_text(json.dumps(reference,ensure_ascii=False,indent=2)+'\n')
    return added


if __name__ == '__main__':
    added = generate()
    # The migration is an append-only proposal; normal reference acceptance still
    # validates published bindings and audits the resulting accepted graph.
    def literal(s): return "'"+str(s).replace("'","''")+"'"
    lines = ['-- Generated from config/catalogue/geographies.json by scripts/catalogue-geographies.py.',
             'SET LOCAL ROLE data_owner;']
    for t in added:
        fields = ','.join(t)
        values = ','.join('true' if v is True else str(v) if type(v) is int else literal(v) for v in t.values())
        lines.append(f'INSERT INTO catalog.term ({fields}) VALUES ({values}) ON CONFLICT DO NOTHING;')
    if added:
        (ROOT/'db/migrations/0043a_geography_terms.sql').write_text('\n'.join(lines+['RESET ROLE;'])+'\n')
    print(f'{len(added)} geography terms added')
