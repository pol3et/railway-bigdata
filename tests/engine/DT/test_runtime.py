"""Scripted ports exercise the unmounted loop, not live runtime integration."""
import asyncio
from copy import deepcopy
import json
import time
from uuid import uuid4
import pytest
from railway_engine.calculations.contracts import validator


class Ports:
    def __init__(self,window,stored,hit,draft,search_args,mode):
        self.window,self.stored,self.hit,self.draft,self.args=map(deepcopy,(window,stored,hit,draft,search_args))
        self.mode=mode; self.calls=[]; self.model_calls=0; self.manifest_handle='h_manifest'
        self.widget_id=str(uuid4()); self.tool_ids=[]
    def check(self,reserve=0): pass
    async def record(self,c,seq,name,args): return c | dict(tool_call_id=str(uuid4()),idempotency_key=f'{seq}')
    async def freeze(self,c,**kwargs):
        self.snapshot_question=kwargs.get('question')
        docs=[self.window['document_id']]
        if self.mode=='ambiguous': docs.append(str(uuid4()))
        if self.mode=='empty': docs=[]
        return dict(representations=dict(documents=docs),evidence_manifest_sha='a'*64)
    async def complete(self,messages,tools,c,step):
        self.model_calls+=1
        step=self.model_calls-1  # Executor script position; the host step includes routing.
        assert {t['name'] for t in tools}=={'docs_search','docs_read','render_widget','final_answer'}
        if self.mode=='provider': raise RuntimeError('private provider details MUST NOT LEAK')
        if self.mode=='late_model': await asyncio.sleep(30)
        if self.mode=='injection': return dict(tool_call=dict(name='stats_query',arguments={},call_id='attack'),cost=dict(settled=0))
        if step==0:
            name,args='docs_search',self.args | dict(document_id=self.window['document_id'])
        elif step==1:
            name,args='docs_read',dict(passage_id=self.window['passage_id'],document_id=None,page=None,offset=0,max_chars=1500)
        elif step==2 or self.mode=='repeat_widget' and step==3:
            name,args='render_widget',dict(handle='h_read',preset='table',title=None)
        else:
            name,args='final_answer',deepcopy(self.draft)
            args['widget_refs']=[dict(widget_id=self.widget_id,version=1)]
            if self.mode=='poison': args['claims'][0]['text']='unchecked verdict'
        return dict(tool_call=dict(name=name,arguments=args,call_id=f's{step}'),cost=dict(settled=None if self.mode=='usage' else 0))
    async def tool(self,name,args,c):
        from railway_engine.tools.evidence.documents import search_envelope, read_envelope
        self.calls.append(name)
        if name=='docs_search': return search_envelope('h_search',c['source_asof'],dict(hits=[self.hit],documents_considered=1,fetch_candidates=[],keyword_engine='builtin')),{}
        if name=='docs_read':
            if self.mode=='wrong_report': self.window['document_id']=str(uuid4())
            if self.mode=='eof': self.window.update(text='',start=0,end=0)
            source=dict(source_id=self.window['document_id'],evidence_id=self.window['evidence_id'],kind='passage',title='Synthetic audit',publisher='Synthetic public body',edition_ref='synthetic',known_from=c['source_asof'],locator=self.window['locator'],retention=self.window['retention'],display=self.window['display'],strength=self.window['strength'],publisher_url='https://example.invalid/audit.pdf',flags=[],role='context')
            return read_envelope(dict(handle='h_read',window=self.window),c['source_asof']),{'railway/sources':[source]}
        return dict(ok=True,data=dict(widget_id=self.widget_id,version=1)),{}
    def result(self,c,handle): return deepcopy(self.stored)
    async def quote(self,c,passage_id,start,end,*,read_handles):
        return dict(text=self.window['text'][start:end],passage_id=passage_id,start=start,end=end,offset_unit='unicode_code_point',evidence_ids=[self.window['evidence_id']])
    async def widget(self,c,widget_id,version):
        from railway_engine.tools.workspace.document_checks import passage_source, derived_title
        from railway_engine.widgets.versions.storage import execution_from_source
        from railway_engine.widgets.presets import compile_view
        resolved=passage_source(self.stored)
        execution=execution_from_source(resolved.source)
        packet=compile_view('table',execution,resolved.source,widget_id=widget_id,version=version,citations=resolved.citations)
        spec=dict(schema_version=2,id=widget_id,version=version,parent_version=None,title=derived_title(self.stored),sources=[resolved.descriptor],
                  steps=[],params=[],controls=[],annotations=[],interactions=[],view=packet['view'],
                  layout_hints=dict(min_cols=2,min_rows=2,pref_cols=6,pref_rows=4,aspect=None,compact_preset=None,compact_below_cols=None))
        spec['provenance']=dict(run_id=None,spec_hash='a'*64,data_hash='b'*64,metadata_hash='c'*64,executor='synthetic-ports',computed_at='2026-11-16T00:00:00Z',source_handles=['h_read'],lineage_root='h_read',coverage=[],warnings=[])
        return dict(ok=True,spec=spec,execution=execution,presentation=packet)


