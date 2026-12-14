"""Durable pre-enumerated evaluation; replay never imports or calls the runtime."""
import asyncio
from copy import deepcopy
from contextlib import asynccontextmanager
from .types import TrialIdentity
from .reset import ResetUnsupported
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import time
import traceback
from uuid import uuid4
from .contracts import validate, load_json
from .scorer import score_case, aggregate
from railway_engine.review import canonical, digest

def utc():return datetime.now(UTC).isoformat().replace('+00:00','Z')

def atomic(path,value):
    path=Path(path);tmp=path.with_name(path.name+'.'+uuid4().hex)
    with tmp.open('x') as f:
        f.write(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2)+'\n');f.flush();os.fsync(f.fileno())
    os.replace(tmp,path)
    fd=os.open(path.parent,os.O_RDONLY)
    try:os.fsync(fd)
    finally:os.close(fd)

class Journal:
    """Artifact persistence only. The runtime lifecycle must be supplied by a host."""
    def __init__(self,root):self.root=Path(root);self.directory=None
    def prepare(self,suite,schedule):
        self.root.mkdir(parents=True,exist_ok=True)
        self.directory=self.root/(datetime.now(UTC).strftime('%Y%m%dT%H%M%S.%fZ')+'-'+uuid4().hex[:8])
        self.directory.mkdir(mode=0o700)
        atomic(self.directory/'suite.json',suite);atomic(self.directory/'schedule.json',schedule)
        atomic(self.directory/'implementation.json',{name:digest(Path(__file__).with_name(name+'.py').read_text()) for name in ('runner','runtime_adapter','scorer','bound_targets','effects','reset','comparison','outcome','comparison_scope')})
        self.seal()
    def seal(self):
        import hashlib
        names=('suite.json','schedule.json','implementation.json','events.jsonl','outcomes.jsonl','freeze.json','activation.json')
        atomic(self.directory/'manifest.json',dict(schema_version='railway-evaluation-artifacts-v1',
            files={n:hashlib.sha256((self.directory/n).read_bytes()).hexdigest() for n in names if (self.directory/n).exists()}))
    def append(self,name,row):
        with (self.directory/name).open('a') as f:
            f.write(canonical(row)+'\n');f.flush();os.fsync(f.fileno())
        self.seal()
    def event(self,row,event):self.append('events.jsonl',dict(run_id=row['run_id'],event=event))
    def outcome(self,row):self.append('outcomes.jsonl',row)
    async def begin(self,*args):raise NotImplementedError('runtime host required')
    async def finish(self,*args):raise NotImplementedError('runtime host required')
    def expose(self,*args):raise NotImplementedError('exposure journal required')

def validate_suite(suite, *, final_gate=None, development=False):
    from .freeze import start_states, require_gate
    states=start_states(suite)
    cases=suite['cases'];arms=suite['arms']
    if not cases or not arms:raise ValueError('empty evaluation suite')
    if type(suite['repeats']) is not int or not 1<=suite['repeats']<=100:raise ValueError('invalid repeats')
    groups={};ids={c['case_id']:c for c in cases}
    if len(ids)!=len(cases) or len({a['id'] for a in arms})!=len(arms):raise ValueError('duplicate case or arm')
    for c in cases:
        validate('golden-case-v2',c)
        corpora=suite.get('corpora',{digest(suite['corpus']):suite['corpus']})
        if any(digest(v)!=k for k,v in corpora.items()) or c['corpus_sha256'] not in corpora or c['start_state_sha256'] not in states:raise ValueError('frozen input mismatch')
        prior=groups.setdefault(c['group_id'],c['set_role'])
        if prior!=c['set_role']:raise ValueError('group crosses evaluation sets')
        if c['clean_twin_id'] and (c['clean_twin_id'] not in ids or ids[c['clean_twin_id']]['group_id']!=c['group_id']):raise ValueError('twin group missing/mismatched')
    if any(c['set_role']=='sealed_final' for c in cases) and not development:
        require_gate(final_gate).check_suite(suite)
    if not isinstance(suite.get('experiment_id'),str) or not suite['experiment_id'].strip():
        raise ValueError('experiment_id required')
    canonical(suite) # Reject non-finite programmatic input too.

