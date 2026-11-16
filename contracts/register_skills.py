"""Register E1 ownership and append its migration without rewriting the prefix."""
import hashlib
import json
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    from check import check_ownership
    path = ROOT / 'contracts/ownership.json'
    value = json.loads(path.read_text())
    existing = {item['path']:item for item in value['paths']}
    for name, kind, owner in (
        ('src/railway_engine/skills','tree','RL'), ('config/skills','tree','RL'),
        ('tests/fixtures/skills','tree','RL'), ('db/migrations/0047a_skill_selection.sql','file','RL'),
        ('scripts/pin-skills.py','file','RL')):
        item = dict(path=name, kind=kind, owner=owner)
        if name in existing and existing[name] != item: raise ValueError('Ownership differs: '+name)
        if name not in existing: value['paths'].append(item)
    check_ownership(value)
    path.write_text(json.dumps(value,indent=2)+'\n')
    name = '0047a_skill_selection.sql'
    for filename, item in (
        ('migrations.json',dict(file=name, owner='RL')),
        ('migrations.lock.json',dict(file=name,sha256=hashlib.sha256((ROOT/'db/migrations'/name).read_bytes()).hexdigest()))):
        path = ROOT/'contracts'/filename
        value = json.loads(path.read_text())
        prior = next((row for row in value['migrations'] if row['file']==name),None)
        if prior is not None and prior != item: raise ValueError('Migration prefix differs')
        if prior is None: value['migrations'].append(item)
        path.write_text(json.dumps(value,indent=2)+'\n')
    path = ROOT/'contracts/examples/manifest.json'
    value = json.loads(path.read_text())
    examples = [row for row in value['examples'] if not row['name'].startswith('skill.')]
    active = json.loads((ROOT/'config/skills/stats-compare/skill.yaml').read_text())
    draft = json.loads((ROOT/'config/skills/explain-change/skill.yaml').read_text())
    unsupported = deepcopy(active)
    unsupported['schema_version'] = 'skill/2'
    extra = deepcopy(active)
    extra['unknown'] = True
    for name, instance, valid in (
        ('active', active, True), ('draft', draft, True),
        ('unsupported-version', unsupported, False), ('unknown-field', extra, False)):
        examples.append(dict(name='skill.'+name, schema='schema/skill.schema.json',
                             valid=valid, instance=instance))
    value['examples'] = examples
    path.write_text(json.dumps(value,indent=2)+'\n')


if __name__ == '__main__': main()
