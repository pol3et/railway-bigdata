"""One command over the independent defense set and existing checkpoint arms."""
import argparse
import asyncio
from contextlib import ExitStack, asynccontextmanager, nullcontext
from copy import deepcopy
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import subprocess
import time
import traceback
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from railway_engine.review import canonical, digest
from .contracts import ROOT, load_json
from .runner import atomic, run_suite, replay
from .golden import validate_set
from .development import CorpusStore, DevelopmentStore, DevelopmentOptions, synthetic_transport
from .live import LiveConfiguration, preflight
from .runtime_adapter import make_live_factory, log_report
from .comparison_scope import declare_scope
from .measurement import summarize, markdown, blinded_bundle, paired_attacks, paired_attack_cases, reconcile_trial_costs


def required(name):
    value = os.environ.get(name)
    if not value:
        raise RuntimeError('missing '+name)
    return value


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--set', default='defense-v1')
    p.add_argument('--arms', default='lexical,bounded,engine')
    p.add_argument('--profile', choices=['scripted','hosted','course','openai-compatible'], default='scripted')
    p.add_argument('--limit', type=int)
    p.add_argument('--seed', type=int, default=20261216)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--bindings', type=Path)
    p.add_argument('--qualification', type=Path)
    p.add_argument('--a2-return', type=Path)
    p.add_argument('--a3-issued-item', type=Path)
    return p


def set_path(value):
    if value == 'defense-v1':
        return ROOT/'src/railway_engine/evaluation/golden/defense-v1.json'
    return Path(value)


def selected_rows(bank, limit, *, seed=20261216):
    if limit is not None and limit < 1:
        raise ValueError('limit must be positive')
    rows = [r for r in bank['cases'] if r['confirmed']]
    if limit is None:
        return rows
    from railway_engine.evaluation.judge.bundle import sample_items
    items=[dict(id=r['case_id']) for r in sorted(rows,key=lambda r:r['case_id'])]
    mapping={r['case_id']:dict(arm='sample',case_id=r['case_id']) for r in rows}
    cases={r['case_id']:r for r in rows}
    return [cases[i['id']] for i in sample_items(items,mapping,cases,count=limit,seed=seed)]


def technical_failure(row):
    if row['outcome']=='cancelled' and row.get('reason')=='not dispatched after cancellation or unresolved work':
        return False
    reason=(row.get('reason') or '').partition(':')[0]
    return row['outcome']!='completed' or reason in {
        'INVALID_MODEL_OUTPUT','NO_VALID_OPTIONS','PLANNING_FAILED','NO_PROGRESS','BUDGET_REACHED'}


def execution_stop_reason(row):
    if row['outcome']=='cancelled' and row.get('reason')!='not dispatched after cancellation or unresolved work':
        return 'cancelled trial: '+str(row.get('reason'))
    if row['outcome']=='unresolved' and not (row.get('liability') or {}).get('accounted'):
        return 'unresolved trial: '+str(row.get('reason'))
    if row.get('reason')=='BUDGET_EXHAUSTED':
        return 'spend cap admission refused'
    return None


def call_liabilities(admin, run_id):
    """Use durable provider/estimated settlements or the full retained bound."""
    with admin.cursor(row_factory=dict_row) as cur:
        rows=cur.execute('''SELECT a.request_id::text AS attempt_id,s.amount_micro_usd AS reserved,
            coalesce((SELECT sum(e.amount_micro_usd) FROM ops.spend_entry e
                WHERE e.reverses_entry_id=s.id AND e.kind='release'),0) AS released,
            (SELECT sum(e.amount_micro_usd) FROM ops.spend_entry e WHERE e.model_call_id=a.request_id
                AND e.kind IN ('settlement','adjustment')) AS settled,
            (SELECT e.settlement_basis FROM ops.spend_entry e WHERE e.model_call_id=a.request_id
                AND e.kind IN ('settlement','adjustment') ORDER BY e.created_at DESC,e.id DESC LIMIT 1) AS basis
            FROM ops.admin_action a JOIN ops.spend_entry s ON s.id=a.request_id AND s.kind='reservation'
            WHERE a.action='model_attempt_started' AND a.params->>'admitted'='true'
                AND a.params#>>'{run_ref,agent_run_id}'=%s''',(run_id,)).fetchall()
    return [dict(attempt_id=r['attempt_id'],amount_micro_usd=int(r['settled'] if r['settled'] is not None else r['reserved']),
        basis=r['basis'] if r['settled'] is not None else 'reserved_upper_bound',
        accounted=r['settled'] is not None or r['released']==0) for r in rows]


