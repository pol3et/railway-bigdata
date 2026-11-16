from copy import deepcopy
from dataclasses import asdict
import json
import psycopg
import pytest
from psycopg.types.json import Jsonb
from railway_engine.runtime.routing.statistics import ScopeError
from tests.engine.ES.fixtures import *


def pending(db,selected):
    seed,sel=selected;wid=sel['widget_id']
    first=exercise(db,seed,'Index to 2010; show estimates; add EU average',[sel],[
        ('step_rescale',rescale(wid)),('widget_annotate',annotation(wid,kind='status_callout',status='estimated'))])
    assert terminal(first)['status']=='needs_input',first['events']
    qid=next(e['data']['question_id'] for e in first['events'] if e['type']=='data-question')
    return first,qid


def test_durable_checklist_after_reopen(db,selected):
    seed,sel=selected; first,qid=pending(db,selected)
    row=db.execute('SELECT payload FROM conv.widget_edit_task WHERE question_id=%s',(qid,)).fetchone()[0]
    assert [o['state'] for o in row['edit_outcomes'].values()].count('applied')==2
    with psycopg.connect(db.info.dsn,autocommit=True) as reopened:
        result=exercise(reopened,seed,'published_eu',[],[
            ('stats_query',query_args(['EU27_2020'])),('step_append',dict(widget_id=sel['widget_id'],handle='$append',show=True,position='auto'))],answer_to=qid)
        assert terminal(result)['status']=='completed',result['events']
        assert result['ctx']['task_id']==first['ctx']['task_id']
        assert result['ports'].manifest_handle!=first['ports'].manifest_handle
        assert head(reopened,seed,sel['widget_id'])['spec']['version']==4
        assert [n for n,_ in result['dispatched']]==['stats_query','step_append']

@pytest.mark.parametrize('tamper',['legacy','format','extra','operation','ledger','base','label'])
def test_tampered_saved_scope_refuses_no_replay(db,selected,tamper):
    seed,sel=selected;first,qid=pending(db,selected)
    row=db.execute('SELECT payload FROM conv.widget_edit_task WHERE question_id=%s',(qid,)).fetchone()[0]
    if tamper=='legacy': row.pop('edit_scope');row.pop('edit_outcomes')
    if tamper=='format': row['edit_scope']['schema_version']=99
    if tamper=='extra': row['edit_scope']['untrusted']='extra'
    if tamper=='operation': row['edit_scope']['operations'][0]['extra']='unknown'
    if tamper=='ledger': row['edit_outcomes']={}
    if tamper=='base': row['edit_scope']['operations'][0]['base_period']='2011'
    if tamper=='label': row['edit_scope']['operations'][0]['label']='False saved fact'
    # Corruption fixture, not an application write surface.
    db.execute('UPDATE conv.widget_edit_task SET payload=%s WHERE question_id=%s',(Jsonb(row),qid))
    result=exercise(db,seed,'published_eu',[],[],answer_to=qid)
    assert terminal(result)['finish_reason']=='EDIT_SCOPE_UNAVAILABLE',result['events']
    assert not result['dispatched']
    assert head(db,seed,sel['widget_id'])['spec']['version']==3


def test_duplicate_choice_and_intervening_control(db,selected):
    seed,sel=selected;first,qid=pending(db,selected)
    wid=sel['widget_id']
    ctx=first['ctx']|dict(origin='control',agent_run_id=None,task_id=None,turn_id=None,tool_call_id=None,base_version=3,idempotency_key='intervening')
    changed=WidgetVersions(db).control(ctx,wid,kind='base_period',preset=None,base_period='2011')
    assert changed['ok'],changed
    result=exercise(db,seed,'published_eu',[],[],answer_to=qid)
    assert terminal(result)['finish_reason']=='STALE_VERSION'
    assert head(db,seed,wid)['spec']['version']==4
    with pytest.raises(psycopg.Error): exercise(db,seed,'published_eu',[],[],answer_to=qid)
