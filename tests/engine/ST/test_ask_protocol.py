"""Frozen chip transport, including old edit questions and stored replays."""
from copy import deepcopy
from uuid import uuid4

import pytest
from jsonschema import ValidationError

from railway_engine.api.stream.http import validate_request
from railway_engine.api.stream.projection import client_part
from railway_engine.calculations.contracts import validator


def action():
    return dict(kind='ask_patch', stored_ask_ref=dict(ask_id=str(uuid4()), version=1), patch_ref=str(uuid4()))


def chip_request():
    return dict(conversation_id=str(uuid4()), report_id=str(uuid4()), client_request_id=str(uuid4()),
                message=None, selection=[], answer_to=None, action=action())


def option():
    return dict(id='choice', label='Use the held countries', consequence='Recomputes this answer', action=action())


def event(kind, data):
    prefixes={'understood':'ud', 'corrections':'cr', 'assumptions':'as', 'suggestions':'sg', 'question':'q'}
    return dict(seq=1, part_id=prefixes[kind]+':'+str(uuid4()), type='data-'+kind, data=data)


def test_chip_request_and_unchanged_text_and_edit_requests():
    req=chip_request()
    assert validate_request(req)==req
    text={k:v for k,v in req.items() if k!='action'} | {'message':dict(id=str(uuid4()),text='Compare'), 'report_id':None}
    for answer_to in (None, str(uuid4())):
        assert validate_request(text | {'answer_to':answer_to})
        assert validate_request(text | {'answer_to':answer_to,'action':None})


@pytest.mark.parametrize('change', [
    {'message':{'id':str(uuid4()),'text':'forged label'}}, {'selection':[{}]}, {'report_id':None},
    {'answer_to':str(uuid4())}, {'action':None}, {'label':'forged'},
])
def test_chip_cannot_carry_text_edit_or_client_label(change):
    with pytest.raises(ValueError): validate_request(chip_request() | change)


@pytest.mark.parametrize('change', [{'patch':{}}, {'label':'forged'}, {'patch_ref':'bad'}, {'stored_ask_ref':{'ask_id':str(uuid4()),'version':0}}])
def test_action_references_only(change):
    req=chip_request();req['action'].update(change)
    with pytest.raises(ValueError): validate_request(req)


@pytest.mark.parametrize('kind,data', [
    ('understood',dict(stored_ask_ref=action()['stored_ask_ref'],text='Passenger distance',not_applied=[],focus_claim_ids=['change-AT'])),
    ('corrections',dict(items=[dict(id='country',text='Read as Austria',undo=action())])),
    ('assumptions',dict(items=[dict(id='geo',text='Held countries',material=True,alternatives=[option()])])),
    ('suggestions',dict(kind='ask_patch',items=[option()])),
    ('question',dict(kind='ask_patch',question_id=str(uuid4()),text='Which country?',options=[option(),option()],allow_free_text=True,target_widget_id=None)),
])
def test_new_parts_project_nested_references(kind,data):
    original=event(kind,data)
    result=client_part(original)
    assert result['type']==original['type']
    if kind=='understood':
        assert result['data']['storedAskRef']['askId']==data['stored_ask_ref']['ask_id']
        assert result['data']['focusClaimIds']==['change-AT']
    else:
        row=result['data']['options'][0] if kind=='question' else result['data']['items'][0]
        nested=row['undo'] if kind=='corrections' else row['alternatives'][0]['action'] if kind=='assumptions' else row['action']
        assert nested['kind']=='ask_patch' and nested['storedAskRef']['version']==1
        assert nested['patchRef']


def test_legacy_question_and_suggestions_project_unchanged():
    q=dict(question_id=str(uuid4()),text='Which widget?',options=[dict(id='a',label='First',consequence=''),dict(id='b',label='Second',consequence='')],allow_free_text=False,target_widget_id=None)
    assert client_part(event('question',q))['data']['questionId']==q['question_id']
    s=dict(items=[dict(id='s',label='Old suggestion',action='text')])
    assert client_part(event('suggestions',s))['data']==s


def test_options_and_focus_limits():
    q=dict(kind='ask_patch',question_id=str(uuid4()),text='Which?',options=[],allow_free_text=True,target_widget_id=None)
    with pytest.raises(ValidationError): client_part(event('question',q))
    with pytest.raises(ValidationError): client_part(event('suggestions',dict(kind='ask_patch',items=[option()]*4)))
    with pytest.raises(ValidationError): client_part(event('understood',dict(stored_ask_ref=action()['stored_ask_ref'],text='x',not_applied=[],focus_claim_ids=['x']*101)))


def test_empty_merge_patch_is_a_valid_first_question_option():
    validator('schema/ask.schema.json#/$defs/Patch').validate({})


def test_snapshot_retry_metadata_is_required_and_action_stays_snake_case():
    check=validator('schema/stream.schema.json#/$defs/SnapshotUserMessage')
    message=dict(id=str(uuid4()),text='Use the held countries',run_id=str(uuid4()),action=action(),answer_to=None)
    check.validate(message)
    check.validate(message | dict(action=None,answer_to=str(uuid4())))
    for key in ('action','answer_to'):
        with pytest.raises(ValidationError): check.validate({k:v for k,v in message.items() if k!=key})
    with pytest.raises(ValidationError):
        check.validate(message | {'action':{'kind':'ask_patch','storedAskRef':message['action']['stored_ask_ref'],'patchRef':message['action']['patch_ref']}})