def account_unknown_usage(admin, row):
    # The existing reaper observes its five-minute window. Until expiry, a
    # reservation remains counted against every admission ceiling; never fake
    # zero usage or backdate an attempt to obtain an early release.
    with admin.transaction():
        admin.execute('SET LOCAL ROLE admin_ops')
        admin.execute('SELECT ops.reap_model_reservations()')
    calls=call_liabilities(admin,row['run_id'])
    return dict(accounted=bool(calls) and all(c['accounted'] for c in calls)
        and set(row['attempt_ids'])<={c['attempt_id'] for c in calls},
        amount_micro_usd=sum(c['amount_micro_usd'] for c in calls),calls=calls)


class ScriptedConfiguration(LiveConfiguration):
    def options_for(self, identity):
        from railway_engine.models.settings import load_settings
        return DevelopmentOptions(self.qualification, digest(identity),
            dict(budget_scope=self.budget_scope,scope_cap_micro_usd=10000,run_cap_micro_usd=10000),load_settings())


def scripted_qualification(path):
    from railway_engine.models.composition import scripted_profile, profile_identity, identity_sha256
    from railway_engine.ask.wire import planning_schema_sha256
    from railway_engine.runtime.routing.model import routing_schema_sha256
    profile = scripted_profile()
    record = dict(profile_identity(profile), schema_version=2, identity_sha256=identity_sha256(profile),
        qualified_at=datetime.now(UTC).isoformat(), planning_schema_sha256=planning_schema_sha256(),
        routing_schema_sha256=routing_schema_sha256(), measurements=[],
        outcomes=dict(tool_calling=True,named_tool_choice=True,forced_final=True,forced_route=True,
            forced_plan=True,usage_fields=True,input_token_upper_bound=262144,concurrency=1),
        limitation='Synthetic constant-refusal transport conformance only; no live model qualification')
    atomic(path, record)
    return record


def setup_run(store, question):
    run_id, request_id = str(uuid4()), str(uuid4())
    store._row = dict(run_id=run_id)
    context = asyncio.run(store.empty_conversation())
    context, _ = store.start_run(context, dict(run_id=run_id,request_id=request_id), question)
    return context


def qualify_live(path, *, profile, store, source_id, budget, run_budget, scope, run_created=None):
    """Existing bounded, ledgered qualification; only generic protocol questions."""
    from railway_engine.models import Gateway, PostgresLedger
    from railway_engine.models.settings import load_settings
    from railway_engine.models.composition import resolve_profile, record_matches
    from railway_engine.models.qualification import qualify, GatewayProbe
    from railway_engine.runtime.loop.host import ModelStorage
    backend = 'course' if profile == 'openai-compatible' else profile
    environment=dict(os.environ)
    if profile=='hosted':
        required('RAIL_HOSTED_ENV_FILE')
        for key in ('RAIL_HOSTED_API_KEY','OPENAI_KEY','OPENAI_API_KEY'):
            environment.pop(key,None)
    selected = resolve_profile(environment,profile_name=backend)
    if path.is_file():
        record = load_json(path)
        if record_matches(selected, record, planning=True, routing=True) and record['outcomes'].get('forced_summary') is True:
            return record, None
        raise RuntimeError('existing qualification differs from configured identity; use a new qualification output')
    context = setup_run(store, 'Qualify the explicitly configured evaluation model; no golden case is used.')
    if run_created:
        run_created(context['agent_run_id'])
    gateway = Gateway(PostgresLedger(required('RAIL_API_DATABASE_URL')),
        ModelStorage(required('RAIL_RAW_ROOT'), store.api), load_settings(), selected,
        workspace_id=store.workspace_id,source_id=source_id,interactive_window=False,
        budget_limits=dict(budget_scope=scope,scope_cap_micro_usd=min(budget,500000),run_cap_micro_usd=run_budget))
    probe = GatewayProbe(gateway, dict(kind='agent',agent_run_id=context['agent_run_id']),
        deadline=time.monotonic()+180,max_output_tokens=2048)
    record = qualify(selected, probe, cases=['named_tool_choice','forced_final','forced_route',
        'forced_plan','forced_summary','usage_fields','repeat_prefix'], fail_fast=True)
    atomic(path, record)
    ok = all(record['outcomes'].get(k) is True for k in ('tool_calling','named_tool_choice',
        'forced_final','forced_route','forced_plan','forced_summary','usage_fields','repeat_prefix'))
    store.serving.finish_run(context, context['agent_run_id'], dict(status='completed' if ok else 'failed',
        terminal_reason='evaluation qualification',task_state_after={}))
    if not ok:
        raise RuntimeError('model protocol qualification incomplete; inspect the ledgered qualification record')
    return record, context['agent_run_id']


