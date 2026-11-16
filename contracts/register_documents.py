"""Register the document lane's new ownership roots, then regenerate C outputs.

Existing shared ownership stays authoritative. No ownership generator preceded
this lane; this small registration is deterministic and refuses overlap.
"""
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
PATHS={
    'src/railway_engine/documents/load':('DL','tree'),
    'config/documents':('DL','tree'),
    'tests/engine/DL':('DL','tree'),
    'tests/engine/DT':('DT','tree'),
    'tests/engine/DV':('DV','tree'),
    'db/tests/DV':('DV','tree'),
    'db/migrations/0028a_document_inspection.sql':('DV','file'),
}


def main():
    from check import check_ownership
    path=ROOT/'contracts/ownership.json';value=json.loads(path.read_text())
    existing={p['path']:p for p in value['paths']}
    for name,(owner,kind) in PATHS.items():
        entry=dict(path=name,owner=owner,kind=kind)
        if name in existing and existing[name]!=entry:raise ValueError('Ownership differs: '+name)
        if name not in existing:value['paths'].append(entry)
    check_ownership(value)
    path.write_text(json.dumps(value,indent=2)+'\n')


if __name__=='__main__':main()
