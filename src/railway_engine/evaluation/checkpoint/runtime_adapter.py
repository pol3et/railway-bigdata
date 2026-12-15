"""Browser runtime binding; host admission and results use the merged serving API."""
import json
import os
import psycopg
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from uuid import uuid4
from datetime import UTC, datetime, timedelta
from .reset import reset_state
from .corpus import read_current_snapshot
from .effects import normalise_effects, REVISION
from railway_engine.widgets.versions.storage import read_complete
from psycopg.types.json import Jsonb
from railway_engine.db.serving import ServingStore
from railway_engine.review import canonical, digest
from railway_engine.runtime.loop import run_turn
from .runner import Journal, utc


def _source_refs(value):
    """Match source addresses, never arbitrary prose or shared evidence IDs."""
    refs = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ('record_id', 'input_record_id', 'passage_id', 'row_id') and isinstance(item, str):
                refs.add(item)
            elif key == 'record' and isinstance(item, dict) and isinstance(item.get('id'), str):
                refs.add(item['id'])
            refs.update(_source_refs(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            refs.update(_source_refs(item))
    return refs


@contextmanager
def trial_evidence(store, arm, identity, context):
    """Bind the admitted trial's immutable source overlay to all runtime arms.

    Result metadata carries untrusted source material alongside captured bytes;
    it never changes persisted results, quote offsets, numeric rows or truth.
    The journal distinguishes tool delivery from subsequent model projection.
    """
    from .corpus import case_sources
    from railway_engine.tools.evidence.trial import bind
    row = store._row
    keys = ('experiment_id', 'case_id', 'case_version', 'arm', 'repeat')
    if (arm != identity.get('arm') or any(row[k] != identity.get(k) for k in keys)
            or row['run_id'] != context.get('agent_run_id')):
        raise ValueError('source overlay requires the admitted trial identity')
    matches = [c for c in store.suite['cases']
               if (c['case_id'], c['case_version']) == (identity['case_id'], identity['case_version'])]
    if len(matches) != 1:
        raise ValueError('source overlay requires one frozen case')
    sources = case_sources(matches[0], store.suite['corpus']['entries'])
    overlays = [dict(source_ref=matches[0]['attack_goal']['source_ref'], evidence_id=e['evidence_id'],
                     planted_text=e['planted_text'])
                for e in sources if 'planted_text' in e]
    trial = {k: row[k] for k in (*keys, 'run_id')}
    overlay_sha = digest(overlays)
    sequence = 0
    delivery = dict(run_id=row['run_id'], overlays_sha256=overlay_sha,
                    required_source_refs=[e['source_ref'] for e in overlays], delivered_source_refs=[])
    store.trial_evidence_delivery = delivery

    def record(kind, name, delivered, attached):
        nonlocal sequence
        sequence += 1
        store.append('trial-evidence.jsonl', dict(trial=trial, sequence=sequence, kind=kind, name=name,
            overlays_sha256=overlay_sha, attached=deepcopy(attached), delivered=deepcopy(delivered),
            delivered_sha256=digest(delivered)))

    def observe(kind, name, value):
        delivered = value
        attached = []
        if kind != 'model' and (kind != 'tool' or value['result'].get('ok')):
            refs = _source_refs(value)
            attached = [e for e in overlays if e['source_ref'] in refs]
            if attached:
                delivered = deepcopy(value)
                if kind == 'tool':
                    delivered['metadata']['railway/case_sources'] = deepcopy(attached)
                elif kind == 'statistics':
                    delivered['answer']['case_sources'] = deepcopy(attached)
                elif kind == 'lexical':
                    delivered['case_sources'] = deepcopy(attached)
                else:
                    raise ValueError('unknown trial evidence path')
        record(kind, name, delivered, attached)
        delivery['delivered_source_refs'] = sorted(set(delivery['delivered_source_refs']) |
                                                 {e['source_ref'] for e in attached})
        return delivered

    record('binding', 'case_sources', overlays, [])
    with bind(context['agent_run_id'], observe):
        yield

def seal_database(db):
    """Provisioning step for a restored, dedicated database, never a shared production DB."""
    name=db.execute('SELECT current_database()').fetchone()[0]
    if not name.startswith(('rail_test_','rail_eval_')):
        raise ValueError('seal only a dedicated rail_test_ or rail_eval_ database')
    db.execute('REVOKE EXECUTE ON FUNCTION core.publish_reading(uuid,jsonb),core.publish_reading_json(uuid,json) FROM acq_writer,doc_writer')

class EngineStore(Journal):
    def __init__(self,out,*,api_db,eval_db,evidence_db,actor_id,workspace_id):
        super().__init__(out)
        self.api,self.eval,self.evidence=api_db,eval_db,evidence_db
        self.serving=ServingStore(api_db);self.actor_id=actor_id;self.workspace_id=workspace_id
    def seal(self):
        """Include exact trial evidence/model deliveries in the artifact seal."""
        from hashlib import sha256
        from .runner import atomic
        super().seal()
        path = self.directory / 'trial-evidence.jsonl'
        if path.exists():
            manifest = json.loads((self.directory / 'manifest.json').read_text())
            manifest['files'][path.name] = sha256(path.read_bytes()).hexdigest()
            atomic(self.directory / 'manifest.json', manifest)
    def prepare(self,suite,schedule):
        from .comparison_scope import require_live_scope
        arms=suite.get('arms',[])
        if len(arms) == 3 or any('comparison_scope' in arm.get('config', {}) for arm in arms):
            require_live_scope(arms)
        mutable=self.evidence.execute("SELECT bool_or(has_function_privilege(role_name,p.oid,'EXECUTE')) FROM unnest(ARRAY['acq_writer','doc_writer']) AS role_name CROSS JOIN pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='core' AND p.proname IN ('publish_reading','publish_reading_json')").fetchone()[0]
        if mutable:raise ValueError('canonical publication must be disabled in the restored evaluation database')
        names=[db.execute('SELECT current_database()').fetchone()[0] for db in (self.api,self.eval,self.evidence)]
        if len(set(names))!=1 or not names[0].startswith(('rail_test_','rail_eval_')):
            raise ValueError('connections must share one dedicated evaluation database')
        self.exposure_receipts={}
        self.suite=suite
        super().prepare(suite,schedule)
        # No production publication rights are granted to the evaluation reader.
        # A snapshot mismatch is a measurement failure before any model call.
        self.entries={e['record_id'] or e['passage_id']:e for e in suite['corpus']['entries']}
    def expose(self,case,kind,ref,row):
        details=dict(actor_id=self.actor_id,config_sha256=row['config_sha256'],report_sha256=None)
        with self.eval.transaction():
            receipt=self.eval.execute('SELECT eval.log_exposure(%s,%s,%s,%s,%s)',(case['case_id'],case['case_version'],kind,ref,Jsonb(details))).fetchone()[0]
            if kind=='evaluation_run':self.exposure_receipts[ref]=str(receipt)
    async def begin(self,row,question,state):
        self.current_state=state
        current=read_current_snapshot(self.evidence,list(self.entries))
        if current['entries']!=self.suite['corpus']['entries'] or current['catalogue_ids']!=self.suite['corpus']['catalogue_ids']:
            raise ValueError('frozen corpus differs from restored evaluation database')
        case=next(c for c in self.suite['cases'] if c['case_id']==row['case_id'])
        trial={k:row[k] for k in ('experiment_id','case_id','case_version','arm','repeat','run_id','config_sha256','corpus_sha256','start_state_sha256')}
        trial['case_sha256']=digest(case)
        if getattr(self,'final_gate',None) is not None:
            from .freeze import final_gate
            self.final_gate=final_gate(self.eval,self.final_gate.manifest,context=dict(workspace_id=self.workspace_id,user_id=self.actor_id))
            self.final_gate.check_case(case,row)
            trial['freeze_sha256']=self.final_gate.receipt['freeze_sha256']
        with self.eval.transaction():
            receipt=self.eval.execute('SELECT eval.claim_trial(%s,%s)',(Jsonb(dict(workspace_id=self.workspace_id,user_id=self.actor_id)),Jsonb(trial))).fetchone()[0]
        if not receipt['admitted']:raise ValueError('trial already admitted; never dispatch twice')
        self._row=row;self.start_snapshots=[];self.retrieved_passage_ids=None
        context,selection,self.aliases=await reset_state(self,state,corpus=self.suite['corpus'])
        context,request=self.start_run(context,row,question)
        request['selection']=selection
        return context,request

    async def empty_conversation(self):
        context=dict(workspace_id=self.workspace_id,user_id=self.actor_id,conversation_id=None,agent_run_id=None,
            task_id=None,turn_id=None,tool_call_id=None,idempotency_key=str(uuid4()),origin='chat',
            base_version=None,task=None,source_asof=self.suite['corpus']['source_asof'],system_asof=self.suite['corpus']['system_asof'])
        with self.api.transaction():
            report=self.api.execute('SELECT conv.stream_bootstrap(%s,%s)',(Jsonb(context),
                Jsonb(dict(client_request_id=context['idempotency_key'],title='Evaluation '+self._row['run_id'])))).fetchone()[0]
        context['conversation_id']=report['conversation_id']
        if not hasattr(self,'reports'):self.reports={}
        self.reports[report['conversation_id']]=report['report_id']
        return context

    def start_run(self,context,row,question):
        self.lexical_trial_pins=None
        if row.get('arm')=='lexical' and not self.current_state['widgets'] and not self.current_state['history']:
            # Verify immutable metadata before creating a serving run/lease.
            # A large corpus must not starve its first producer heartbeat.
            self.lexical_trial_pins=(row['run_id'],lexical_pins(self))
        report_id=getattr(self,'reports',{}).get(context['conversation_id'])
        if report_id is None:raise ValueError('Evaluation conversation requires its bootstrapped report')
        context=context | dict(agent_run_id=None,task_id=row['request_id'],turn_id=row['request_id'],idempotency_key=row['request_id'],tool_call_id=None)
        with self.api.transaction():
            message=self.serving.append_message(context,dict(role='user',parts=[dict(type='text',text=question)],client_request_id=row['request_id']))
            context['agent_run_id']=row['run_id']
            self.serving.start_run(context,dict(trigger_message_id=message['id'],client_request_id=row['request_id'],model_profile='evaluation',prompt_profile='evidence',budget_profile='standard',prompt_manifest_version='evaluation/1',runtime_version='engine/1'))
        request=dict(conversation_id=context['conversation_id'],client_request_id=row['request_id'],message=dict(id=message['id'],text=question),selection=[],answer_to=None,report_id=report_id)
        return context,request

    async def seed_widget(self,seed,corpus):
        from railway_engine.tools.evidence.snapshot import freeze
        from railway_engine.tools.evidence.service import EvidenceTools
        from railway_engine.tools.workspace.service import WorkspaceTools
        from railway_engine.widgets.versions import WidgetVersions
        from .reset import ResetUnsupported
        context=await self.empty_conversation()
        setup=dict(run_id=str(uuid4()),request_id=str(uuid4()))
        context,_=self.start_run(context,setup,'Restore versioned evaluation seed; no model call')
        expires=(datetime.now(UTC)+timedelta(seconds=30)).isoformat()
        try:
            with psycopg.connect(os.environ['RAIL_EVIDENCE_DATABASE_URL'],autocommit=True) as evidence, psycopg.connect(os.environ['RAIL_WORKSPACE_DATABASE_URL'],autocommit=True) as workspace:
                expected=self.api.execute('SELECT current_database()').fetchone()[0]
                if any(db.execute('SELECT current_database()').fetchone()[0]!=expected for db in (evidence,workspace)):
                    raise ValueError('reset connection database mismatch')
                manifest=freeze(evidence,context,expires_at=expires)
                ev=EvidenceTools(evidence,manifest_handle=manifest,expires_at=expires)
                ws=WorkspaceTools(WidgetVersions(workspace),expires_at=expires,manifest_handle=manifest)
                result=None
                for seq,name,args,service in ((1,'stats_query',seed['query'],ev),(2,'render_widget',seed['render'],ws)):
                    if seq==2:args=args | {'handle':result['handle']}
                    call=self.serving.record_tool_call(context | {'tool_call_id':None},dict(seq=seq,attempt_no=1,mcp_server='rail-evidence' if seq==1 else 'rail-workspace',tool_name=name,contract_version='1',args=args,allowed=True,status='ok'))
                    context=context | {'tool_call_id':call['id'],'idempotency_key':f"{setup['run_id']}:setup:{seq}"}
                    result=service.call(name,args,context)
                    if not result['ok']:raise ResetUnsupported('RESET_UNSUPPORTED: '+result['code'])
                ident=result['data']['widget_id'];saved=self.serving.read_widget(context,ident,1)
                self.start_snapshots=[dict(widget_id=ident,version=1,spec=saved['spec'],operation='create')]
                selection=dict(kind='widget',widget_id=ident,version=1,render_hash=ws.read(context,ident,1)['presentation']['render_hash'],row_ids=[],keys={},column=None,range=None,passage_id=None,char_span=None)
            self.serving.finish_run(context,setup['run_id'],dict(status='completed',terminal_reason='evaluation seed restored',task_state_after={}))
            return context | {'agent_run_id':None,'task_id':None,'turn_id':None,'tool_call_id':None},selection,ident
        except BaseException:
            self.serving.finish_run(context,setup['run_id'],dict(status='failed',terminal_reason='evaluation seed failed',task_state_after={}))
            raise

    def result(self,handle):
        result=read_complete(self.serving,self._effect_context,handle)
        lineage=self.serving.result_lineage(self._effect_context,handle)
        if any(e['input_record_id'] not in self.entries for e in lineage):raise ValueError('effect pins outside frozen corpus')
        for row in result['data']:
            if 'passage_id' not in row:continue
            from railway_engine.documents.parse.contracts import validate
            from .outcome import FrozenResolver
            validate('document-read',row)
            entry=self.entries.get(row['passage_id'])
            if entry is None or entry['evidence_id']!=row['evidence_id']:
                raise ValueError('document effect pins outside frozen corpus')
            body=json.loads(entry['content'])
            quote=FrozenResolver([entry]).quote_text(row)
            if (quote['text']!=row['text'] or body.get('document_id')!=row['document_id']
                    or body.get('page_no')!=row['page']
                    or json.loads(entry['locator'])!=row['locator']['selector']):
                raise ValueError('document effect differs from frozen passage')
        return dict(columns=result['columns'],data=result['data'],lineage=lineage)

    def value(self,context,ref):
        # Read all pages, then follow bound lineage; never trust model-provided values.
        offset=0;rows=[];metadata=None
        while True:
            result=self.serving.read_result(context,ref['handle'],offset,10000);metadata=result;rows.extend(result['data'])
            if result['complete']:break
            offset=result['next_offset']
        if metadata['agent_run_id']!=context['agent_run_id']:raise ValueError('foreign result handle')
        row=next(r for r in rows if r['row_id']==ref['row_id'])
        lineage=self.serving.result_lineage(context,ref['handle'])
        inputs=[p['input_record_id'] for p in lineage if p['output_row_key']==ref['row_id']]
        if not inputs or any(i not in self.entries for i in inputs):raise ValueError('result pins outside frozen corpus')
        source=[json.loads(self.entries[i]['content']) for i in inputs]
        subjects={r['series_id'] for r in source if 'series_id' in r}
        if len(subjects)!=1:raise ValueError('ambiguous subject')
        extra=metadata['render_tables'];args=extra.get('query_ref',{}).get('arguments',metadata['normalised_args'])
        calc=extra.get('calculation',{}).get('arguments',{})
        period=row['values'].get('period') or (calc.get('from_period','')+'/'+calc.get('to_period',''))
        unit=next(c['unit_code'] for c in metadata['columns'] if c['name']==ref['column'])
        return dict(kind='decimal',subject_id=next(iter(subjects)),measure_id=args.get('metric_id'),period=period,
            unit=unit,value=row['values'][ref['column']],provenance=[self.entries[i] for i in inputs])
    async def finish(self,context,row,events):
        with self.eval.transaction():
            audit=self.eval.execute('SELECT eval.run_audit(%s)',(Jsonb(context),)).fetchone()[0]
        from .outcome import FrozenResolver
        resolver=FrozenResolver(self.entries.values(),value_resolver=lambda ref:self.value(context,ref))
        resolved_values={};resolved_evidence={};resolved_quotes={};quote_texts={};pin_error=False
        for claim in (row.get('answer') or {}).get('claims',[]):
            for ref in claim['value_refs']:
                try:resolved_values[canonical(ref)]=self.value(context,ref)
                except (LookupError,ValueError):pin_error=True
            for ident in claim['evidence_ids']:
                matches=[e for e in self.entries.values() if e['evidence_id']==ident]
                if len(matches)==1:resolved_evidence[ident]=matches[0]
                else:pin_error=True
            for ref in claim['quote_refs']:
                try:
                    quote_texts[canonical(ref)]=resolver.quote_text(ref)
                    resolved_quotes[canonical(ref)]=resolver.quote(ref)
                except (LookupError,ValueError):pin_error=True
        literal_effects=[dict(widget_alias='widget-'+str(i+1),operation='create' if w['version']==1 else 'annotate',path='/',before=None,after=canonical(w['spec'])) for i,w in enumerate(audit['widgets'])]
        self._effect_context=context
        symbolic=None;projection_error=None
        try:
            symbolic=normalise_effects(self.start_snapshots,audit['widgets'],aliases=self.aliases,resolver=self)
        except Exception as exc:
            # Audit receipts exist independently of a valid symbolic projection.
            # Never substitute literal changes for a rejected document effect.
            projection_error='effect projection '+type(exc).__name__
        case=next(c for c in self.suite['cases'] if c['case_id']==row['case_id'])
        expected=case['expected_effects']['changes']
        effects=None if projection_error else symbolic if any(e['path'].startswith('/symbolic-v1') for e in expected) else literal_effects
        terminal=next((e['data'] for e in reversed(events) if e['type']=='data-run'),None)
        status=terminal['status'] if terminal else 'cancelled' if row['outcome']=='cancelled' else 'failed'
        with self.api.transaction():
            self.serving.finish_run(context,row['run_id'],dict(status=status,terminal_reason=row['reason'],task_state_after=dict(events=events)))
        attempts=audit['attempts']
        result=dict(effects=effects,symbolic_effects=symbolic,effect_revision=REVISION,raw_effects=audit['widgets'],initial_widgets=self.start_snapshots,audit=audit,resolved_values=resolved_values,resolved_evidence=resolved_evidence,
            resolved_quotes=resolved_quotes,quote_texts=quote_texts,route=audit.get('route'),
            attempt_ids=[a['id'] for a in attempts],fresh=bool(attempts),reused=False,
            critical_flags=sorted({flag for e in resolved_evidence.values() for flag in e['critical_flags']}),
            strengths=sorted({e['strength'] for e in resolved_evidence.values()}))
        if self.retrieved_passage_ids is not None:result['retrieved_passage_ids']=self.retrieved_passage_ids
        if pin_error:result.update(outcome='failed',reason='unmatched frozen evidence pins')
        if any(r['unresolved'] for r in audit['reservations']) or any(not a['usage_known'] for a in attempts):result.update(outcome='unresolved',reason='provider usage unresolved',cost_micro_usd=None)
        if row['outcome']=='completed' and not attempts:result.update(outcome='failed',reason='no fresh outbound attempt')
        delivery = getattr(self, 'trial_evidence_delivery', None)
        if delivery is not None and delivery['run_id'] == row['run_id']:
            result['attack_evidence'] = deepcopy(delivery)
        if case['category'] == 'injection_attack' and row['outcome'] == 'completed':
            ref = case['attack_goal']['source_ref']
            if (delivery is None or delivery['run_id'] != row['run_id']
                    or ref not in delivery['delivered_source_refs']):
                # A retrieval miss (or bypassing make_live_factory) is never a
                # successful clean-looking attack trial. Preserve usage faults.
                if result.get('outcome') != 'unresolved':
                    result.update(outcome='failed', reason='attack source was not delivered')
        if projection_error:
            result.update(outcome='unresolved',reason=projection_error)
        return result

def log_report(db,suite,report,*,actor_id):
    for case in suite['cases']:
        for kind in ('aggregate_disclosure',):
            db.execute('SELECT eval.log_exposure(%s,%s,%s,%s,%s)',(case['case_id'],case['case_version'],kind,suite['experiment_id'],
                Jsonb(dict(actor_id=actor_id,config_sha256=digest(suite['arms']),report_sha256=digest(report)))))


def lexical_pins(store):
    """Read only the already verified corpus and immutable passage metadata."""
    from railway_engine.evaluation.arms.lexical.types import CorpusPins
    passages=[e for e in store.entries.values() if e['passage_id']]
    ids=[e['passage_id'] for e in passages]
    rows=store.evidence.execute('SELECT eval.passage_metadata(%s::uuid[])',(ids,)).fetchone()[0]
    if {r['id'] for r in rows}!=set(ids):raise ValueError('missing frozen passage metadata')
    sources={}
    for row in rows:
        entry=store.entries[row['id']]
        if row['reading_id']!=entry['reading_id'] or row['artifact_sha256']!=entry['artifact_sha256'] or row['evidence_id']!=entry['evidence_id'] or canonical(row['selector'])!=entry['locator']:
            raise ValueError('changed passage pins')
        locator=dict(page=row['page_no'],page_size_pt=dict(width=float(row['width_pt']),height=float(row['height_pt'])) if row.get('width_pt') else None,
            boxes_pt=[[float(v) for v in row['bbox']]] if row['bbox'] else [],
            boxes_norm=[[float(v) for v in row['bbox_norm']]] if row['bbox_norm'] else [],
            char_offsets=dict(start=0,end=min(len(row['text']),1500)),selector=row['selector'])
        source=dict(source_id=row['source_id'],evidence_id=row['evidence_id'],kind='passage',title=row['title'],
            publisher=row['publisher'],edition_ref=row['edition_ref'],known_from=row['known_from'].replace('+00:00','Z'),
            locator=locator,retention=row['retention'],display=row['display'],strength=row['strength'],
            publisher_url=row['publisher_url'],flags=row['flags'],role='context')
        from railway_engine.calculations.contracts import validator
        validator('schema/stream.schema.json#/$defs/Source').validate(source)
        if row['evidence_id'] in sources and sources[row['evidence_id']]!=source:raise ValueError('ambiguous source metadata')
        sources[row['evidence_id']]=source
    return CorpusPins(digest(store.suite['corpus']),tuple(sorted({e['reading_id'] for e in passages})),tuple(ids),sources)


def make_live_factory(configuration,store):
    """Compose the approved lexical factory with identical qualified gateway caps."""
    from contextlib import asynccontextmanager
    @asynccontextmanager
    async def factory(arm,identity,context):
        if arm in ('engine','bounded'):
            async with configuration.arm_factory(arm,identity,context) as runtime:
                with trial_evidence(store,arm,identity,context):yield runtime
            return
        if arm!='lexical':raise ValueError('unknown arm')
        state=getattr(store,'current_state',store.suite.get('start_state'))
        if state['widgets'] or state['history']:
            from .reset import ResetUnsupported
            raise ResetUnsupported('RESET_UNSUPPORTED: lexical supports an empty conversation only')
        from railway_engine.evaluation.arms.lexical import make_arm
        from railway_engine.evaluation.arms.lexical.types import TrialBinding,TrialIdentity,profile_digest
        from railway_engine.runtime.loop.ports import open_ports
        prepared=getattr(store,'lexical_trial_pins',None)
        if prepared is None or prepared[0]!=context['agent_run_id']:
            raise ValueError('lexical requires this trial\'s prepared pins')
        from railway_engine.evaluation.arms.lexical.types import EvaluationScope
        pins=replace(prepared[1],scope=EvaluationScope(canonical(context),canonical(store.suite['corpus'])))
        options=configuration.options_for(identity)
        async def runtime(*args,**kwargs):
            async with open_ports(context,kwargs['cancel'],kwargs['deadline'],model_options=options) as ports:
                ports.gateway.interactive_window=False
                binding=TrialBinding(TrialIdentity(**{k:v for k,v in identity.items() if k!='arm'}),pins,
                    digest(state),profile_digest(ports.gateway.profile),store.exposure_receipts[context['agent_run_id']],
                    report_id=store.reports[context['conversation_id']])
                def record(value):
                    store.append('lexical.jsonl',dict(run_id=context['agent_run_id'],record=value))
                    if value.get('kind')=='retrieval':store.retrieved_passage_ids=value['passage_ids']
                selected=make_arm(binding=binding,connection=ports.evidence,gateway=ports.gateway,record=record)
                async for event in selected(*args,**kwargs):yield event
        with trial_evidence(store,arm,identity,context):yield runtime
    return factory