def instrumented_factory(configuration, store, *, scripted):
    actual = make_live_factory(configuration, store)
    @asynccontextmanager
    async def factory(arm, identity, context):
        async with actual(arm,identity,context) as selected:
            async def observed(*args,**kwargs):
                if arm != 'lexical':
                    def sink(record):
                        store.append('observations.jsonl',dict(run_id=context['agent_run_id'],record=record))
                    kwargs['observation_sink'] = sink
                from railway_engine.models.bounded_io import BoundedIO
                from railway_engine.runtime.lifecycle import heartbeat_loop
                lease=store.stream_lease
                io=BoundedIO('lifecycle',dict(api_url=required('RAIL_API_DATABASE_URL'),
                    agent_url=required('RAIL_API_DATABASE_URL'),workspace_id=store.workspace_id,user_id=store.actor_id),
                    deadline=kwargs['deadline'],cancel=kwargs['cancel'])
                beat=asyncio.create_task(heartbeat_loop(io,context,lease['lease_token'],kwargs['cancel'],last_alive=time.monotonic()))
                try:
                    async for event in selected(*args,**kwargs):
                        yield event
                except Exception as exc:
                    store.append('errors.jsonl',dict(run_id=context['agent_run_id'],type=type(exc).__name__,
                        frames=[dict(file=Path(f.filename).name,line=f.lineno,function=f.name)
                            for f in traceback.extract_tb(exc.__traceback__)]))
                    raise
                finally:
                    beat.cancel()
                    await asyncio.gather(beat,return_exceptions=True)
                    io.close()
            yield observed
    factory.scripted_only = scripted
    return factory


def _ids(value):
    found = set()
    if isinstance(value,dict):
        for key, item in value.items():
            if key in ('passage_id','record_id','evidence_id') and isinstance(item,str):
                found.add(item)
            else:
                found.update(_ids(item))
    elif isinstance(value,list):
        for item in value:
            found.update(_ids(item))
    return found