def exercise(window,stored,hit,draft,search_args,mode='normal'):
    from railway_engine.runtime.loop.document import run
    async def invoke():
        p=Ports(window,stored,hit,draft,search_args,mode); cancel=asyncio.Event()
        if mode=='cancel': cancel.set()
        context=dict(agent_run_id=str(uuid4()),conversation_id=str(uuid4()),source_asof='2026-11-16T00:00:00Z')
        message=dict(message=dict(text='What does the audit report say about the overrun?'),selection=[],answer_to=None)
        deadline=time.monotonic()+(6.15 if mode=='late_model' else -1 if mode=='timeout' else 30)
        events=[e async for e in run(p,message,context,cancel,deadline)]
        for e in events: validator('schema/stream.schema.json').validate(e)
        return p,events
    return asyncio.run(invoke())


def test_document_journey_quotes_after_read_and_table(window,stored,hit,draft,search_args):
    p,events=exercise(window,stored,hit,draft,search_args)
    assert events[-1]['data']['status']=='completed',events
    assert p.calls==['docs_search','docs_read','render_widget']
    assert next(i for i,e in enumerate(events) if e['type']=='data-source') < next(i for i,e in enumerate(events) if e['type']=='data-widget')
    assert len([e for e in events if e['type']=='data-widget'])==1
    assert next(e['data'] for e in events if e['type']=='data-answer')['claims'][0]['text']==window['text']
    assert p.snapshot_question=='What does the audit report say about the overrun?'


def test_answer_discloses_bounded_corpus(window,stored,hit,draft,search_args,monkeypatch):
    original=Ports.freeze
    async def bounded(self,c,**kwargs):
        result=await original(self,c,**kwargs)
        result['document_selection']=dict(searched_documents=6,total_documents=9)
        return result
    monkeypatch.setattr(Ports,'freeze',bounded)
    _,events=exercise(window,stored,hit,draft,search_args)
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    assert answer['status']=='completed'
    assert any('Searched 6 of 9 stored documents' in item for item in answer['limitations'])


@pytest.mark.parametrize('mode,status',[('ambiguous','completed'),('empty','refused'),('cancel','cancelled'),('timeout','partial'),('provider','failed'),('usage','failed'),('wrong_report','refused'),('eof','refused'),('poison','partial'),('repeat_widget','partial'),('injection','refused'),('late_model','partial')])
def test_refusals_and_terminal_safety(window,stored,hit,draft,search_args,mode,status):
    p,events=exercise(window,stored,hit,draft,search_args,mode)
    assert events[-1]['data']['status']==status,events
    assert len([e for e in events if e['type']=='data-run'])==1
    assert 'private provider details' not in json.dumps(events) and 'unchecked verdict' not in json.dumps(events)
    if mode in ('cancel','timeout'): assert p.model_calls==0 and not p.calls
    if mode=='empty': assert p.model_calls==1 and not p.calls  # foreign report ID rejected before lookup
    if mode=='ambiguous': assert p.calls==['docs_search','docs_read','render_widget']
    if mode in ('provider','usage'): assert p.model_calls==1 and not p.calls and events[-1]['data']['spend_micros'] is None
    if mode=='repeat_widget': assert p.calls.count('render_widget')==1


def test_routing_depends_on_current_user_text_only():
    from railway_engine.runtime.routing.document_checks import select_document,DocumentChoice
    from railway_engine.runtime.routing import document_checks
    assert not hasattr(document_checks,'is_document_question')
    with pytest.raises(DocumentChoice): select_document(['a','b'])
    assert select_document(['a','b'],'b')=='b'


def test_rejected_document_quote_records_the_finalizer_guard(window,stored,hit,draft,search_args):
    from railway_engine.runtime.loop.document import run
    async def invoke():
        p=Ports(window,stored,hit,draft,search_args,'poison')
        guards=[]
        async def record_guard(ctx,name,outcome): guards.append((name,outcome))
        p.record_guard=record_guard
        context=dict(agent_run_id=str(uuid4()),conversation_id=str(uuid4()),source_asof='2026-11-16T00:00:00Z')
        message=dict(message=dict(text='Quote the audit'),selection=[],answer_to=None)
        events=[e async for e in run(p,message,context,asyncio.Event(),time.monotonic()+30)]
        assert events[-1]['data']['status']=='partial'
        assert ('document_finalizer','blocked') in guards
    asyncio.run(invoke())
