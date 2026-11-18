import asyncio
import time
from pathlib import Path

import psycopg
import pytest

from railway_engine.runtime.loop.service import Loop
from railway_engine.runtime.loop.ports import Ports
from railway_engine.api.stream.store import Store
from tests.engine.BE.live_fixture import publish_catalogue, saved_widget, request


@pytest.mark.parametrize('stale', [False,True])
def test_selected_source_followup_has_only_the_route_model_call(live_database_url,tmp_path,stale):
    class NoModel:
        def complete(self,*args,**kwargs):
            raise AssertionError('Source metadata must not invoke a provider')
    with psycopg.connect(live_database_url,autocommit=True) as db:
        publish_catalogue(db,tmp_path)
        seed,selected=saved_widget(db)
        req=request(seed,'What sources support this comparison?',selection=[selected])
        context=Store(live_database_url,live_database_url,seed['workspace_id'],seed['user_id']).admit(req)['context']
        if stale:selected['render_hash']='0'*64
        before=db.execute('SELECT count(*) FROM serve.widget_version').fetchone()[0]
        async def exercise():
            cancel=asyncio.Event();deadline=time.monotonic()+45
            ports=Ports(db,db,db,NoModel(),evidence_url='',workspace_url='',cancel=cancel,deadline=deadline)
            from tests.engine.RL.routing_support import routed_ports
            routed_ports(ports,'source-inspect')
            events=[e async for e in Loop(ports).run(context['workspace_id'],context['conversation_id'],req,context=context,cancel=cancel,deadline=deadline)]
            assert len(ports.route_calls)==int(not stale)
            return events
        events=asyncio.run(exercise())
        assert events[-1]['data']['status']==('failed' if stale else 'completed'),events
        if stale:assert events[-1]['data']['finish_reason']=='STALE_VERSION'
        if not stale:
            answer=next(e['data'] for e in events if e['type']=='data-answer')
            assert not answer['claims']
            sources=[e['data'] for e in events if e['type']=='data-source']
            assert sources and all(s['publisher_url'].startswith('https://') for s in sources)
            assert any('Eurostat' in line for line in answer['limitations'])
        assert db.execute('SELECT count(*) FROM serve.widget_version').fetchone()[0]==before
