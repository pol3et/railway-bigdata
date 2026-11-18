"""Isolated HTTP failure/replay proof with explicitly injected worker outcomes.

Only the assigned b-fetch stack is stopped/resumed. The private-address refusal
uses the real admission guard; cancellation and worker faults use the real Jobs
API. No network responses, stored captures or published readings are fabricated.
"""
import argparse
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import subprocess
import sys
import time
from uuid import UUID, uuid4

import httpx
from psycopg.types.json import Jsonb

from railway_engine.jobs import Jobs, JobContext
from tests.engine.JS.fetch_fixtures import publish_offer

ROOT=Path(__file__).resolve().parents[3]


def run(out):
    scope=json.loads((out/'system-scope.json').read_text())
    jobs=Jobs('postgresql://rail_migrator@127.0.0.1:55502/railway',backend='thin-ledger')
    origin='http://localhost:3502'
    records=[]
    def stack(action):
        result=subprocess.run([sys.executable,'-m','tests.engine.JS.fetch_system',action,
            '--evidence',str(out),'--images',str(out/'images.json')],cwd=ROOT,
            text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        (out/('failure-'+action+'.txt')).write_text(result.stdout)
        assert result.returncode==0
    def offer_for(name,private=False):
        with jobs.connection() as db:
            who=dict(workspace_id=scope['workspace_id'],user_id=scope['user_id'])
            boot=db.execute('SELECT conv.stream_bootstrap(%s,%s) AS value',
                (Jsonb(who),Jsonb(dict(client_request_id=str(uuid4()),title='Synthetic failure: '+name)))).fetchone()['value']
            request=dict(**boot,client_request_id=str(uuid4()),message=dict(id=str(uuid4()),
                text='Synthetic failure injection for fetch transport.'),selection=[],answer_to=None)
            admitted=db.execute('SELECT conv.stream_admit(%s,%s,%s) AS value',
                (Jsonb(who),Jsonb(request),datetime.now(UTC)+timedelta(seconds=45))).fetchone()['value']
            link=scope['offer']['link_id']
            if private:
                link=str(db.execute("INSERT INTO acq.link_ref(url,host,origin,locator) VALUES ('https://127.0.0.1/refused.pdf','127.0.0.1','registry_candidate','{}') RETURNING link_id").fetchone()['link_id'])
        return boot,publish_offer(jobs,admitted['context'],boot['report_id'],link)
    stack('pause-fetch')
    try:
        with httpx.Client(base_url=origin,timeout=15,trust_env=False,headers={'origin':origin}) as client:
            for name,code in [('private-address','PRIVATE_ADDRESS'),('cancelled','CANCELLED'),
                              ('rights-injected','RIGHTS_REFUSED'),('timeout-injected','TIMEOUT')]:
                boot,offer=offer_for(name,private=name=='private-address')
                payload=dict(conversation_id=boot['conversation_id'],offer_id=offer['offer_id'],request_id=str(uuid4()))
                response=client.post('/api/fetch',json=payload)
                assert response.status_code==(422 if name=='private-address' else 202),response.text
                initial=response.json()['status']
                with jobs.connection() as db:
                    receipt=db.execute('SELECT * FROM acq.fetch_request WHERE request_id=%s',(initial['request_id'],)).fetchone()
                phases=[initial['state']]
                def status():
                    response=client.get('/api/fetch/offers/'+offer['offer_id'],params={'conversation_id':boot['conversation_id']})
                    assert response.status_code==200,response.text
                    return response.json()['status']
                if name=='private-address':assert receipt['root_run_id'] is None
                elif name=='cancelled':
                    jobs.cancel(receipt['root_run_id'],context=JobContext(UUID(scope['workspace_id']),uuid4(),
                        UUID(scope['user_id']),UUID(boot['conversation_id'])))
                else:
                    deadline=time.monotonic()+30
                    while time.monotonic()<deadline:
                        claim=jobs.claim('b-fetch-failure-proof',lanes=['net'],queue_keys=['net','net-express'])
                        if claim is None:
                            time.sleep(.1)
                            continue
                        assert claim.run['root_run_id']==receipt['root_run_id']
                        assert status()['state']=='fetching'
                        phases.append('fetching')
                        retry=jobs.fail(claim,code)
                        if retry is None:break
                    else:raise AssertionError('Bounded failure injection did not terminate')
                final=status();phases.append(final['state'])
                assert final['state']=='failed' and final['terminal'] and final['error_code']==code
                assert final['ask_again'] is None and final['artifact_sha'] is None
                replay=client.post('/api/fetch',json=payload|{'request_id':str(uuid4())})
                assert replay.status_code==202 and replay.json()['duplicate']
                assert replay.json()['status']==final
                with jobs.connection() as db:
                    runs=db.execute('SELECT processor_key,status,error_code,attempt FROM ops.run WHERE root_run_id=%s ORDER BY attempt',
                        (receipt['root_run_id'],)).fetchall()
                    assert db.execute('SELECT count(*) AS n FROM acq.fetch_request WHERE conversation_id=%s',
                        (boot['conversation_id'],)).fetchone()['n']==1
                    assert db.execute('SELECT count(*) AS n FROM ops.model_call WHERE workspace_id=%s',
                        (scope['workspace_id'],)).fetchone()['n']==0
                if name=='timeout-injected':assert len(runs)==3
                records.append(dict(case=name,synthetic_intent=True,worker_error_injected=name.endswith('injected'),
                    report_id=boot['report_id'],phases=phases,status=final,runs=runs,replay_same_receipt=True))
        (out/'smoke-failures.json').write_text(json.dumps(records,indent=2,default=str)+'\n')
        print('PASS: real private-address refusal; queued cancellation; injected rights failure and three-attempt timeout; fetching/failed states; safe messages; replay keeps one receipt; zero model rows.')
    finally:stack('resume-fetch')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence',type=Path,required=True)
    run(parser.parse_args().evidence.resolve())