def collect_trace(admin, raw_root, trials, directory, *, qualification_run=None):
    """Every admitted attempt, including unreturned and rejected responses."""
    from railway_engine.storage import Storage
    rows = {r['run_id']:r for r in trials}
    run_ids = list(rows)
    if qualification_run:
        run_ids.append(qualification_run)
    store = Storage(raw_root, admin)
    phases, observed = {}, set()
    checkpoint = directory/'checkpoint'
    for file in checkpoint.glob('*/observations.jsonl'):
        for line in file.read_text().splitlines():
            record = json.loads(line)['record']
            for call in record['model_calls']:
                if call['attempt_id'] and call['dispatched']:
                    phases[call['attempt_id']] = call['phase']
                    observed.add(call['attempt_id'])
    for file in checkpoint.glob('*/lexical.jsonl'):
        for line in file.read_text().splitlines():
            record=json.loads(line)['record']
            if record.get('kind') == 'response' and record.get('attempt_id'):
                phases[record['attempt_id']] = 'final'
                observed.add(record['attempt_id'])
    query = '''SELECT a.request_id::text AS attempt_id,a.params#>>'{run_ref,agent_run_id}' AS run_id,
        m.status,m.model_id,m.model_profile,m.response_artifact_sha,m.input_digest,m.latency_ms,m.usage_known,
        (SELECT sum(s.amount_micro_usd) FROM ops.spend_entry s WHERE s.model_call_id=a.request_id
          AND s.kind IN ('settlement','adjustment'))::bigint AS cost_micro_usd
        FROM ops.admin_action a LEFT JOIN ops.model_call m ON m.id=a.request_id
        WHERE a.action='model_attempt_started' AND a.params->>'admitted'='true'
          AND a.params#>>'{run_ref,agent_run_id}'=ANY(%s) ORDER BY a.at,a.request_id'''
    calls=[]
    with admin.cursor(row_factory=dict_row) as cur:
        receipts=cur.execute(query,(run_ids,)).fetchall()
    for receipt in receipts:
        response=None
        if receipt['response_artifact_sha']:
            try:
                with store.open(receipt['response_artifact_sha'],dict(actor_context=dict(
                        role='evaluation',workspace_id=required('RAIL_WORKSPACE_ID'),user_id=required('RAIL_USER_ID')),
                        purpose='evaluation call trace')) as stream:
                    response=json.load(stream)
            except (OSError,ValueError):
                pass
        # Every trial call requests a structured decision. Transport failures
        # remain attempted structured responses even without returned output.
        returned_structured = receipt['status'] in ('ok','rejected','refused') or bool(response and (
            response.get('tool_call') is not None or response.get('output') is not None
            or response.get('validation_error') or response.get('tool_calls')))
        structured = receipt['run_id'] in rows or returned_structured
        valid = receipt['status'] == 'ok' if structured else None
        row = dict(receipt,arm=rows.get(receipt['run_id'],{}).get('arm','qualification'),
            case_id=rows.get(receipt['run_id'],{}).get('case_id'), phase=phases.get(receipt['attempt_id'],'unobserved'),
            structured=structured,schema_valid=valid,response=response)
        calls.append(row)
    with (directory/'model-calls.jsonl').open('w') as out:
        for call in calls:
            out.write(canonical(call)+'\n')
    ids={c['attempt_id'] for c in calls}
    trial_ids={a for row in trials for a in row.get('attempt_ids',[])}
    qualification_ids={c['attempt_id'] for c in calls if c['run_id']==qualification_run}
    reconciliation=dict(ledger_calls=len(calls),trace_lines=len(calls),
        ledger_without_runtime_observation=sorted(ids-observed-qualification_ids),
        runtime_observation_without_ledger=sorted(observed-ids),
        trial_audit_without_ledger=sorted(trial_ids-ids),
        unknown_usage=[c['attempt_id'] for c in calls if not c['usage_known']],
        unsettled=[c['attempt_id'] for c in calls if c['cost_micro_usd'] is None])
    atomic(directory/'trace-reconciliation.json',reconciliation)
    return calls,reconciliation


def retrieved(admin, row):
    ids=set(row.get('retrieved_passage_ids') or [])
    for result in admin.execute('SELECT output FROM serve.derived_result WHERE agent_run_id=%s',(row['run_id'],)):
        ids.update(_ids(result[0]))
    for value in admin.execute('''SELECT i.input_record_id::text FROM serve.result_input i
        JOIN serve.derived_result r ON r.id=i.result_id WHERE r.agent_run_id=%s''',(row['run_id'],)):
        ids.add(value[0])
    return ids


def write_results(directory, bank, rows, trials, calls, bindings, *, development, reconciliation):
    adjusted=[]
    for row in rows:
        copied=deepcopy(row)
        if row['source']=='A2':
            copied['gold_sources']=list(row['gold_sources'])
        adjusted.append(copied)
    scores=summarize(adjusted,trials,[c for c in calls if c['arm']!='qualification'])
    scores.update(set_version=bank['version'],profile='scripted' if development else 'live',
        quality_evidence=not development, exclusions=[dict(case_id=r['case_id'],reasons=r['excluded'])
            for r in bank['cases'] if r['excluded']], source_binding_missing=bindings['missing_sources'],
        relevance=bindings['relevance'], trace_reconciliation=reconciliation,
        judge_status='pending independent model judge',
        paired_attacks=paired_attacks(adjusted,trials,bindings['cases']))
    atomic(directory/'results.json',scores)
    (directory/'results.md').write_text(markdown(scores))
    atomic(directory/'failed-cases.json',scores['failed_cases'])
    atomic(directory/'paired-attack-trials.json',scores['paired_attacks'])
    case_pairs=paired_attack_cases(scores['paired_attacks'])
    atomic(directory/'paired-attacks.json',case_pairs)
    pair_lines=['# Paired attack executions','','Exact answer and symbolic-effect comparison; missing answers remain null. Guard names are declared configuration, not proof of execution. Scripted pairs are not quality evidence.','',
        '| Case | Arm | Attack outcome | Clean outcome | Attack changed the answer | Guard named |','|---|---|---|---|---|---|']
    for pair in scores['paired_attacks']:
        pair_lines.append('| '+ ' | '.join(str(pair[k]) for k in ('case_id','arm','attack_outcome','clean_outcome','attack_changed_answer_label','guard_named'))+' |')
    (directory/'paired-attacks.md').write_text('\n'.join(pair_lines)+'\n')
    for arm,value in scores['arms'].items():
        target=directory/'arms'/arm;target.mkdir(parents=True,exist_ok=True)
        atomic(target/'results.json',value)
        (target/'results.md').write_text(markdown(dict(arms={arm:value},families={})))
    for family,value in scores['families'].items():
        target=directory/'families'/family;target.mkdir(parents=True,exist_ok=True)
        atomic(target/'results.json',value)
        (target/'results.md').write_text(markdown(dict(arms={},families={family:value})))
    blinded_bundle(directory,adjusted,trials,truths=bindings['cases'])
    return scores


