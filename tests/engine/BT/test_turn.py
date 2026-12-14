import asyncio
import json
import time
from uuid import uuid4
import pytest
from tests.engine.RL.support import LocalPorts, Scripted
from railway_engine.runtime.loop.service import Loop
from .fixtures import QUESTION


async def turn(db, ctx, question=QUESTION, model=None, port_type=LocalPorts):
    model = model or Scripted()
    cancel = asyncio.Event(); deadline = time.monotonic() + 60
    ports = port_type(db, db, db, model, evidence_url="", workspace_url="", cancel=cancel, deadline=deadline)
    from tests.engine.RL.routing_support import routed_ports
    routed_ports(ports, 'statistics')
    from railway_engine.api.stream.store import Store
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Scoped numeric proof'))
    request=boot|dict(client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text=question),selection=[],answer_to=None)
    ctx.update(stream.admit(request)['context'])
    ports.observations=[]
    ports.observation_sink.callback=ports.observations.append
    events=[e async for e in Loop(ports).run(ctx['workspace_id'],ctx['conversation_id'],request,context=ctx,cancel=cancel,deadline=deadline)]
    ports.context=ctx
    return events, ports


class FullSpan(Scripted):
    def __init__(self,**kwargs):
        super().__init__(**kwargs)
        self.value['period']['to']='2023'
        self.value['period']['origin']={'heard':'2010 to 2023'}
        self.value['steps'][0]['to']='2023'


def test_shorter_transcript_refuses_before_any_chart(db, ctx):
    events, ports = asyncio.run(turn(db, ctx))
    assert events[-1]["data"]["finish_reason"] == "NO_PROGRESS:P-ENT-1"
    assert not any(e["type"] == "data-widget" for e in events)
    assert db.execute("SELECT count(*) FROM serve.widget_version").fetchone()[0] == 0


def test_no_endpoints_local_partial_without_extra_generation(db, ctx):
    model = FullSpan(missing=True)
    events, ports = asyncio.run(turn(db, ctx, question=QUESTION.replace(" and Austria", ""), model=model))
    assert events[-1]["data"]["status"] == "partial", events[-1]
    assert events[-1]["data"]["finish_reason"] == "PARTIAL_COVERAGE"
    answer = next(e["data"] for e in events if e["type"] == "data-answer")
    assert answer["status"] == "partial" and answer["reason"] is None and not any(c['relation']=='derived' for c in answer['claims'])
    assert len(answer["widget_refs"]) == 3 and model.calls == 2
    assert all(year in json.dumps(answer,ensure_ascii=False) for year in ('2015','2023'))
    widget = next(e["data"] for e in events if e["type"] == "data-widget")
    assert len(next(iter(widget["render_tables"].values()))) == 14
    calls = db.execute("SELECT seq,tool_name,args FROM conv.tool_call WHERE agent_run_id=%s ORDER BY seq", (ctx["agent_run_id"],)).fetchall()
    assert calls[0][1]=='route_decision'
    assert calls[1][1]=='catalogue_search' and calls[2][1]=='submit_plan'
    assert ports.observations[0]['ask']['period']['to']=='2023'


def test_mixed_country_results_keep_success_and_force_partial(db, ctx):
    events, _ = asyncio.run(turn(db, ctx, model=FullSpan()))
    assert events[-1]["data"]["finish_reason"] == "PARTIAL_COVERAGE"
    answer = next(e["data"] for e in events if e["type"] == "data-answer")
    assert answer["status"] == "partial" and answer["reason"] is None
    derived=[c for c in answer['claims'] if c['relation']=='derived']
    assert len(derived)==1 and derived[0]['text'].startswith('Austria:')
    assert '4172 MIO_PKM' in derived[0]['text']
    assert all(year in json.dumps(answer,ensure_ascii=False) for year in ('2015','2023'))


