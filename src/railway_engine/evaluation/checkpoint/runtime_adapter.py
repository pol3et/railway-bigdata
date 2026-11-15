"""Browser runtime binding; host admission and results use the merged serving API."""
import json
from psycopg.types.json import Jsonb
from railway_engine.db.serving import ServingStore
from railway_engine.review import canonical, digest
from railway_engine.runtime.loop import run_turn
from .runner import Journal, utc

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
    def prepare(self,suite,schedule):
        mutable=self.evidence.execute("SELECT bool_or(has_function_privilege(role_name,p.oid,'EXECUTE')) FROM unnest(ARRAY['acq_writer','doc_writer']) AS role_name CROSS JOIN pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='core' AND p.proname IN ('publish_reading','publish_reading_json')").fetchone()[0]
        if mutable:raise ValueError('canonical publication must be disabled in the restored evaluation database')
        self.suite=suite
        super().prepare(suite,schedule)
        # No production publication rights are granted to the evaluation reader.
        # A snapshot mismatch is a measurement failure before any model call.
        self.entries={e['record_id'] or e['passage_id']:e for e in suite['corpus']['entries']}
    def expose(self,case,kind,ref,row):
        details=dict(actor_id=self.actor_id,config_sha256=row['config_sha256'],report_sha256=None)
        with self.eval.transaction():
            self.eval.execute('SELECT eval.log_exposure(%s,%s,%s,%s,%s)',(case['case_id'],case['case_version'],kind,ref,Jsonb(details)))
    async def begin(self,row,question,state):
        if state['widgets'] or state['history']:raise ValueError('unsupported starting state')
        with self.evidence.transaction():
            current=self.evidence.execute('SELECT eval.snapshot(%s::uuid[])',(list(self.entries),)).fetchone()[0]
        if current['entries']!=self.suite['corpus']['entries'] or current['catalogue_ids']!=self.suite['corpus']['catalogue_ids']:
            raise ValueError('frozen corpus differs from restored evaluation database')
        context=dict(workspace_id=self.workspace_id,user_id=self.actor_id,conversation_id=None,agent_run_id=None,
            task_id=row['request_id'],turn_id=row['request_id'],tool_call_id=None,idempotency_key=row['request_id'],origin='chat',
            base_version=None,task=None,source_asof=self.suite['corpus']['source_asof'],system_asof=self.suite['corpus']['system_asof'])
        with self.api.transaction():
            context['conversation_id']=str(self.serving.create_conversation(context,'Evaluation '+row['run_id']))
            message=self.serving.append_message(context,dict(role='user',parts=[dict(type='text',text=question)],client_request_id=row['request_id']))
            context['agent_run_id']=row['run_id']
            self.serving.start_run(context,dict(trigger_message_id=message['id'],client_request_id=row['request_id'],model_profile='evaluation',prompt_profile='evidence',budget_profile='standard',prompt_manifest_version='evaluation/1',runtime_version='engine/1'))
        request=dict(conversation_id=context['conversation_id'],client_request_id=row['request_id'],message=dict(id=message['id'],text=question),selection=[],answer_to=None,report_id=None)
        return context,request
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
        resolved_values={};resolved_evidence={};pin_error=False
        for claim in (row.get('answer') or {}).get('claims',[]):
            for ref in claim['value_refs']:
                try:resolved_values[canonical(ref)]=self.value(context,ref)
                except (LookupError,ValueError):pin_error=True
            for ident in claim['evidence_ids']:
                matches=[e for e in self.entries.values() if e['evidence_id']==ident]
                if len(matches)==1:resolved_evidence[ident]=matches[0]
                else:pin_error=True
        effects=[dict(widget_alias='widget-'+str(i+1),operation='create' if w['version']==1 else 'annotate',path='/',before=None,after=canonical(w['spec'])) for i,w in enumerate(audit['widgets'])]
        terminal=next((e['data'] for e in reversed(events) if e['type']=='data-run'),None)
        status=terminal['status'] if terminal else 'cancelled' if row['outcome']=='cancelled' else 'failed'
        with self.api.transaction():
            self.serving.finish_run(context,row['run_id'],dict(status=status,terminal_reason=row['reason'],task_state_after=dict(events=events)))
        attempts=audit['attempts']
        result=dict(effects=effects,resolved_values=resolved_values,resolved_evidence=resolved_evidence,
            attempt_ids=[a['id'] for a in attempts],fresh=bool(attempts),reused=False,
            critical_flags=sorted({flag for e in resolved_evidence.values() for flag in e['critical_flags']}),
            strengths=sorted({e['strength'] for e in resolved_evidence.values()}))
        if pin_error:result.update(outcome='failed',reason='unmatched frozen evidence pins')
        if any(not a['usage_known'] for a in attempts):result.update(outcome='unresolved',reason='provider usage unresolved',cost_micro_usd=None)
        if row['outcome']=='completed' and not attempts:result.update(outcome='failed',reason='no fresh outbound attempt')
        return result

def log_report(db,suite,report,*,actor_id):
    for case in suite['cases']:
        for kind in ('aggregate_disclosure',):
            db.execute('SELECT eval.log_exposure(%s,%s,%s,%s,%s)',(case['case_id'],case['case_version'],kind,suite['experiment_id'],
                Jsonb(dict(actor_id=actor_id,config_sha256=digest(suite['arms']),report_sha256=digest(report)))))
