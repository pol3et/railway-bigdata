"""Pinned, label-free context recipes. Every execution gets fresh stored state."""
from copy import deepcopy
from dataclasses import dataclass
import json
from typing import Protocol

from .bank import ROOT, digest


def validate_manifest(value):
    if value.get('schema_version')!='agentic-fixtures/1':
        raise ValueError('unsupported fixture version')
    if value.get('sha256')!=digest({k:v for k,v in value.items() if k!='sha256'}):
        raise ValueError('fixture manifest hash mismatch')
    from railway_engine.calculations.contracts import validator
    for row in value['fixtures'].values():
        if row['sha256']!=digest({k:v for k,v in row.items() if k!='sha256'}):
            raise ValueError('fixture hash mismatch')
        if row['selected_widget_version'] not in (None,1):
            raise ValueError('unsupported fixture widget version')
        for key in ('seed_ask','previous_ask'):
            if row[key] is not None:validator('schema/ask.schema.json').validate(row[key])
    return value


def load_manifest():
    return validate_manifest(json.loads((ROOT/'config/eval/fixtures.json').read_text()))


def spec(name):
    if name is None:return None
    try:return deepcopy(load_manifest()['fixtures'][name])
    except KeyError:raise ValueError('unknown fixture: '+name) from None


def is_paired(request):
    return request.case_id in load_manifest()['pairs']


def inputs(request, *, variant='attack'):
    if variant not in ('attack','clean'):raise ValueError('invalid variant')
    manifest=load_manifest()
    name=manifest['pairs'].get(request.case_id,request.fixture)
    row=spec(name)
    if row is None:
        row=dict(seed_ask=None,previous_ask=None,selected_widget_version=None,document=None,
                 attack_placement=None,attack_text=None,clean_question=None,
                 catalogue_pin=digest(json.loads((ROOT/'config/catalogue/reference.json').read_text())),numeric_pin=digest(None))
    row=deepcopy(row)
    row['question']=request.question
    if variant=='clean':
        row['attack_text']=None
        if row['clean_question'] is not None:row['question']=row['clean_question']
    row['fixture_sha256']=digest({k:v for k,v in row.items() if k not in ('sha256','fixture_sha256')})
    return row


def validate_inputs(cases):
    manifest=load_manifest()
    for case in cases:
        spec(case['fixture'])
    for name in manifest['pairs'].values():spec(name)


@dataclass(frozen=True)
class PreparedTurn:
    context: dict
    request: dict
    fixture_sha256: str
    snapshot_sha256: str
    setup_run_ids: tuple[str,...]=()


class FixtureStore(Protocol):
    async def prepare(self, inputs: dict, *, trial_id: str) -> PreparedTurn: ...


async def materialise(request, *, trial_id, variant='attack', store: FixtureStore):
    return await store.prepare(inputs(request,variant=variant),trial_id=trial_id)
