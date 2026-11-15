"""Explicit J registry adapters; deployment attaches the protected suite and host."""
import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
from railway_engine.jobs.runner import LeaseLost
from railway_engine.review import ROOT,digest
from .runner import run_suite

def processor_manifests():
    manifests=json.loads(Path(__file__).with_name('processors.json').read_text())
    for m in manifests:
        m['backoff']={'base_s':m['backoff']['initial_s'],'cap_s':m['backoff']['maximum_s']}
        m['test_ref']={'duplicate':m['test_ref']['duplicate_effect'],'killed':m['test_ref']['killed_at_publication']}
        for key in ('payload_schema','result_schema'):
            m[key]=json.loads((ROOT/'contracts/jobs'/m[key].rsplit('/',1)[-1]).read_text())
    return manifests

class IdentityPayload(dict):
    """Host identities for J's key, preserving C's closed public payload."""
    def __init__(self,payload,*,model_id,prompt_version):
        super().__init__(payload)
        self.identity=dict(role_label='evaluation',prompt_version=prompt_version,model_id=model_id,input_digest=digest(payload))
    def __missing__(self,key):return self.identity[key]

def execute_job(ctx,payload):
    # A killed job is never automatically retried. A succeeded duplicate reads its receipt.
    with ctx.jobs.connection() as db:
        prior=db.execute('SELECT status,result FROM ops.run WHERE id=%s AND workspace_id=%s',(ctx.claim.run['id'],ctx.request.workspace_id)).fetchone()
        if prior and prior['status']=='succeeded':return prior['result']
    if not ctx.jobs.heartbeat(ctx.claim):raise LeaseLost('evaluation lease lost before execution')
    suite=deepcopy(getattr(ctx,'evaluation_suite',None))
    store=getattr(ctx,'evaluation_store',None);runtime=getattr(ctx,'evaluation_runtime',None)
    if not suite or store is None or runtime is None:raise ValueError('evaluation host must supply a protected frozen suite, store and runtime')
    if digest(suite['corpus'])!=payload['corpus_digest']:raise ValueError('job corpus mismatch')
    arms=[a for a in suite['arms'] if a['id']==payload['arm']]
    if len(arms)!=1 or digest(arms[0])!=payload['config_digest']:raise ValueError('job arm/config mismatch')
    if arms[0].get('config',{}).get('live',False) or os.environ.get('RAIL_API_DATABASE_URL'):
        raise ValueError('live jobs await authorized evaluation-budget runtime configuration')
    ids=payload.get('case_ids',[payload.get('case_id')])
    suite['cases']=[c for c in suite['cases'] if c['case_id'] in ids]
    if len(suite['cases'])!=len(ids):raise ValueError('job case missing')
    if 'case_version' in payload and suite['cases'][0]['case_version']!=payload['case_version']:raise ValueError('stale job case version')
    # A sealed final suite retains all three frozen arm manifests in its journal.
    if any(c['set_role']=='sealed_final' for c in suite['cases']):raise ValueError('final execution requires the coordinated three-arm host')
    suite['arms']=arms;suite['repeats']=1
    suite['experiment_id']=payload['suite']+':'+str(payload['repeat'])
    result=asyncio.run(run_suite(suite,runtime=runtime,store=store,deadline_s=45))
    outcome=dict(artifact_sha=None,byte_count=0,record_count=len(result['outcomes']),upstream_version=None,reading_id=None,
        output_ids=[r['run_id'] for r in result['outcomes']],counters={'scheduled':len(result['outcomes'])},failures=[])
    with ctx.jobs.publication(ctx.claim) as db:
        ctx.jobs.complete(ctx.claim,outcome,connection=db)
    return outcome
