import asyncio
import json
import logging

import pytest

from railway_engine.calculations.contracts import validator
from railway_engine.runtime.loop.statistics_turn import run_statistics
from .test_request_admission import CONTEXT, FIXTURE, live_planning, recording_gateway


@pytest.mark.parametrize('failure', ['capacity', 'provider'])
def test_safe_model_cause_reaches_trace_and_terminal(recording_gateway, caplog, failure):
    gateway, requests, operations = recording_gateway
    if failure == 'capacity':
        gateway.profile.capabilities['input_token_upper_bound'] = 1
        expected = dict(exception_class='ModelUnavailable', message='Request exceeds conservative input capacity')
    else:
        def provider(*args, **kwargs):
            raise RuntimeError('provider body https://secret.invalid/?key=sk-private Authorization: Bearer private')
        gateway.transport = provider
        expected = dict(exception_class='RuntimeError', message='Model admission or generation failed; details withheld.')
    _, raw, turn, observation = live_planning(gateway)
    fixture = json.loads(FIXTURE.read_text())
    records = []
    raw.observe = records.append
    caplog.set_level(logging.DEBUG, logger='railway_engine')
    async def run():
        return [e async for e in run_statistics(raw,
            dict(message={'text': fixture['question']}, selection=[], report_id=None), CONTEXT,
            turn=turn, skill_run=raw.skill_run, route_lookups=fixture['route_lookups'])]
    events = asyncio.run(run())
    assert events[-1]['data']['finish_reason'] == 'MODEL_UNAVAILABLE'
    assert events[-1]['data']['failure_detail'] == expected
    assert records[0]['events'][-1] == events[-1]
    assert any(c['id']=='model_call' and expected['message'] in c['reason'] for c in records[0]['checks'])
    validator('schema/agentic-observation.schema.json').validate(records[0])
    for event in events: validator('schema/stream.schema.json').validate(event)
    assert expected['exception_class'] in caplog.text and expected['message'] in caplog.text
    assert 'gateway.py' in caplog.text and 'complete' in caplog.text
    for secret in ('secret.invalid', 'sk-private', 'Authorization', 'Bearer private', 'provider body'):
        assert secret not in caplog.text + json.dumps(events) + json.dumps(records)
    if failure == 'capacity': assert not requests and 'reserve' not in operations
