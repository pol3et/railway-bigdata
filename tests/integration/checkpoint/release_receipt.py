"""Evidence-bound release receipts. A receipt is never broader than its inventory."""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
from uuid import uuid4

HERE = Path(__file__).resolve().parent


def valid_project(project):
    # A receipt may run in a dedicated release repair lane, never a demo/shared lane.
    return isinstance(project,str) and len(project)<=48 and bool(
        re.fullmatch(r'b-release(?:-[a-z0-9]+)*',project))


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def artifact(path):
    path = Path(path).resolve()
    return {'path': str(path), 'sha256': digest(path)}


def valid_artifact(value):
    try:
        path = Path(value['path'])
        return path.is_absolute() and path.is_file() and digest(path) == value['sha256']
    except (OSError, KeyError, TypeError):
        return False


def atomic_json(path, value):
    atomic_text(path, json.dumps(value, indent=2, sort_keys=True, default=str) + '\n')


def atomic_text(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
    try:
        with temporary.open('x') as stream:
            stream.write(value); stream.flush(); os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def validate_inventory(data):
    cases = data.get('cases', [])
    if not cases or not data.get('evidence_paths') or not data.get('tasks'):
        raise ValueError('empty inventory')
    ids = [c['id'] for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError('duplicate inventory case')
    for c in cases:
        if c['transport'] not in ('live', 'scripted') or (c['task_id'] and c['task_id'] not in data['tasks']):
            raise ValueError('invalid inventory case')
    return data


def inventory():
    return validate_inventory(json.loads((HERE / 'release_cases.json').read_text()))


def make_receipt(manifest, checks, cases):
    """Recheck every artifact at packaging; missing cases remain in denominators."""
    frozen = inventory()
    ids = [c['id'] for c in cases]
    if len(set(ids)) != len(ids):
        raise ValueError('duplicate case record')
    if set(ids) - {c['id'] for c in frozen['cases']}:
        raise ValueError('unknown case record')
    problems = list(manifest.get('preflight_errors', []))
    for key, size in [('head',40), ('harness_head',40), ('contract_digest',64),
                      ('migration_manifest_sha256',64), ('capture_manifest_sha256',64), ('profile_identity_sha256',64)]:
        if not re.fullmatch('[0-9a-f]{'+str(size)+'}', str(manifest.get(key,''))):
            problems.append('missing or invalid manifest ' + key)
    if manifest.get('schema_version') != 1 or not valid_project(manifest.get('project')):
        problems.append('invalid manifest schema/project')
    try:
        if datetime.fromisoformat(manifest['finished_at']) < datetime.fromisoformat(manifest['started_at']):
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        problems.append('invalid execution interval')
    for kind in ('runtime','web'):
        if not re.fullmatch('sha256:[0-9a-f]{64}', str(manifest.get('image_ids',{}).get(kind,''))):
            problems.append('missing verified image: '+kind)
    expected = manifest.get('expected_scopes', [])
    scopes = [c['scope'] for c in checks]
    if not expected or len(set(expected)) != len(expected) or sorted(scopes) != sorted(expected):
        problems.append('missing, unexpected or duplicate check scope')
    check_fail = False
    for c in checks:
        if c.get('exit_code') not in (0, None):
            check_fail = True
        if c.get('status') == 'fail': check_fail = True
        if c.get('exit_code') != 0 or c.get('status') != 'pass' or c.get('required_skipped',0):
            problems.append('nonpassing check: '+c['scope'])
        if any(c.get(k) != manifest.get(k) for k in ('head','harness_head')):
            problems.append('mixed check revision: '+c['scope'])
        if not valid_artifact({'path':c.get('log_path'), 'sha256':c.get('log_sha256')}):
            problems.append('missing check log: '+c['scope'])
    ledger = manifest.get('ledger', {})
    money = [ledger.get(k) for k in ('settled_micro_usd','reserved_micro_usd','unresolved_attempts')]
    if any(type(x) is not int or x < 0 for x in money) or (all(type(x) is int for x in money) and
            (money[0] + money[1] > 200000 or money[2])):
        problems.append('unknown, unresolved or over-cap spend')
    records = {c['id']:c for c in cases}
    normalized = []
    for spec in frozen['cases']:
        record = deepcopy(records.get(spec['id'], {}))
        result = dict(spec, status=record.get('status','not_run'), artifacts=record.get('artifacts',[]),
                      reason=record.get('reason','not executed'), terminal=record.get('terminal',False))
        if result['status'] not in ('pass','fail','blocked','not_run'): raise ValueError('invalid case status')
        if result['status'] == 'pass':
            errors = []
            if any(record.get(k) != spec[k] for k in ('transport','answerable','evidence_path_id','task_id')):
                errors.append('case inventory mismatch')
            if any(record.get(k) != manifest.get(k) for k in ('head','harness_head')):
                errors.append('mixed case revision')
            if not result['terminal']: errors.append('missing terminal proof')
            if not result['artifacts'] or not all(valid_artifact(a) for a in result['artifacts']):
                errors.append('missing or changed artifact')
            if errors: result.update(status='blocked', reason='; '.join(errors))
        normalized.append(result)
    passed = [c for c in normalized if c['status']=='pass']
    live = [c for c in passed if c['transport']=='live']
    # Only a completed answerable request proves an integrated evidence path.
    tasks = {c['task_id'] for c in live if c['answerable'] and c['task_id']}
    paths = {c['evidence_path_id'] for c in live if c['answerable'] and c['evidence_path_id']}
    counts = {mode+'_behaviour': {'passed':sum(c['transport']==mode for c in passed),
                                  'total':sum(c['transport']==mode for c in frozen['cases'])}
              for mode in ('live','scripted')}
    counts.update(evidence_paths={'passed':len(paths),'total':len(frozen['evidence_paths'])},
                  answerable_tasks={'passed':len(tasks),'total':len(frozen['tasks'])})
    required = [c for c in normalized if c['required']]
    gate = 'fail' if check_fail or any(c['status']=='fail' for c in required) else (
        'blocked' if problems or any(c['status']!='pass' for c in required) else 'pass')
    # contracts repeats C and smokes repeat components. Neither inflates unit totals.
    unique = {c['scope']:c for c in checks if c['scope'] not in ('contracts','bindings')}
    component = {key:sum(c[key] for c in unique.values() if type(c.get(key)) is int)
                 for key in ('collected','passed','failed','skipped')}
    component['counts_unavailable'] = [c['scope'] for c in unique.values() if c.get('collected') is None]
    return dict(schema_version=1, manifest=deepcopy(manifest), checks=deepcopy(checks), cases=normalized,
                counts=counts, component_tests=component, demo_gate=gate,
                design_floor_met=gate=='pass' and len(paths)==3 and len(tasks)==5 and
                    manifest.get('page_qualification',{}).get('status')=='pass', problems=problems,
                limitations=['Retained public captures; no new collection.',
                    'Default dev starts the answer stack, not full workers.',
                    'Audit, project and page qualification remain separate obligations.',
                    'Fault injection is scripted; it earns no live path or task credit.'])


def write_receipt(out, receipt):
    out=Path(out)
    atomic_json(out/'receipt.json',receipt)
    m=receipt['manifest']; counts=receipt['counts']
    lines=['# Release receipt', '', f"Demo gate: **{receipt['demo_gate']}**. Full design floor: **{receipt['design_floor_met']}**.",
           f"Application: `{m.get('head')}`. Harness: `{m.get('harness_head')}`.", '',
           '| Measure | Passed / scheduled |','|---|---|']
    lines += [f"| {k.replace('_',' ')} | {v['passed']}/{v['total']} |" for k,v in counts.items()]
    lines += ['', 'Component tests (repeated smoke/contracts excluded): '+json.dumps(receipt['component_tests'],sort_keys=True),
              '', 'Spend (micro USD): '+json.dumps(m.get('ledger'),sort_keys=True), '',
              'Checks: '+', '.join(c['scope']+':'+c['status'] for c in receipt['checks']), '',
              'Cases: '+', '.join(c['id']+':'+c['status'] for c in receipt['cases']), '',
              'See [machine receipt](receipt.json), [defects](defects.md), and linked logs/artifact hashes for evidence.', '',
              'Reproduce from the recorded application plus harness revision:', '```sh',
              m.get('reproduction','python tests/integration/checkpoint/release.py all --head <application-sha> --out <new-attempt> --media <T9-directory>'),
              '```', '', *('- '+s for s in receipt['limitations']), '',
              'Blocked/failed: '+'; '.join(receipt['problems'] or ['see case statuses'])]
    not_run=[(check['scope'],case) for check in receipt['checks'] for case in check.get('not_run',[])]
    if not_run:
        lines += ['', 'Not run (included in skipped counts):', '']
        lines += [f"- {scope}: `{case['test']}` — {case['reason']}" for scope,case in not_run]
    atomic_text(out/'RECEIPT.md','\n'.join(lines)+'\n')
    defects=['# Owner-routed defects','']
    for check in receipt['checks']:
        if check['status']!='pass': defects.append(f"- {check['scope']} owner: {check['status']}; [{check['scope']} output]({check['log_path']}).")
    defects += ['- P/BS: '+p for p in receipt['problems']]
    defects += [f"- {'docs/evpub' if c['id']=='audit' else 'project-real' if c['id']=='project' else 'RL/ES/BE/SV'}: {c['id']} {c['status']}: {c['reason']}" for c in receipt['cases'] if c['status']!='pass']
    defects.append('- Page qualification: no same-commit qualification supplied; K11/F2 unmet.')
    atomic_text(out/'defects.md','\n'.join(defects)+'\n')
