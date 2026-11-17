import json
from pathlib import Path
import pytest
from jsonschema import ValidationError

from railway_engine.calculations.contracts import validator
from railway_engine.ask.compile import compile_ask
from .fixtures import ask, snapshot, Q1

ROOT = Path(__file__).resolve().parents[3]


def observation():
    return dict(schema_version='agentic-observation/1', agent_run_id='00000000-0000-4000-8000-000000000001',
        pins={name: None for name in ('code', 'contracts', 'catalogue', 'rules', 'snapshot')},
        skill_id=None, ask=None, pipeline=None, compile_attempts=[], events=[], entities=[], cells=[], checks=[],
        not_applied=[], model_calls=[], tool_calls=[], wall_ms=0, terminal_reason='cancelled', complete=False,
        phases=[], heard=[], lookups=[], corrections=[], assumptions=[])


def test_turn_schema_preserves_unknowns_and_actual_pipeline():
    assert (ROOT / 'contracts/schema/agentic-observation.schema.json').is_file()
    check = validator('schema/agentic-observation.schema.json')
    record = observation()
    check.validate(record)
    pipeline = json.loads(json.dumps(compile_ask(ask(), snapshot(), question=Q1).to_dict()))
    record.update(skill_id='statistics', ask=ask(), pipeline=pipeline, terminal_reason='answered', complete=True,
                  corrections=pipeline['corrections'], assumptions=pipeline['assumptions'])
    record['phases'] = [dict(phase='plan', attempt=1, tool_name='submit_plan', model_attempt_id=None,
        lookup_sha256='0' * 64, snapshot_sha256=None, pipeline_sha256=None, rule_digest='1' * 64,
        accepted=False, violation_codes=['P-ID-1'], elapsed_ms=12, cost_micro_usd=None)]
    record['checks'] = [dict(id='number_without_lineage', passed=None, evidence_refs=[])]
    check.validate(record)
    for damage in ('extra', 'missing', 'number', 'bad_uuid', 'negative_cost'):
        bad = json.loads(json.dumps(record))
        if damage == 'extra': bad['labels'] = {'expected': True}
        if damage == 'missing': del bad['complete']
        if damage == 'number': bad['cells'] = [dict(key='cell', value=123, unit='THS_PAS', period='2010', input_refs=[], operation=None, empty_reason=None)]
        if damage == 'bad_uuid': bad['agent_run_id'] = 'forged'
        if damage == 'negative_cost': bad['phases'][0]['cost_micro_usd'] = -1
        with pytest.raises(ValidationError): check.validate(bad)


def test_turn_schema_objects_are_closed():
    path = ROOT / 'contracts/schema/agentic-observation.schema.json'
    assert path.is_file()
    def walk(node):
        if isinstance(node, dict):
            if node.get('type') == 'object': assert node.get('additionalProperties') is False
            for value in node.values(): walk(value)
        elif isinstance(node, list):
            for value in node: walk(value)
    walk(json.loads(path.read_text()))


def test_turn_schema_retains_frozen_undo_recovery_and_rule_facts():
    check = validator('schema/agentic-observation.schema.json')
    record = observation()
    pipeline = json.loads(json.dumps(compile_ask(ask(), snapshot(), question=Q1).to_dict()))
    recovery = [dict(id=str(i), label='Show a published period', patch={'period': {'from': str(2010+i)}},
                     safe=False, generator='undo_recovery', pipeline_sha256=str(i) * 64) for i in (1, 2)]
    correction = dict(heard='Hungaria', id='HU', label='Hungary', text='Read Hungaria as Hungary.',
                      undo={'geos': []}, validation='needs_question', recovery_options=recovery)
    pipeline['corrections'] = [correction]
    pipeline['skill_sha256'] = 'f' * 64
    pipeline['violations'] = [dict(rule='P-END-1', severity='block', path='/steps/0', message='Endpoint missing',
        user_sentence='Choose a published endpoint.', detail='Missing input', repairs=[], caveat=None,
        facts=dict(source_id='source', sources=['source'], geo='HU', period='2010', published=False,
                   zero=False, partial=True, reason=None), fix_options=[])]
    record.update(pipeline=pipeline, corrections=[correction])
    check.validate(record)
    for damage in ('one_choice', 'no_validation', 'extra_fact'):
        bad = json.loads(json.dumps(record))
        if damage == 'one_choice': bad['corrections'][0]['recovery_options'].pop()
        if damage == 'no_validation': del bad['corrections'][0]['validation']
        if damage == 'extra_fact': bad['pipeline']['violations'][0]['facts']['fabricated'] = True
        with pytest.raises(ValidationError): check.validate(bad)
