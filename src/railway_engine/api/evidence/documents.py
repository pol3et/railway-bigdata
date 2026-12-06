"""Saved document targets, independent of the active task and latest parse."""
import asyncio
from copy import deepcopy
import os
import re
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb
from railway_engine.calculations.contracts import validator
from railway_engine.data_root import default_marker
from .statistics import SourceError

IDS=('run_id','evidence_id','passage_id')
KEYS=set(IDS)|{'read_handle','start','end'}
MAX_IMAGE=20*1024*1024


def validate_target(target):
    if not isinstance(target,dict) or set(target)!=KEYS: raise SourceError('INVALID_REQUEST',400)
    try:
        for key in IDS:
            if not isinstance(target[key],str) or str(UUID(target[key]))!=target[key]: raise ValueError()
        if not isinstance(target['read_handle'],str) or not re.fullmatch(r'h_[0-9a-f]{32}',target['read_handle']): raise ValueError()
        if any(type(target[k]) is not int for k in ('start','end')) or not 0<=target['start']<target['end']<=2**31-1 or target['end']-target['start']>1500: raise ValueError()
    except (TypeError,ValueError,AttributeError): raise SourceError('INVALID_REQUEST',400) from None


def inspection(target,resolved):
    validate_target(target)
    value=deepcopy(resolved['resolution']);window=resolved['window']
    if (value['strength']=='generated' or value['display']=='link_only' or value['retention']=='metadata_only'
        or window['passage_id']!=target['passage_id'] or window['evidence_id']!=target['evidence_id']
        or not window['start']<=target['start']<target['end']<=window['end']
        or value['quote_exact']!=window['text'][target['start']-window['start']:target['end']-window['start']]):
        raise SourceError('UNAVAILABLE',404)
    validator('schema/internal-ports.schema.json#/$defs/EvidenceResolution').validate(value)
    return dict(target=deepcopy(target),resolution=value)


class DocumentViewer:
    def __init__(self,store):
        from .document_storage import ImageWorkers
        self.store=store;self.workers=ImageWorkers()

    async def resolve(self,target,deadline):
        validate_target(target)
        try:
            async with await psycopg.AsyncConnection.connect(self.store.api_url,autocommit=True,connect_timeout=3) as db:
                await db.execute("SELECT set_config('statement_timeout',%s,false)",(str(max(1,int((deadline-asyncio.get_running_loop().time())*1000))),))
                cur=await db.execute('SELECT conv.stream_document_target(%s,%s)',(Jsonb(self.store.scope),Jsonb(target)))
                resolved=(await cur.fetchone())[0]
                inspection(target,resolved)
                return resolved
        except psycopg.errors.InsufficientPrivilege: raise SourceError('UNAVAILABLE',404) from None
        except psycopg.errors.QueryCanceled: raise SourceError('TIMEOUT',504) from None
        except psycopg.Error: raise SourceError('STORAGE_UNAVAILABLE',503) from None

    async def page(self,target,sha,page,*,deadline,cancel):
        if cancel.is_set(): raise asyncio.CancelledError()
        resolved=await self.resolve(target,deadline)
        return await self.workers.run(dict(resolved=resolved,target=target,sha=sha,page=page,url=self.store.api_url,
            actor=self.store.scope,root=os.environ.get('RAIL_RAW_ROOT','/nonexistent'),
            marker=os.environ.get('RAIL_EXTERNAL_DRIVE_MARKER') or default_marker()),deadline=deadline,cancel=cancel)
