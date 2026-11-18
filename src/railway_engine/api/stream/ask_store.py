"""Durable, scoped Ask offers. No model, routing, or numeric work belongs here.

Patch dialect ``ask-field-merge/1`` is the compiler's field merge: objects merge,
arrays replace, and explicit null is a value. It is not RFC 7396.
``ask-replay/1`` replaces the complete Ask with a compiled, proof-bearing gap
choice; it never merges two publishers or inherits comparison calculations.
"""
from contextlib import contextmanager
from dataclasses import asdict, dataclass, is_dataclass
import json
import time
from copy import deepcopy
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb
from jsonschema import ValidationError

from railway_engine.ask.compile import apply_patch as merge_patch
from railway_engine.calculations.contracts import validator
from .projection import client_part


ERRORS = {
    'UNAVAILABLE': (404, 'This answer or option is unavailable.', False),
    'STALE_VERSION': (409, 'This answer has changed.', False),
    'REQUEST_CONFLICT': (409, 'This request identity was already used for a different action.', False),
    'RUN_ACTIVE': (409, 'An answer is already being prepared in this conversation.', True),
    'INVALID_ARGUMENT': (400, 'The Ask action is invalid.', False),
    'CANCELLED': (409, 'This action was cancelled.', False),
    'TIMEOUT': (504, 'The action timed out. Retry with the same request identity.', True),
    'STORAGE_UNAVAILABLE': (503, 'Answer storage is unavailable. Retry with the same request identity.', True),
    'UNSUPPORTED_ASK_VERSION': (409, 'This saved answer uses an unsupported Ask version.', False),
}


class PatchError(Exception):
    """Safe internal exception: only these fixed messages may cross HTTP/IPC."""
    def __init__(self, code):
        self.code=code
        self.status,self.message,self.retryable=ERRORS[code]
        super().__init__(self.message)

    def result(self):
        return {'error':dict(code=self.code,message=self.message,retryable=self.retryable)}


@dataclass
class Caller:
    context: dict
    report_id: str
    deadline: float
    cancel: object = None


def check(caller):
    if caller.cancel is not None and caller.cancel.is_set(): raise PatchError('CANCELLED')
    if time.monotonic()>=caller.deadline: raise PatchError('TIMEOUT')