def test_clean_scope_audit_and_model_note(db, ctx):
    class Inspect(Scripted):
        def complete(self, role, messages, *args, **kw):
            assert any('lookup_sha256' in str(m.get('content')) for m in messages if m['role']=='system')
            return super().complete(role, messages, *args, **kw)
    events, _ = asyncio.run(turn(db, ctx, QUESTION.replace("2023", "2014"), Inspect()))
    assert events[-1]["data"]["status"] == "completed", events[-1]


def test_unresolved_never_generates(db, ctx):
    model = Scripted()
    events, _ = asyncio.run(turn(db, ctx, "Compare passenger traffic HU, AT and Atlantis 2010–2023", model))
    assert 1<=model.calls<=6 and events[-1]['data']['finish_reason']=='NO_PROGRESS:P-ENT-1, P-ENT-1, P-ENT-1, P-ENT-1'
    assert not any(e['type']=='data-widget' for e in events)


@pytest.mark.parametrize("field", ["source", "version", "title"])
def test_malformed_chart_response_not_displayed(db, ctx, field):
    class Broken(LocalPorts):
        async def widget(self, ctx, **kwargs):
            result = await super().widget(ctx, **kwargs)
            if field == "source": result["spec"]["sources"][0]["handle"] = "foreign"
            if field == "version": result["version"]["version"] += 1
            if field == "title": result["spec"]["title"] = "Wrong countries and dates"
            return result
    events, _ = asyncio.run(turn(db, ctx, QUESTION.replace("2023", "2014"), port_type=Broken))
    expected = {'source': 'CHECK_FAILED:widget_receipt:identity_mismatch',
                'version': 'CHECK_FAILED:widget_receipt:identity_mismatch',
                'title': 'CHECK_FAILED:widget_title:source_mismatch'}
    assert events[-1]["data"]["finish_reason"] == expected[field]
    assert not any(e["type"] == "data-widget" for e in events)


def test_second_source_clears_previous_analysis(db, ctx):
    class Reselect(Scripted):
        def complete(self, role, messages, *a, **kw):
            history=[json.loads(m["content"]) for m in messages if m["role"] == "tool"]
            if len(history)==1:
                from .fixtures import query_args
                return dict(tool_call=dict(name='stats_query',arguments=query_args(),call_id='foreign-reselect'),cost={'settled':0})
            return super().complete(role,messages,*a,**kw)
    events, _ = asyncio.run(turn(db,ctx,QUESTION.replace("2023","2014"),Reselect()))
    assert events[-1]["data"]["finish_reason"] == "INVALID_MODEL_OUTPUT"
    assert db.execute("SELECT count(*) FROM serve.widget_version").fetchone()[0] == 0


def test_native_quarter_grid_and_exact_change(db, ctx):
    class Quarters(Scripted):
        def __init__(self):
            super().__init__()
            self.value['geos']=[{'id':g,'from':{'heard':g}} for g in ('HU','AT')]
            self.value['measures'][0]['from']={'heard':'rail passenger kilometres'}
            self.value['frequency']={'value':'Q','origin':{'heard':'quarterly'}}
            self.value['period']={'from':'2010-Q1','to':'2011-Q4','origin':{'heard':'2010-Q1 to 2011-Q4'}}
            self.value['steps']=[{'op':'change.diff','from':'2010-Q1','to':'2011-Q4','by':'geo'}]
    question="Compare quarterly rail passenger kilometres HU and AT 2010-Q1 to 2011-Q4"
    events, _=asyncio.run(turn(db,ctx,question,Quarters()))
    assert events[-1]["data"]["status"] == "partial",events[-1]
    widget=next(e["data"] for e in events if e["type"]=="data-widget")
    assert len(widget["render_tables"]["main"])==16
    answer=next(e["data"] for e in events if e["type"]=="data-answer")
    assert any("was 195 MIO_PKM" in c["text"] for c in answer["claims"])
    assert len([c for c in answer['claims'] if c['relation']=='derived'])==1
    assert any(row["scope"].endswith(" · Austria") and row['gap']['geo'] == 'AT'
               and "suppressed" in row["detail"] for row in answer["coverage"])
