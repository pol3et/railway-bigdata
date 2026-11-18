"""Host-only offers from checked persisted cell lineage; no source inference."""
from copy import deepcopy
from uuid import uuid4

from psycopg.types.json import Jsonb


def candidates(db,context,pipeline,handles):
    return db.execute('SELECT conv.fetch_offer_candidates(%s,%s)',
        (Jsonb(context),Jsonb(dict(pipeline_sha256=pipeline.sha256,handles=list(handles))))).fetchone()[0]


def retry_patch(pipeline):
    return dict(patch_id=str(uuid4()),kind='suggestion',label='Ask again',patch_format='ask-field-merge/1',
        patch={},validation='compiled',proof=[dict(patch={},pipeline_sha256=pipeline.sha256,
            snapshot_sha256=pipeline.snapshot_sha256,observed_cells=pipeline.coverage['observed'])])


def attach(db,context,pipeline,ref,patch,links,answer):
    result=deepcopy(answer)
    for link in links:
        offer=dict(offer_id=str(uuid4()),workspace_id=context['workspace_id'],conversation_id=context['conversation_id'],
            origin_run_id=context['agent_run_id'],link_id=link,snapshot_sha256=pipeline.snapshot_sha256,
            stored_ask_ref=ref,patch_ref=patch['patch_id'])
        db.execute('SELECT conv.fetch_offer_put(%s,%s)',(Jsonb(context),Jsonb(offer)))
        result['next_actions'].append(dict(kind='fetch_source',label='Fetch linked source',ref=offer['offer_id']))
    return result
