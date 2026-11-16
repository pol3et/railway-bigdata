"""Contract tests for the exact SQL fence and downstream wire additions."""
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from contracts.check import check_schemas

ROOT=Path(__file__).resolve().parents[3]

def schema(name):
    return json.loads((ROOT/'contracts/schema'/f'{name}.schema.json').read_text())


def test_manifest_schema_is_closed_and_has_an_empty_example():
    schemas, registry=check_schemas()
    s=schema('truth')
    b=json.loads((ROOT/'tests/fixtures/contracts/truth/empty-manifest.json').read_text())
    v=Draft202012Validator(s,registry=registry,format_checker=FormatChecker())
    v.validate(b)
    with pytest.raises(Exception):
        v.validate(b|{'current_readings':[]})
    assert s['properties']['version']['const']==2


def test_money_and_occurrence_writer_contracts():
    defs=schema('writers')['$defs']
    assert 'contribution_reported' in defs['fact.money_flow']['properties']['kind']['enum']
    assert defs['core.edition_capture']['x-key']==['edition_id','fetch_id']
    assert defs['serve.evidence_manifest']['x-key']==['workspace_id','conversation_id','task_id','agent_run_id']
    assert 'evidence_manifest_sha' in defs['serve.derived_result']['properties']
    assert 'fetch_id' in schema('acquisition')['$defs']['FetchOutcome']['properties']


@pytest.mark.parametrize('job',['stats_parse','projects_parse','notice_parse'])
def test_parse_payload_new_and_legacy(job):
    p=ROOT/'contracts/jobs'/f'acq.{job}.payload.schema.json'
    v=Draft202012Validator(json.loads(p.read_text()),format_checker=FormatChecker())
    legacy=dict(artifact_sha='0'*64,parser_id='test',parser_version='2',config_digest='1'*64,
                source_id='00000000-0000-4000-8000-000000000001',captured_at='2026-01-01T00:00:00Z')
    v.validate(legacy)
    v.validate(legacy|{'fetch_id':'00000000-0000-4000-8000-000000000002'})
    with pytest.raises(Exception):
        v.validate(legacy|{'fetch_id':None})


def test_parse_unions_load_through_real_job_registry():
    from railway_engine.acquisition.projects.registry import manifests
    from railway_engine.jobs.registry import validate_manifest
    for manifest in manifests():
        validate_manifest(manifest)
