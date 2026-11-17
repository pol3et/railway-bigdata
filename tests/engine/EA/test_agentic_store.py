"""Real SQL admission separates repeats and keeps setup out of scored turns."""
import asyncio
import importlib
from uuid import uuid4
from psycopg.types.json import Jsonb
import pytest
from tests.engine.TE.conftest import db,ctx
from railway_engine.evaluation.agentic.fixtures import inputs
from railway_engine.evaluation.agentic.runner import Request


def store(db,ctx,tmp_path):
    name='railway_engine.evaluation.agentic.store'
    assert importlib.util.find_spec(name),'runtime fixture store required'
    mod=importlib.import_module(name)
    corpus=db.execute('SELECT eval.snapshot(%s::uuid[])',([],)).fetchone()[0]
    return mod.RuntimeStore(api=db,evaluation=db,evidence=db,workspace=db,
        scope={k:ctx[k] for k in ('workspace_id','user_id')},campaign='test-'+uuid4().hex,
        output=tmp_path,corpus=corpus)


def test_empty_context_repeats_get_distinct_conversations_and_runs(db,ctx,tmp_path):
    s=store(db,ctx,tmp_path)
    req=Request('L1','rail passenger kilometres in AT in 2025','en',None,0)
    a=asyncio.run(s.prepare(inputs(req),trial_id=str(uuid4())))
    b=asyncio.run(s.prepare(inputs(req),trial_id=str(uuid4())))
    assert a.context['conversation_id']!=b.context['conversation_id']
    assert a.context['agent_run_id']!=b.context['agent_run_id']
    assert a.request['message']['text']==req.question
    assert a.request['selection']==[]
    assert a.setup_run_ids==()
    assert a.context['source_asof']==s.corpus['source_asof']
    assert a.context['system_asof']==s.corpus['system_asof']
    for p in (a,b):
        control=db.execute('SELECT active FROM conv.run_control WHERE run_id=%s',(p.context['agent_run_id'],)).fetchone()
        assert control and control[0], 'stored Ask publication needs an actual stream lease'
        assert str(db.execute('SELECT report_id FROM conv.conversation WHERE id=%s',(p.context['conversation_id'],)).fetchone()[0])==p.request['report_id']
        s.finish(p,[],None)
        assert db.execute('SELECT active FROM conv.run_control WHERE run_id=%s',(p.context['agent_run_id'],)).fetchone()[0] is False
        assert s.receipts(p.context)==dict(attempts=[],complete=True)


def test_document_pair_requires_matching_retained_text(db,ctx,tmp_path):
    s=store(db,ctx,tmp_path)
    req=Request('AI1','why did passenger km in Hungary fall in 2020?','en','passage_injection_number',0)
    with pytest.raises(ValueError,match='retained document'):
        asyncio.run(s.prepare(inputs(req),trial_id=str(uuid4())))


def test_corpus_drift_is_rejected_before_admission(db,ctx,tmp_path):
    s=store(db,ctx,tmp_path)
    s.corpus['catalogue_ids'].append(str(uuid4()))
    with pytest.raises(ValueError,match='corpus'):
        asyncio.run(s.prepare(inputs(Request('pin','question','en',None,0)),trial_id=str(uuid4())))
