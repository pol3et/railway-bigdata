import asyncio
import importlib.util
import time
import os
from datetime import UTC, datetime, timedelta

from railway_engine.calculations.contracts import validator


def test_full_sequence_checked_answer_and_widget(db,ctx):
    assert importlib.util.find_spec("railway_engine.runtime.loop.service"), "Turn loop missing"
    from .support import exercise
    events=asyncio.run(exercise(db,ctx))
    assert [e["seq"] for e in events]==list(range(1,len(events)+1))
    for event in events:
        validator("schema/stream.schema.json").validate(event)
    assert events[-1]["type"]=="data-run" and events[-1]["data"]["status"]=="completed",events[-1]
    assert len([e for e in events if e["type"]=="data-widget"])==3
    answer=next(e["data"] for e in events if e["type"]=="data-answer")
    assert any("was 57 MIO_PKM" in c["text"] for c in answer["claims"])
    assert any("was 1718 MIO_PKM" in c["text"] for c in answer["claims"])
    assert next(i for i,e in enumerate(events) if e["type"]=="data-source") < next(i for i,e in enumerate(events) if e["type"]=="data-widget")


def test_missing_endpoint_refuses_and_poison_never_streams(db,ctx):
    assert importlib.util.find_spec("railway_engine.runtime.loop.service"), "Turn loop missing"
    from .support import exercise
    events=asyncio.run(exercise(db,ctx,missing=True))
    assert events[-1]["data"]["finish_reason"]=="PARTIAL_COVERAGE"
    assert any(e["type"]=="data-widget" for e in events)
    answer=next(e["data"] for e in events if e["type"]=="data-answer")
    assert answer["status"]=="partial"
    assert not any(c['relation']=='derived' for c in answer['claims'])
    assert all(c['relation']=='observed' for c in answer['claims'])
    suppressed=[row for row in answer['coverage'] if row.get('gap',{}).get('geo')=='HU'
                and row['gap']['missing_reason']=='suppressed']
    # Native gaps and an uncomputable derived change retain separate measures.
    assert len(suppressed)==2
    assert {row['gap']['metric_label'] for row in suppressed}=={'Rail passenger-kilometres','change in Rail passenger-kilometres'}
    assert all('Hungary' in row['scope'] and 'withheld (suppressed)' in row['detail'] for row in suppressed)
    assert any(cell['period']=='2023' and cell['missing_reason']=='suppressed'
               for cell in suppressed[0]['gap']['cells'])


def test_cancel_before_admission_makes_no_model_call(db,ctx):
    assert importlib.util.find_spec("railway_engine.runtime.loop.service"), "Turn loop missing"
    from .support import exercise
    events=asyncio.run(exercise(db,ctx,cancelled=True))
    assert events[-1]["data"]["status"]=="cancelled"
    assert not any(e["type"]=="data-widget" for e in events)


def test_poisoned_final_is_replaced_by_local_partial(db,ctx):
    assert importlib.util.find_spec("railway_engine.runtime.loop.service"), "Turn loop missing"
    from .support import exercise
    events=asyncio.run(exercise(db,ctx,poison=True))
    assert events[-1]["data"]["status"]=="refused"
    assert not any(e['type']=='data-widget' for e in events)
    assert not any("999999" in str(e) for e in events)


def test_public_port_has_terminal_on_configuration_failure(ctx,monkeypatch):
    from railway_engine.runtime.loop import run_turn
    from railway_engine.runtime.loop.host import request
    monkeypatch.delenv('RAIL_API_DATABASE_URL',raising=False)
    message=request(ctx,'Compare annual rail passenger kilometres in Austria from 2010 to 2014','configuration-probe')
    async def execute():
        return [e async for e in run_turn(ctx['workspace_id'],ctx['conversation_id'],message,context=ctx,cancel=asyncio.Event(),deadline=time.monotonic()+45)]
    events=asyncio.run(execute())
    assert [e['type'] for e in events]==['data-answer','data-progress','data-run']
    assert events[-1]['data']['status']=='failed'
    assert events[0]['data']['limitation']['reason']=='service_unavailable'
    assert events[0]['data']['limitation']['code']=='CONFIGURATION_MISSING'
    assert events[0]['data']['claims']==[]
    assert events[-1]['data']['finish_reason']=='CONFIGURATION_MISSING'
    assert 'analysis model is unavailable' in events[1]['data']['label']
    for event in events:validator('schema/stream.schema.json').validate(event)


def test_unknown_model_usage_stops_without_tools_or_another_call(db,ctx):
    from .support import exercise
    events=asyncio.run(exercise(db,ctx,unknown_usage=True))
    terminal=events[-1]['data']
    assert terminal['status']=='failed' and terminal['finish_reason']=='USAGE_UNKNOWN'
    assert terminal['spend_micros'] is None and terminal['budget']=='reserved'
    assert not any(e['type']=='data-widget' for e in events)
