"""Draft bank, immutable issuance and identity/hash-bound manual return intake."""
from copy import deepcopy
import json
from pathlib import Path

from labelling.build_pages import canonical_hash as digest, validate

ROOT = Path(__file__).resolve().parents[4]
DEFAULT_BANK = ROOT / 'config/eval/question-bank.jsonl'


def validate_bank(cases):
    if not cases or len({c['id'] for c in cases}) != len(cases):
        raise ValueError('nonempty bank with unique case ids required')
    for case in cases:
        validate('agentic-case', case)
        p = case['provenance']
        if p['label'] == 'human-confirmed' and (p['synthetic'] or not all(
                p[k] for k in ('reviewer', 'confirmed_at', 'return_sha256'))):
            raise ValueError('human label requires real return provenance')
    return cases


def load_bank(path=DEFAULT_BANK):
    return validate_bank([json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()])


def save_bank(cases, path):
    validate_bank(cases)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(''.join(json.dumps(c, ensure_ascii=False, sort_keys=True) + '\n' for c in cases))


def issue(cases, *, assignee, synthetic=False):
    validate_bank(cases)
    bundle = dict(schema_version='agentic-label-bundle/1', assignee=assignee,
                  synthetic=synthetic, bank_sha256=digest(cases), cases=deepcopy(cases),
                  case_hashes={c['id']: digest(c) for c in cases})
    bundle['bundle_sha256'] = digest(bundle)
    verify_bundle(bundle)
    return bundle


def verify_bundle(bundle):
    validate('agentic-label-bundle', bundle)
    validate_bank(bundle['cases'])
    if (bundle['bundle_sha256'] != digest({k: v for k, v in bundle.items() if k != 'bundle_sha256'})
            or bundle['bank_sha256'] != digest(bundle['cases'])
            or bundle['case_hashes'] != {c['id']: digest(c) for c in bundle['cases']}):
        raise ValueError('bundle or case hash mismatch')


def import_return(cases, bundle, returned):
    """Offline identity is an issued assignee string, not cryptographic authentication.

    The caller must obtain the return from that person. Synthetic issuances are
    irreversible: even a confirmed synthetic return can only retain draft labels.
    """
    verify_bundle(bundle)
    validate('agentic-label-return', returned)
    if digest(validate_bank(cases)) != bundle['bank_sha256']:
        raise ValueError('bank hash differs from issuance')
    for key in ('bundle_sha256', 'assignee', 'synthetic'):
        if returned[key] != bundle[key]:
            raise ValueError(f'{key} identity mismatch')
    result = deepcopy(cases)
    index = {c['id']: c for c in result}
    seen = set()
    for label in returned['labels']:
        cid = label['case_id']
        if cid in seen or cid not in index:
            raise ValueError('unknown or duplicate returned case')
        seen.add(cid)
        if label['input_sha256'] != bundle['case_hashes'][cid]:
            raise ValueError('case input hash mismatch')
        case = index[cid]
        if label['decision'] == 'unsure' and not label['note'].strip():
            raise ValueError('unsure requires a note')
        if label['decision'] == 'confirmed' and any(label[k] != case[k] for k in ('expected', 'must_not')):
            raise ValueError('changed proposal requires corrected decision')
        if label['decision'] != 'unsure':
            case.update(expected=label['expected'], must_not=label['must_not'])
        human = label['decision'] != 'unsure' and not bundle['synthetic']
        case['provenance'] = dict(label='human-confirmed' if human else 'draft',
            reviewer=returned['assignee'], confirmed_at=returned['exported_at'] if human else None,
            return_sha256=digest(returned), synthetic=bundle['synthetic'], note=label['note'])
    return validate_bank(result)