async def run_suite(suite, *, runtime=None, arm_factory=None, store, deadline_s=45, final_gate=None, development=False, trial_observer=None, liability_handler=None, execution_arms=None):
    from .freeze import start_states, schedule as frozen_schedule
    if development:
        from .development import DevelopmentStore
        if final_gate is not None or not isinstance(store,DevelopmentStore) or not getattr(arm_factory,'scripted_only',False):
            raise ValueError('development requires the isolated scripted host, never a final gate')
    validate_suite(suite,final_gate=final_gate,development=development)
    states=start_states(suite)
    # Historical one/two-system development adapters are not three-arm freezes.
    # New comparison dispatch must declare scope before any journal or model call.
    if final_gate is not None or len(suite['arms']) >= 3 or any(a['id']=='bounded' or 'comparison_scope' in a.get('config',{}) for a in suite['arms']):
        from .comparison_scope import validate_scope, cohort
        validate_scope(suite['arms'])
        # Final dispatch uses the actual frozen capabilities. Unfrozen development
        # runs can only validate the intended route/type/state of their twins.
        inputs=final_gate.manifest if final_gate else dict(arms=suite['arms'],start_states=states,
            capabilities=suite.get('capabilities',{a['id']:{c['case_id']:True for c in suite['cases']} for a in suite['arms']}))
        cohort(suite['cases'],inputs)
    if (runtime is None)==(arm_factory is None):raise ValueError('exactly one runtime source required')
    if runtime is not None and len(suite['arms'])!=1:raise ValueError('multiple arms require an arm factory')
    if not 0<deadline_s<3600:raise ValueError('positive bounded deadline required')
    @asynccontextmanager
    async def single(arm,identity,context):
        yield runtime
    factory=arm_factory or single
    scorer_sha=digest(Path(__file__).with_name('scorer.py').read_text())
    schedule=[]
    for case in suite['cases']:
        for arm in suite['arms']:
            for repeat in range(1,suite['repeats']+1):
                schedule.append(dict(schema_version='railway-evaluation-run-v1',experiment_id=suite['experiment_id'],case_id=case['case_id'],case_version=case['case_version'],arm=arm['id'],repeat=repeat,run_id=str(uuid4()),request_id=str(uuid4()),started_at=utc(),finished_at=None,outcome='scheduled',attempt_ids=[],fresh=False,reused=False,corpus_sha256=case['corpus_sha256'],start_state_sha256=case['start_state_sha256'],config_sha256=digest(arm),scorer_sha256=scorer_sha,latency_ms=None,cost_micro_usd=None,reason=None))
    if final_gate is not None or 'seed' in suite:
        identities=final_gate.manifest['schedule'] if final_gate else frozen_schedule(suite['experiment_id'],suite['cases'],suite['repeats'],suite['seed'])
        indices={canonical(r):i for i,r in enumerate(identities)}
        schedule.sort(key=lambda r:indices[canonical(TrialIdentity.from_row(r).public())])
    store.final_gate=final_gate
    if execution_arms is not None:
        if not execution_arms or not set(execution_arms)<={a['id'] for a in suite['arms']}:
            raise ValueError('execution arms outside frozen inventory')
        schedule=[r for r in schedule if r['arm'] in execution_arms]
    store.prepare(suite,schedule)
    if final_gate is not None:
        atomic(store.directory/'freeze.json',final_gate.manifest);atomic(store.directory/'activation.json',final_gate.receipt);store.seal()
    outcomes=[];seen_attempts=set();stopped=False;cancelled=False
    for scheduled in schedule:
        row=deepcopy(scheduled);case=next(c for c in suite['cases'] if c['case_id']==row['case_id']);events=[];context=None;iterator=None;event=None;cancel=asyncio.Event();tick=time.monotonic()
        row.update(answer=None,effects=None,resolved_values={},resolved_evidence={})
        try:
            if stopped:
                row.update(outcome='cancelled',reason='not dispatched after cancellation or unresolved work')
            else:
                if final_gate is not None:
                    from .freeze import verify_implementation
                    final_gate.check_suite(suite);final_gate.check_case(case,row)
                    verify_implementation(final_gate.manifest)
                store.expose(case,'selection',row['run_id'],row)
                preparation_started=time.monotonic()
                async with asyncio.timeout(deadline_s) as timer:
                    context,message=await store.begin(row,case['question'],states[case['start_state_sha256']])
                    store.expose(case,'evaluation_run',row['run_id'],row)
                    row['preparation_ms']=round((time.monotonic()-preparation_started)*1000,3)
                    # Synchronous preparation can return after its timer expired
                    # without yielding. It must never dispatch overdue work.
                    if time.monotonic()-preparation_started>=deadline_s:raise TimeoutError('preparation deadline expired')
                    # Fixture verification/reset has its own bounded allowance.
                    # Every arm receives the same runtime clock; wall latency
                    # below still includes all preparation and finalization.
                    deadline=time.monotonic()+deadline_s
                    timer.reschedule(asyncio.get_running_loop().time()+deadline_s)
                    async with factory(row['arm'],TrialIdentity.from_row(row).public(),context) as selected:
                        iterator=selected(context['workspace_id'],context['conversation_id'],message,context=context,cancel=cancel,deadline=deadline)
                        async for event in iterator:
                            validate('stream',event)
                            if (events and event['seq']<=events[-1]['seq']) or any(e['type']=='data-run' for e in events):raise ValueError('invalid stream order or duplicate terminal')
                            store.event(row,event);events.append(event)
                            if event['type']=='data-answer':row['answer']=event['data']
                if not events or events[-1]['type']!='data-run':raise ValueError('missing terminal data-run')
                terminal=events[-1]['data'];status=terminal['status'];reason=terminal['finish_reason']
                proposed=status=='awaiting_approval' and reason in ('approval_required','APPROVAL_REQUIRED')
                row.update(outcome='completed' if status in ('completed','refused') or proposed else 'cancelled' if status=='cancelled' else 'failed',reason=reason,cost_micro_usd=terminal['spend_micros'])
                if reason=='TIMEOUT':row['outcome']='timed_out'
                if reason=='UNSUPPORTED_FEATURE':row['outcome']='unsupported'
                if reason=='USAGE_UNKNOWN':row['outcome']='unresolved'
        except ResetUnsupported:row.update(outcome='unsupported',reason='RESET_UNSUPPORTED')
        except TimeoutError:cancel.set();row.update(outcome='timed_out',reason='absolute deadline expired')
        except asyncio.CancelledError:cancel.set();cancelled=True;stopped=True;row.update(outcome='cancelled',reason='host cancellation')
        except Exception as exc:
            cancel.set();row.update(outcome='failed',reason=type(exc).__name__)
            store.append('errors.jsonl',dict(run_id=row['run_id'],type=type(exc).__name__,
                frames=[dict(file=Path(f.filename).name,line=f.lineno,function=f.name)
                    for f in traceback.extract_tb(exc.__traceback__)],
                event_type=event.get('type') if event else None,
                event_seq=event.get('seq') if event else None))
        finally:
            if iterator is not None:
                try:
                    async with asyncio.timeout(1):await iterator.aclose()
                except Exception:row.update(outcome='unresolved',reason='iterator did not close')
            if context is not None:
                try:
                    async with asyncio.timeout(min(1,deadline_s)):
                        row.update(await store.finish(context,row,events))
                except Exception as exc:row.update(outcome='unresolved',reason='finish '+type(exc).__name__)
        if row['reused'] or seen_attempts.intersection(row['attempt_ids']) or len(set(row['attempt_ids']))!=len(row['attempt_ids']):row.update(outcome='failed',reason='cached or repeated outbound attempt',fresh=False)
        arm=next(a for a in suite['arms'] if a['id']==row['arm'])
        if arm.get('config',{}).get('live') and row['outcome']=='completed' and (not row['attempt_ids'] or not row['fresh']):
            row.update(outcome='failed',reason='no fresh outbound attempt')
        accounted=False
        if row['outcome']=='unresolved' and row['reason']=='provider usage unresolved' and liability_handler is not None:
            # Continue only after the host proves that every uncertain call is
            # settled or still holds its entire conservative reservation.
            try:
                row['liability']=liability_handler(row)
                accounted=row['liability'].get('accounted') is True
            except Exception:
                row['liability']=dict(accounted=False,reason='liability inspection failed')
        if row['outcome']=='cancelled' or row['outcome']=='unresolved' and not accounted:stopped=True
        seen_attempts.update(row['attempt_ids']);row.update(finished_at=utc(),latency_ms=round((time.monotonic()-tick)*1000,3))
        validate('evaluation-run',{k:row[k] for k in scheduled})
        if final_gate is not None:
            from .outcome import normalize_outcome
            row['evaluation_outcome']=normalize_outcome(row,resolver=ReplayResolver(row),capability=final_gate.manifest['capabilities'][row['arm']][row['case_id']])
        store.outcome(row);outcomes.append(row)
        if trial_observer is not None and trial_observer(row) is False:
            stopped=True
    if cancelled:raise asyncio.CancelledError()
    return dict(directory=str(store.directory),outcomes=outcomes)