def size(value):
    return len(json.dumps(value,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode())


def error(exc):
    if isinstance(exc,PatchError): return exc
    if isinstance(exc,(psycopg.errors.QueryCanceled,psycopg.errors.LockNotAvailable,TimeoutError)):
        return PatchError('TIMEOUT')
    # Private SQLSTATEs deliberately identify domain outcomes without exposing
    # database exception messages (which can contain payloads or credentials).
    code={'RA001':'UNAVAILABLE','RA002':'STALE_VERSION','RA003':'REQUEST_CONFLICT',
          'RA004':'RUN_ACTIVE','RA005':'CANCELLED','RA006':'TIMEOUT','RA007':'UNSUPPORTED_ASK_VERSION',
          '42501':'UNAVAILABLE','22023':'INVALID_ARGUMENT','22P02':'INVALID_ARGUMENT','22003':'INVALID_ARGUMENT',
          '23514':'INVALID_ARGUMENT','55000':'CANCELLED'}.get(getattr(exc,'sqlstate',None))
    if code: return PatchError(code)
    if isinstance(exc,psycopg.Error): return PatchError('STORAGE_UNAVAILABLE')
    if isinstance(exc,(ValueError,TypeError,KeyError,ValidationError)): return PatchError('INVALID_ARGUMENT')
    raise exc


def mapping(value):
    return asdict(value) if is_dataclass(value) else value


def validate_ask(value):
    if value.get('schema')!='ask/2': raise PatchError('UNSUPPORTED_ASK_VERSION')
    validator('schema/ask.schema.json').validate(value)
    if size(value)>65536: raise PatchError('INVALID_ARGUMENT')


def validate_publish(pipeline,context,offers):
    value=pipeline.ask
    validate_ask(value)
    if set(context)!={'question','trusted_context'} or not isinstance(context['question'],str) or len(context['question'])>20000:
        raise PatchError('INVALID_ARGUMENT')
    trusted=context['trusted_context']
    if not isinstance(trusted,dict) or any(not isinstance(k,str) or not isinstance(v,list) or any(not isinstance(s,str) for s in v) for k,v in trusted.items()):
        raise PatchError('INVALID_ARGUMENT')
    if len(offers)>128: raise PatchError('INVALID_ARGUMENT')
    ids=set()
    for off in offers:
        if set(off)!={'patch_id','kind','label','patch_format','patch','validation','proof'}: raise PatchError('INVALID_ARGUMENT')
        UUID(off['patch_id'])
        if off['patch_id'] in ids: raise PatchError('INVALID_ARGUMENT')
        ids.add(off['patch_id'])
        if off['kind'] not in {'undo','alternative','suggestion','question_option'} or off['patch_format'] not in ('ask-field-merge/1','ask-replay/1'): raise PatchError('INVALID_ARGUMENT')
        if not isinstance(off['label'],str) or not 1<=len(off['label'])<=2000 or size(off['patch'])>16384: raise PatchError('INVALID_ARGUMENT')
        replay = off['patch_format'] == 'ask-replay/1'
        validator('schema/ask.schema.json' if replay else 'schema/ask.schema.json#/$defs/Patch').validate(off['patch'])
        proof=off['proof']
        if not isinstance(proof,list): raise PatchError('INVALID_ARGUMENT')
        if off['validation']=='compiled':
            validate_ask(off['patch'] if replay else merge_patch(value,off['patch']))
            if len(proof)!=1 or proof[0].get('patch')!=off['patch']: raise PatchError('INVALID_ARGUMENT')
        elif off['validation']=='needs_question':
            if off['kind']!='undo' or not 2<=len(proof)<=4: raise PatchError('INVALID_ARGUMENT')
        else: raise PatchError('INVALID_ARGUMENT')
        for item in proof:
            keys={'patch','pipeline_sha256','snapshot_sha256','observed_cells'}
            if set(item) != keys | ({'gap_offer'} if replay else set()): raise PatchError('INVALID_ARGUMENT')
            validator('schema/ask.schema.json' if replay else 'schema/ask.schema.json#/$defs/Patch').validate(item['patch'])
            validate_ask(item['patch'] if replay else merge_patch(value,item['patch']))
            if replay:
                validator('schema/statistics-gap-offer.schema.json#/$defs/Proof').validate(item['gap_offer'])
            if type(item['observed_cells']) is not int or item['observed_cells']<1: raise PatchError('INVALID_ARGUMENT')
            for field in ('pipeline_sha256','snapshot_sha256'):
                if not isinstance(item[field],str) or len(item[field])!=64 or any(c not in '0123456789abcdef' for c in item[field]): raise PatchError('INVALID_ARGUMENT')
    if size(dict(ask=value,compile_context=context,offers=offers))>1048576: raise PatchError('INVALID_ARGUMENT')


class AskStore:
    def __init__(self,db): self.db=db

    def sql(self,name,*args):
        return self.db.execute('SELECT conv.'+name+'('+','.join(['%s']*len(args))+')',
                               tuple(Jsonb(a) if isinstance(a,(dict,list)) else a for a in args)).fetchone()[0]

    @contextmanager
    def transaction(self,caller):
        check(caller)
        with self.db.transaction():
            milliseconds=max(1,int(min(3,caller.deadline-time.monotonic())*1000))
            for setting in ('lock_timeout','statement_timeout'):
                self.db.execute('SELECT set_config(%s,%s,true)',(setting,str(milliseconds)))
            yield
            check(caller)

    def publish(self,caller,report_id,pipeline,compile_context,offers,*,parent_ref=None,replace_ref=None,mode='answer',understood_text=None):
        """Persist the reading and all offers atomically with data-understood.

        Additional presentation parts can be appended inside the caller's outer
        transaction. Every action they reference is already durable at commit.
        Errors raise PatchError so an outer publication transaction rolls back.
        """
        try:
            context=mapping(compile_context); offers=[mapping(o) for o in offers]
            validate_publish(pipeline,context,offers)
            if report_id!=caller.report_id or mode not in {'answer','question'}: raise PatchError('INVALID_ARGUMENT')
            from pathlib import Path
            for ref in (parent_ref,replace_ref):
                if ref is not None: validator('schema/stream.schema.json#/$defs/StoredAskRef').validate(ref)
            digest=json.loads((Path(__file__).resolve().parents[4]/'contracts/digest.json').read_text())['contract_digest']
            payload=dict(report_id=report_id,ask=pipeline.ask,compile_context=context,offers=offers,
                         parent_ref=parent_ref,replace_ref=replace_ref,mode=mode,pipeline_sha256=pipeline.sha256,
                         snapshot_sha256=pipeline.snapshot_sha256,rules_sha256=pipeline.rules_sha256,contract_digest=digest)
            with self.transaction(caller):
                ref=self.sql('ask_put',caller.context,payload)
                event=dict(seq=1,part_id='ud:'+caller.context['agent_run_id'],type='data-understood',
                           data=dict(stored_ask_ref=ref,text=pipeline.understood_as if understood_text is None else understood_text,
                                     not_applied=pipeline.ask['not_applied'],focus_claim_ids=[]))
                client_part(event)
                self.sql('stream_append',caller.context,event,None)
                return ref
        except Exception as exc: raise error(exc) from None

    def _load(self,ref,caller):
        validator('schema/stream.schema.json#/$defs/StoredAskRef').validate(ref)
        record=self.sql('ask_get',caller.context,caller.report_id,ref)
        validate_ask(record['ask'])
        return record

    def load(self,stored_ask_ref,caller):
        try:
            with self.transaction(caller): return self._load(stored_ask_ref,caller)
        except Exception as exc: return error(exc).result()

    def _apply(self,record,patch_ref):
        UUID(patch_ref)
        offer=next((o for o in record['offers'] if o['patch_id']==patch_ref),None)
        if offer is None: raise PatchError('UNAVAILABLE')
        needs_question=offer['validation']=='needs_question'
        if needs_question and (offer['kind']!='undo' or not 2<=len(offer['proof'])<=4):
            raise PatchError('INVALID_ARGUMENT')
        receipt=record.get('receipt')
        if receipt is not None and receipt['patch_id']==patch_ref:
            if not needs_question: validate_ask(receipt['patched_ask'])
            return receipt['patched_ask']
        if record['current_version']!=record['version']: raise PatchError('STALE_VERSION')
        patched=deepcopy(offer['patch']) if offer['patch_format']=='ask-replay/1' else merge_patch(record['ask'],offer['patch'])
        if patched.get('schema')!='ask/2': raise PatchError('INVALID_ARGUMENT')
        if not needs_question: validate_ask(patched)
        return patched

    def apply_patch(self,stored_ask_ref,patch_ref,caller):
        try:
            with self.transaction(caller): return self._apply(self._load(stored_ask_ref,caller),patch_ref)
        except Exception as exc: return error(exc).result()

    def admit(self,caller,request,expires):
        try:
            validator('schema/stream.schema.json#/$defs/ChipChatRequest').validate(request)
            if size(request)>131072: raise PatchError('INVALID_ARGUMENT')
            with self.transaction(caller):
                admission=self.sql('stream_admit_ask',caller.context,request,expires)
                if not admission['replayed']:
                    patched=self._apply(admission.pop('stored_ask'),request['action']['patch_ref'])
                    check(caller)
                    self.sql('ask_action_put',admission['context'],request,patched)
                    admission['patched_ask']=patched
                return admission
        except Exception as exc: return error(exc).result()
