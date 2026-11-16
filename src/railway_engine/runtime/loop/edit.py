"""Bounded selected-widget turns; immutable commits survive later refusal."""
import asyncio
from copy import deepcopy
from datetime import UTC,datetime,timedelta
import json
import re
import time
from uuid import uuid4
import httpx
import psycopg
from jsonschema import ValidationError
from railway_engine.calculations.contracts import validator
from railway_engine.calculations import CalculationError
from railway_engine.runtime.routing.service import ROOT
from railway_engine.runtime.routing.widget_edit import classify
from railway_engine.api.stream.widget_actions import stream_widget
from .ports import TurnFailure

EDIT_TOOLS=('final_answer','route_decision','catalog_search','stats_query','step_rescale','step_append','widget_annotate')
MUTATIONS=('step_rescale','step_append','widget_annotate')

async def run(ports,user_message,context,cancel,deadline):
    from .service import definitions,local_answer
    start=time.monotonic(); seq=0; widgets=[]; messages=[]; summaries=[]; cost=0; known=True
    used_ms=0; tool_count=0; model_count=0; status='failed'; reason='INTERNAL_ERROR'
    run_id=context['agent_run_id'];ctx=context; pinned=None
    def event(kind,data,ident):
        nonlocal seq
        seq+=1; e=dict(seq=seq,part_id=ident,type=kind,data=data)
        validator('schema/stream.schema.json').validate(e);return e
    def check():
        ports.check(6)
        if used_ms+int((time.monotonic()-start)*1000)>=9000:
            raise TurnFailure('TIMEOUT','The active edit budget ended; saved versions are retained.')
    def answer(message,status='completed',reason=None):
        result=local_answer(status,None,widgets,message);result['answer_type']='widget_change' if status!='refused' else 'refusal'
        return event('data-answer',result,'a:'+run_id)
    try:
        text=user_message['message']['text'];selection=user_message['selection'];resumed=user_message['answer_to']
        route=classify(text,bool(selection))
        ports.check()
        if resumed:
            task=await ports.resume(context,resumed);state=task['payload']
            if task['claimed_run_id']!=run_id: raise TurnFailure('SCOPE_MISMATCH','This choice belongs to another run.')
            pinned={k:state[k] for k in ('widget_id','version','render_hash')}
            widgets=deepcopy(state['completed'])
            used_ms=state['active_ms'];tool_count=state['tool_count'];model_count=state['model_count']
            if task['chosen_option']=='country_mean':
                raise TurnFailure('UNSUPPORTED_FEATURE','Country-index means are not available in this version.')
            text='Append the published EU total to the selected widget.';route='edit'
        else:
            if route=='unavailable': raise TurnFailure('UNSUPPORTED_FEATURE','Per-capita and date-filter edits are not available in this version.')
            if len(selection)!=1: raise TurnFailure('INVALID_ARGUMENT','Select exactly one saved widget before asking for an edit.')
            pinned={k:selection[0][k] for k in ('widget_id','version','render_hash')}
        ports.deadline=min(deadline,start+max(0,15-used_ms/1000))
        ports.expires_at=(datetime.now(UTC)+timedelta(seconds=max(0,ports.deadline-time.monotonic()))).isoformat()
        full=await ports.widget(ctx,pinned['widget_id'],None)
        if not full['ok'] or full['spec']['version']!=pinned['version'] or full['presentation']['render_hash']!=pinned['render_hash']:
            raise TurnFailure('STALE_VERSION','The selected widget changed. Select its current version before continuing.')
        ctx=ctx|{'base_version':pinned['version']}
        if route=='undo':
            changed=await ports.direct_undo(ctx,pinned['widget_id'],'call' if 'call' in text.lower() else 'turn')
            if not changed['ok']: raise TurnFailure(changed['code'],changed['message'])
            widgets.append(dict(widget_id=pinned['widget_id'],version=changed['spec']['version']))
            yield event('data-widget',stream_widget(changed),f"w:{pinned['widget_id']}:{changed['spec']['version']}")
            yield answer(changed['version']['summary']);status='completed';reason='edited'
        else:
            yield event('data-progress',dict(operation_id=run_id,tool_call_id=None,slot_id=None,stage='evidence',status='running',label='Editing the selected saved widget',elapsed_ms=0,completed=None,total=None,placement=None),'op:'+run_id)
            if not resumed:
                tool_count+=1;ctx=await ports.record(ctx,tool_count,'snapshot',{})
                await ports.freeze(ctx,widget_ref=pinned)
            ambiguous=not resumed and bool(re.search(r'\bEU\b.*\baverage\b',text,re.I))
            messages=[dict(role='system',content=(ROOT/'config/prompts/widget-edit.md').read_text()),
                      dict(role='user',content=json.dumps(dict(request=text,selected=pinned,choice='published_eu' if resumed else None)))]
            tools=definitions(EDIT_TOOLS)
            seen=set()
            while model_count<20:
                check()
                try:
                    reply=await ports.complete(messages,tools,ctx,model_count)
                except TurnFailure:
                    known=False  # Only the gateway ledger can reconcile a failed attempt.
                    raise
                model_count+=1
                charge=reply.get('cost',{}).get('settled');known &= charge is not None
                if charge is None: raise TurnFailure('USAGE_UNKNOWN','Provider outcome is unresolved; no automatic retry.')
                cost+=charge
                call=reply.get('tool_call')
                if not call or call.get('name') not in EDIT_TOOLS or not call.get('call_id'):
                    raise TurnFailure('INVALID_MODEL_OUTPUT','Expected one typed edit call.')
                name,args=call['name'],call['arguments'];validator(f'tools/{name}.model.schema.json').validate(args)
                if name=='final_answer':
                    policy=getattr(ports,'evaluation_policy',None)
                    if policy is not None and not policy.claim_checks:
                        draft=policy.answer(args,lambda a:a)
                        yield event('data-answer',draft,'a:'+run_id)
                        status=draft['status'];reason='evaluation_draft'
                    break
                if name=='route_decision':
                    # Never replay evidence to another classifier, or let it change the pinned target.
                    if args['target_widget'] not in (None,pinned['widget_id']): raise TurnFailure('SCOPE_MISMATCH','The edit target cannot change.')
                    payload={'ok':True,'intent':'widget_edit'};meta={}
                else:
                    if ambiguous and (name=='step_append' or name=='stats_query' and any(g.startswith('EU') for g in args['geo'])): break
                    if name in MUTATIONS and args['widget_id']!=pinned['widget_id']:
                        raise TurnFailure('SCOPE_MISMATCH','The edit target cannot change.')
                    signature=json.dumps([name,args],sort_keys=True)
                    if signature in seen: raise TurnFailure('NO_PROGRESS','Repeated edit call stopped.')
                    seen.add(signature)
                    if tool_count>=16: raise TurnFailure('BUDGET_REACHED','The edit call budget ended.')
                    tool_count+=1;ctx=await ports.record(ctx,tool_count,name,args)
                    payload,meta=await ports.tool(name,args,ctx)
                    if not payload['ok'] and payload['code']!='UNKNOWN_STATUS_GROUP':
                        alternatives=payload.get('allowed_values',[])
                        raise TurnFailure(payload['code'],payload['message']+(' Available: '+', '.join(alternatives) if alternatives else ''))
                    if name in MUTATIONS and payload['ok']:
                        version=payload['data']['version'];full=await ports.widget(ctx,pinned['widget_id'],version)
                        ctx=ctx|{'base_version':version};pinned=pinned|dict(version=version,render_hash=full['presentation']['render_hash'])
                        ref=dict(widget_id=pinned['widget_id'],version=version);widgets.append(ref);summaries.append(full['version']['summary'])
                        yield event('data-widget',stream_widget(full),f"w:{pinned['widget_id']}:{version}")
                assistant=dict(role='assistant',content=None,tool_calls=[dict(id=call['call_id'],type='function',function=dict(name=name,arguments=json.dumps(args)))])
                if reply.get('provider_items'):assistant['provider_items']=reply['provider_items']
                messages.extend([assistant,dict(role='tool',tool_call_id=call['call_id'],content=json.dumps(dict(result=payload,metadata=meta)))])
            else: raise TurnFailure('BUDGET_REACHED','The model-call budget ended.')
            if ambiguous:
                qid=str(uuid4());state=pinned|dict(question_id=qid,manifest_handle=ports.manifest_handle,
                    source_asof=ctx['source_asof'],system_asof=ctx['system_asof'],options=['published_eu','country_mean'],
                    completed=widgets,active_ms=used_ms+int((time.monotonic()-start)*1000),tool_count=tool_count,model_count=model_count)
                await ports.save_question(ctx,state)
                yield event('data-question',dict(question_id=qid,text='What should EU average mean?',options=[
                    dict(id='published_eu',label='Published EU total',consequence='Append only if compatible and its index base is available.'),
                    dict(id='country_mean',label='Mean of country indices',consequence='Not available in this version.')],allow_free_text=False,target_widget_id=pinned['widget_id']),'q:'+qid)
                status='needs_input';reason='EU_MEANING'
            elif reason!='evaluation_draft':
                yield answer('; '.join(summaries) if summaries else 'No widget changes were committed.')
                status='completed';reason='edited'
    except (TurnFailure,CalculationError,TimeoutError,ValueError,KeyError,ValidationError,psycopg.Error,httpx.HTTPError) as exc:
        reason=getattr(exc,'code','EDIT_FAILED')
        message=str(exc) if isinstance(exc,(TurnFailure,CalculationError)) else 'The edit stopped; saved versions are retained.'
        status='partial' if widgets else ('cancelled' if cancel.is_set() else 'refused')
        yield answer(message,status,reason)
    yield event('data-run',dict(status=status,finish_reason=reason,widget_ids=list(dict.fromkeys(w['widget_id'] for w in widgets)),latency_ms=int((time.monotonic()-start)*1000),first_widget_ms=None,spend_micros=cost if known else None,budget='settled' if known else 'reserved'),'r:'+run_id)