def recover(directory):
    directory=Path(directory);schedule=load_json(directory/'schedule.json');path=directory/'outcomes.jsonl';saved={}
    if path.exists():
        for line in path.read_text().splitlines():
            try:r=load_json(line);saved[r['run_id']]=r
            except ValueError:break # A crash may leave the last journal line incomplete.
    result=[]
    for row in schedule:
        result.append(saved.get(row['run_id'],dict(row,outcome='unresolved',reason='interrupted; operator reconciliation required',finished_at=utc())))
    return result

class ReplayResolver:
    def __init__(self,row):self.row=row
    def value(self,ref):return self.row.get('resolved_values',{}).get(canonical(ref))
    def evidence(self,ident):return self.row.get('resolved_evidence',{}).get(ident)
    def quote(self,ref):return self.row.get('resolved_quotes',{}).get(canonical(ref))
    def quote_text(self,ref):return self.row.get('quote_texts',{})[canonical(ref)]

def verify_artifacts(directory):
    import hashlib
    directory=Path(directory);path=directory/'manifest.json'
    if not path.exists():return # Explicit legacy journal; final replay refuses below.
    manifest=load_json(path)
    for name,expected in manifest['files'].items():
        if Path(name).name!=name or not (directory/name).is_file() or hashlib.sha256((directory/name).read_bytes()).hexdigest()!=expected:
            raise ValueError('artifact hash mismatch: '+name)

