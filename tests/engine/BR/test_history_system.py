"""Headless course-data flow: publish, remove, restore and reopen exact content."""
import asyncio
from uuid import uuid4

from fastapi.testclient import TestClient

from railway_engine.api.evidence.reports import ReportService
from railway_engine.api.stream.http import create_app
from railway_engine.calculations.contracts import validator
from tests.engine.ST.test_recovery import fixtures, setup
from tests.engine.RL.support import exercise

db=fixtures.db


def test_scripted_answer_remove_restore_and_reopen(db):
    store,boot,admission=setup(db)
    events=asyncio.run(exercise(db,admission['context'],request=admission['request']))
    assert events[-1]['data']['status']=='completed'
    for event in events[:-1]: store.append(admission['context'],event)
    store.finish(admission['context'],events[-1])
    rid=boot['report_id']; before=store.snapshot(rid); service=ReportService(store)
    history=service.versions(rid)
    assert history['head']>=1 and all(v['reason']=='assistant_edit' for v in history['items'])
    assert before['widgets'] and len(before['layout'])==len(before['widgets'])
    client=TestClient(create_app(store,origin='http://testserver'))
    headers={'origin':'http://testserver'}
    wid=before['widgets'][0]['widget_id']
    removed=client.post(f'/api/reports/{rid}/items/{wid}/remove',headers=headers,json=dict(expected_head=history['head'],client_request_id=str(uuid4())))
    assert removed.status_code==200
    assert wid not in [w['widget_id'] for w in removed.json()['widgets']]
    validator('schema/report-history.schema.json#/$defs/Snapshot').validate(removed.json())
    restore=dict(expected_head=removed.json()['report_version'],client_request_id=str(uuid4()),to_version=history['head'],mode='undo')
    response=client.post(f'/api/reports/{rid}/restore',headers=headers,json=restore)
    assert response.status_code==200
    restored=response.json()
    validator('schema/report-history.schema.json#/$defs/Snapshot').validate(restored)
    assert restored['layout']==before['layout'] and restored['widgets']==before['widgets']
    assert restored['parts']==before['parts'] and restored['user_messages']==before['user_messages']
    assert client.post(f'/api/reports/{rid}/restore',headers=headers,json=restore).json()==restored
    reopened=client.get(f'/api/reports/{rid}').json()
    assert reopened['widgets']==before['widgets'] and reopened['layout']==before['layout']
