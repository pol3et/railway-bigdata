"""Dedicated evaluation admission uses capacity slot zero; no provider is called."""
import asyncio
import json
import time
from threading import Event
from uuid import uuid4

import psycopg
from psycopg.conninfo import make_conninfo
import pytest

from railway_engine.models.gateway import Gateway
from railway_engine.models.ledger import lock_key
from railway_engine.models.settings import Profile,load_settings
from railway_engine.runtime.loop import ports
from tests.engine.TE.conftest import db, ctx  # noqa: F401


@pytest.mark.parametrize('evaluation',[True,False])
def test_ports_admit_concurrency_one_without_changing_interactive_slot_zero(db,ctx,tmp_path,monkeypatch,evaluation):
    """Omitting the evaluation window override rejects eval.case before dispatch."""
    database_url=db.info.dsn
    dsn=make_conninfo(database_url,user='rail_agent_writer')
    qualification=tmp_path/'qualification.json'
    qualification.write_text(json.dumps({}))
    marker=tmp_path/'README.md'
    marker.write_text('Disposable offline model-storage mount')
    for name in ('RAIL_API_DATABASE_URL','RAIL_EVIDENCE_DATABASE_URL','RAIL_WORKSPACE_DATABASE_URL'):
        monkeypatch.setenv(name,dsn)
    monkeypatch.setenv('RAIL_MODEL_SOURCE_ID',str(uuid4()))
    monkeypatch.setenv('RAIL_RAW_ROOT',str(tmp_path))
    monkeypatch.setenv('RAIL_EXTERNAL_DRIVE_MARKER',str(marker))
    monkeypatch.setenv('RAIL_HOSTED_ENV_FILE',str(tmp_path/'unused-owner-key-path'))
    profile=Profile('hosted','openai','gpt-6-luna',None,reasoning_effort='low',capabilities={'concurrency':1})
    monkeypatch.setattr(ports,'resolve_profile',lambda *args,**kwargs:profile)

    class CapacityGateway(Gateway):
        def install_qualification(self,*args,**kwargs):pass  # Offline: no raw model artifacts.
        def complete(self,role,*args,**kwargs):
            setting=self.settings.role(role)
            with self.ledger.capacity(self.profile,setting,self.interactive_window):
                # A second real database session must see provider slot zero held.
                with psycopg.connect(database_url,autocommit=True) as observer:
                    locked=observer.execute('SELECT pg_try_advisory_lock(%s)',(lock_key('model-provider:hosted:0'),)).fetchone()[0]
                    if locked:observer.execute('SELECT pg_advisory_unlock(%s)',(lock_key('model-provider:hosted:0'),))
                return dict(output='offline capacity admitted',slot_zero_held=not locked,
                    interactive_window=self.interactive_window,role=role)
    monkeypatch.setattr(ports,'Gateway',CapacityGateway)
    options=ports.ModelOptions(profile_name='hosted',qualification_path=qualification,
        budget_limits={},request_namespace='offline-window',
        evaluation_settings=load_settings() if evaluation else None,
        role_override='eval.case' if evaluation else None,priority_override='batch' if evaluation else None)
    context=ctx
    async def exercise():
        async with ports.open_ports(context,Event(),time.monotonic()+45,options) as ready:
            return await ready.complete([],[],context,0)
    result=asyncio.run(exercise())
    assert result['output']=='offline capacity admitted'
    assert result['slot_zero_held'] is True
    assert result['interactive_window'] is (not evaluation)
    assert result['role']==('eval.case' if evaluation else 'analyst')
    assert db.execute("SELECT params->>'name',result->>'outcome' FROM ops.admin_action WHERE action='answer_guard' AND target_id=%s",
        (ctx['agent_run_id'],)).fetchall()==[('isolation_prefix','applied')]
    with psycopg.connect(database_url,autocommit=True) as observer:
        assert observer.execute('SELECT pg_try_advisory_lock(%s)',(lock_key('model-provider:hosted:0'),)).fetchone()[0]
        observer.execute('SELECT pg_advisory_unlock(%s)',(lock_key('model-provider:hosted:0'),))