def replay(directory, *, judgments=None, final_gate=None, publish=True, development=False):
    verify_artifacts(directory)
    # Private journals repeat independently pinned corpora and can be larger
    # than one imported bundle. Keep strict parsing and a separate finite cap;
    # public case/bundle imports retain their 20 MiB default.
    directory=Path(directory);suite=load_json(directory/'suite.json',max_bytes=128*1024*1024);rows=recover(directory)
    pins=load_json(directory/'implementation.json')
    if any('comparison_scope' in a.get('config',{}) for a in suite['arms']) and 'comparison_scope' not in pins:
        raise ValueError('comparison scope replay pin missing')
    for component in ('scorer','bound_targets','comparison','outcome','comparison_scope'):
        if component in pins and pins[component]!=digest(Path(__file__).with_name(component+'.py').read_text()):
            raise ValueError('saved '+component+' version differs; replay in the frozen checkout')
    if development and (final_gate is not None or not (directory/'development.json').is_file()):
        raise ValueError('scripted development journal required')
    validate_suite(suite,final_gate=final_gate,development=development)
    if final_gate is not None:
        if not (directory/'manifest.json').is_file() or load_json(directory/'freeze.json')!=final_gate.manifest:
            raise ValueError('final artifact manifest missing or changed')
        from .comparison import compare
        report=compare(rows,suite['cases'],policy=final_gate.manifest,judgments=judgments or [],final_gate=final_gate)
        if publish:atomic(directory/'scores.json',report)
        return report
    cases={c['case_id']:c for c in suite['cases']}
    labels={};indexed={r['run_id']:r for r in rows}
    for label in judgments or []:
        required={'run_id','case_version','answer_sha256','rubric_sha256','reviewer_id','semantic','support','refusal'}
        if set(label)!=required or not isinstance(label['reviewer_id'],str) or not label['reviewer_id'].strip():raise ValueError('judgment attribution missing')
        if label['run_id'] in labels or label['run_id'] not in indexed:raise ValueError('duplicate or unknown judgment run')
        row=indexed[label['run_id']];case=cases[row['case_id']]
        rubric=digest({k:case[k] for k in ('semantic_rubric','refusal_rubric','required_evidence','acceptable_evidence')})
        if label['case_version']!=case['case_version'] or label['answer_sha256']!=digest(row.get('answer')) or label['rubric_sha256']!=rubric:
            raise ValueError('stale judgment identity')
        if any(label[k] is not None and type(label[k]) is not bool for k in ('semantic','support','refusal')):raise ValueError('invalid judgment label')
        labels[label['run_id']]=label
    scores=[score_case(cases[r['case_id']],r,resolver=ReplayResolver(r),judgments=labels.get(r['run_id'],{}),development=development) for r in rows]
    report=aggregate(scores);report['human_judgments']=[labels[k] for k in sorted(labels)]
    report['adapter_version']='railway-legacy-evaluation-v1'
    if publish:atomic(directory/'scores.json',report)
    return report