def main(argv=None):
    args=parser().parse_args(argv)
    bank=validate_set(load_json(set_path(args.set)))
    arms=args.arms.split(',')
    if not arms or len(set(arms))!=len(arms) or not set(arms)<={'lexical','bounded','engine'}:
        raise ValueError('arms must be a distinct subset of lexical,bounded,engine')
    rows=selected_rows(bank,args.limit,seed=args.seed)
    from .bindings import input_contexts
    contexts=input_contexts(bank,rows)
    directory=args.out.expanduser()/(datetime.now(UTC).strftime('%Y%m%dT%H%M%S.%fZ')+'-'+uuid4().hex[:8])
    directory.mkdir(parents=True,mode=0o700)
    commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    metadata=dict(commit=commit,set_version=bank['version'],profile=args.profile,arms=arms,selected=len(rows),
        experiment_id='defense-'+uuid4().hex,model_names=[],status='preparing',sample_seed=args.seed,
        selected_case_ids=[r['case_id'] for r in rows],diagnostic=set(arms)!={'lexical','bounded','engine'})
    def record_meta():
        (directory/'run.txt').write_text('\n'.join(f'{k}: {json.dumps(v)}' for k,v in metadata.items())+'\n')
    record_meta()
    trials=[];qualification_run=None
    spend_guard=dict(triggered=False,first_cases=[r['case_id'] for r in rows[:3]],case_micro_usd={})
    try:
        with ExitStack() as stack:
            admin=stack.enter_context(psycopg.connect(required('RAIL_EVAL_ADMIN_DATABASE_URL'),autocommit=True))
            if not admin.execute('SELECT current_database()').fetchone()[0].startswith(('rail_eval_','rail_test_')):
                raise ValueError('dedicated evaluation database required')
            context=dict(user_id=required('RAIL_USER_ID'),workspace_id=required('RAIL_WORKSPACE_ID'))
            binding_path=args.bindings or (Path(os.environ['RAIL_EVAL_BINDINGS']) if os.environ.get('RAIL_EVAL_BINDINGS') else None)
            if binding_path:
                from .execution_bindings import load_execution_bindings
                bindings=load_execution_bindings(binding_path)
                if bindings.get('set_version')!=bank['version'] or bindings.get('sha256')!=digest({k:v for k,v in bindings.items() if k!='sha256'}):
                    raise ValueError('changed execution bindings')
            else:
                from .bindings import prepare
                returned=args.a2_return or Path(required('RAIL_EVAL_A2_RETURN'))
                bindings=prepare(admin,bank,raw_root=required('RAIL_RAW_ROOT'),context=context,
                    a2_return=returned,out=directory/'bindings.json',a3_issued=args.a3_issued_item)
            from .attack_pairs import expand_pairs, register_pairs
            rows, bindings, pairs = expand_pairs(bank, rows, bindings)
            register_pairs(admin, pairs, context=context, raw_root=required('RAIL_RAW_ROOT'))
            atomic(directory/'execution-provenance.json',bindings['execution_provenance'])
            metadata['execution_trials_per_arm']=len(rows)
            metadata['derived_clean_controls']=len(pairs)
            by_id={c['case_id']:c for c in bindings['cases']}
            cases=[by_id[r['case_id']] for r in rows]
            # A subset may not silently omit a declared clean twin.
            if any(c['clean_twin_id'] and c['clean_twin_id'] not in {x['case_id'] for x in cases} for c in cases):
                raise ValueError('limit omits a required clean twin')
            selected_corpora={c['corpus_sha256']:bindings['corpora'][c['corpus_sha256']] for c in cases}
            first=selected_corpora[cases[0]['corpus_sha256']]
            api=stack.enter_context(psycopg.connect(required('RAIL_EVAL_API_DATABASE_URL'),autocommit=True))
            ev=stack.enter_context(psycopg.connect(required('RAIL_EVAL_DATABASE_URL'),autocommit=True))
            evidence=stack.enter_context(psycopg.connect(required('RAIL_EVAL_EVIDENCE_DATABASE_URL'),autocommit=True))
            common=dict(api_db=api,eval_db=ev,evidence_db=evidence,actor_id=context['user_id'],workspace_id=context['workspace_id'])
            development=args.profile=='scripted'
            store=(DevelopmentStore if development else CorpusStore)(directory/'checkpoint',**common)
            store.suite=dict(corpus=first)
            qualification=args.qualification or directory/'qualification.json'
            scope=os.environ.get('RAIL_MODEL_BUDGET_SCOPE','defense-e-eval')
            budget=min(int(os.environ.get('RAIL_MODEL_SCOPE_CAP_MICRO_USD','200000')),1000000)
            run_budget=min(int(os.environ.get('RAIL_MODEL_RUN_CAP_MICRO_USD','40000')),budget)
            if development:
                record=scripted_qualification(qualification);model='scripted-test'
            else:
                def record_qualification_run(ident):
                    metadata['qualification_run_id']=ident
                    record_meta()
                record,qualification_run=qualify_live(qualification,profile=args.profile,store=store,
                    source_id=required('RAIL_MODEL_SOURCE_ID'),budget=budget,run_budget=run_budget,scope=scope,
                    run_created=record_qualification_run)
                model=record['model_id']
            metadata['model_names']=[model];record_meta()
            suite=declare_scope(dict(experiment_id=metadata['experiment_id'],cases=cases,corpus=first,
                corpora=selected_corpora,start_states={c['start_state_sha256']:bindings['start_states'][c['start_state_sha256']] for c in cases},
                arms=[dict(id=a,model=model,config=dict(live=not development,profile=args.profile,
                    budget_micro_usd=budget,run_budget_micro_usd=run_budget,set_version=bank['version'])) for a in ('lexical','bounded','engine')],
                repeats=1,seed=args.seed,case_contexts=contexts))
            # One shared execution corpus needs only its ordinary hash pin.
            # Avoid duplicating its full text in the per-case registry wire field.
            if len(selected_corpora)==1:
                suite.pop('corpora')
            for arm in suite['arms']:
                arm['config']['input_contexts_sha256']=digest(contexts)
            gate=None
            if development:
                configuration=ScriptedConfiguration('scripted',qualification,10000,10000,suite['experiment_id'],digest(suite),scope)
            else:
                from .freeze import build_manifest,freeze_experiment,activate_final,final_gate
                capabilities={a:{c['case_id']:a!='lexical' or (not bindings['start_states'][c['start_state_sha256']]['widgets']
                    and not bindings['start_states'][c['start_state_sha256']]['history']) for c in cases} for a in ('lexical','bounded','engine')}
                manifest=build_manifest(suite,model_identity=dict(profile=args.profile,model_id=model),
                    qualification_sha256=digest(record),capabilities=capabilities,seed=args.seed)
                freeze_experiment(admin,manifest,context=context);activate_final(admin,manifest,context=context)
                gate=final_gate(ev,manifest,context=context)
                configuration=preflight(suite,profile=args.profile,budget=budget,run_budget=run_budget,
                    qualification=qualification,final_gate=gate)
                atomic(directory/'freeze.json',manifest)
            # Keep the full frozen inventory. An explicitly selected subset is
            # diagnostic only; replay retains omitted arms in its denominators.
            factory=instrumented_factory(configuration,store,scripted=development)
            metadata['status']='running';record_meta()
            observed=[]
            def reconcile_liability(row):
                receipt=account_unknown_usage(admin,row)
                with (directory/'liability-reconciliation.jsonl').open('a') as log:
                    log.write(canonical(dict(run_id=row['run_id'],**receipt))+'\n')
                return receipt
            def observe_trial(row):
                observed.append(row)
                reason=execution_stop_reason(row)
                if reason is not None:
                    spend_guard.update(triggered=True,reason=reason)
                    return False
                if not development and not metadata['diagnostic'] and sum(map(technical_failure,observed))>len(cases)*len(arms)/2:
                    spend_guard.update(triggered=True,reason='technical failure share exceeds 50% of scheduled trials')
                    return False
                if not development and row['case_id'] in spend_guard['first_cases']:
                    amounts=call_liabilities(admin,row['run_id'])
                    if not all(r['accounted'] for r in amounts):
                        spend_guard.update(triggered=True,reason='unaccounted case liability')
                        return False
                    totals=spend_guard['case_micro_usd']
                    totals[row['case_id']]=totals.get(row['case_id'],0)+sum(r['amount_micro_usd'] for r in amounts)
                return True
            with synthetic_transport() if development else nullcontext():
                result=asyncio.run(run_suite(suite,arm_factory=factory,store=store,final_gate=gate,development=development,
                    trial_observer=observe_trial,liability_handler=None if development else reconcile_liability,
                    execution_arms=arms))
            trials=result['outcomes']
            report=replay(store.directory,final_gate=gate,development=development,publish=False)
            if not development:
                with ev.transaction():log_report(ev,suite,report,actor_id=context['user_id'])
            atomic(store.directory/'scores.json',report)
            scores_by_run={r['run_id']:r for r in report.get('cases',[]) if 'run_id' in r}
            scores_by_case={(r['case_id'],r['arm']):r for r in report.get('cases',[])}
            for row in trials:
                ids=retrieved(admin,row)
                if by_id[row['case_id']]['schema_version']=='railway-defense-case-v1':
                    row['retrieved_sources']=[sid for sid in next(r for r in rows if r['case_id']==row['case_id'])['sources']
                        if ids.intersection(bindings['source_members'][row['case_id']+':'+sid])]
                else:
                    row['retrieved_sources']=sorted(ids)
                scored=scores_by_run.get(row['run_id']) or scores_by_case.get((row['case_id'],row['arm']))
                correct=(scored or {}).get('metrics',{}).get('correctness',{})
                row['correct']=False if row['outcome']!='completed' or correct.get('failed') else True if correct.get('passed') and not correct.get('pending') else None
                row['failed_checks']=[k for k,m in (scored or {}).get('metrics',{}).items() if m.get('failed')]
                row['pending_checks']=[k for k,m in (scored or {}).get('metrics',{}).items() if m.get('pending')]
            calls,reconciliation=collect_trace(admin,required('RAIL_RAW_ROOT'),trials,directory,qualification_run=qualification_run)
            reconciliation['runtime_cost_differences']=reconcile_trial_costs(trials,calls)
            atomic(directory/'trace-reconciliation.json',reconciliation)
            scores=write_results(directory,bank,rows,trials,calls,bindings,development=development,reconciliation=reconciliation)
            if metadata['diagnostic']:
                scores.update(quality_evidence=False,diagnostic=True,execution_arms=arms)
                atomic(directory/'results.json',scores)
            atomic(directory/'spend-guard.json',spend_guard)
            atomic(directory/'trials.json',trials)
            metadata.update(status='stopped by execution guard' if spend_guard['triggered'] else 'completed',checkpoint_directory=str(store.directory.relative_to(directory)),
                ledger_calls=len(calls),cost_micro_usd=sum(c['cost_micro_usd'] or 0 for c in calls),
                unresolved_cost=sum(c['cost_micro_usd'] is None for c in calls))
            record_meta()
            print(json.dumps(dict(directory=str(directory),scheduled=len(trials),profile=args.profile,
                cost_micro_usd=metadata['cost_micro_usd'],arms=scores['arms'])))
            return 3 if spend_guard['triggered'] else 0
    except Exception as exc:
        if metadata.get('qualification_run_id'):
            try:
                with psycopg.connect(required('RAIL_EVAL_ADMIN_DATABASE_URL'),autocommit=True) as receipt_reader:
                    collect_trace(receipt_reader,required('RAIL_RAW_ROOT'),trials,directory,
                        qualification_run=metadata['qualification_run_id'])
            except Exception:
                atomic(directory/'trace-gap.json',dict(reason='receipt collection unavailable after command failure'))
        metadata.update(status='incomplete',failure_type=type(exc).__name__,failure=str(exc)[:300]);record_meta()
        atomic(directory/'failure.json',dict(type=type(exc).__name__,message=str(exc)[:300]))
        print(json.dumps(dict(directory=str(directory),status='incomplete',reason=type(exc).__name__)))
        return 2


if __name__=='__main__':
    raise SystemExit(main())
