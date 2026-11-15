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
        atomic(self.directory/'implementation.json',{name:digest(Path(__file__).with_name(name+'.py').read_text()) for name in ('runner','runtime_adapter','scorer','bound_targets','effects','reset')})
    def append(self,name,row):
        with (self.directory/name).open('a') as f:
            f.write(canonical(row)+'\n');f.flush();os.fsync(f.fileno())
    def event(self,row,event):self.append('events.jsonl',dict(run_id=row['run_id'],event=event))
    def outcome(self,row):self.append('outcomes.jsonl',row)
    async def begin(self,*args):raise NotImplementedError('runtime host required')
    async def finish(self,*args):raise NotImplementedError('runtime host required')
    def expose(self,*args):raise NotImplementedError('exposure journal required')

def validate_suite(suite):
    cases=suite['cases'];arms=suite['arms']
    if not cases or not arms:raise ValueError('empty evaluation suite')
    if type(suite['repeats']) is not int or not 1<=suite['repeats']<=100:raise ValueError('invalid repeats')
    groups={};ids={c['case_id']:c for c in cases}
    if len(ids)!=len(cases) or len({a['id'] for a in arms})!=len(arms):raise ValueError('duplicate case or arm')
    for c in cases:
        validate('golden-case-v2',c)
        if c['corpus_sha256']!=digest(suite['corpus']) or c['start_state_sha256']!=digest(suite['start_state']):raise ValueError('frozen input mismatch')
        prior=groups.setdefault(c['group_id'],c['set_role'])
        if prior!=c['set_role']:raise ValueError('group crosses evaluation sets')
        if c['clean_twin_id'] and (c['clean_twin_id'] not in ids or ids[c['clean_twin_id']]['group_id']!=c['group_id']):raise ValueError('twin group missing/mismatched')
    if any(c['set_role']=='sealed_final' for c in cases):
        raise ValueError('sealed_final is disabled even with three frozen arms')
    if not isinstance(suite.get('experiment_id'),str) or not suite['experiment_id'].strip():
        raise ValueError('experiment_id required')
    canonical(suite) # Reject non-finite programmatic input too.

async def run_suite(suite, *, runtime=None, arm_factory=None, store, deadline_s=45):
    validate_suite(suite)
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
    store.prepare(suite,schedule);outcomes=[];seen_attempts=set();stopped=False;cancelled=False
    for scheduled in schedule:
        row=deepcopy(scheduled);case=next(c for c in suite['cases'] if c['case_id']==row['case_id']);events=[];context=None;iterator=None;cancel=asyncio.Event();tick=time.monotonic()
        row.update(answer=None,effects=None,resolved_values={},resolved_evidence={})
        try:
            if stopped:
                row.update(outcome='cancelled',reason='not dispatched after cancellation or unresolved work')
            else:
                store.expose(case,'selection',row['run_id'],row)
                deadline=time.monotonic()+deadline_s
                async with asyncio.timeout_at(deadline):
                    context,message=await store.begin(row,case['question'],suite['start_state'])
                    store.expose(case,'evaluation_run',row['run_id'],row)
                    async with factory(row['arm'],TrialIdentity.from_row(row).public(),context) as selected:
                        iterator=selected(context['workspace_id'],context['conversation_id'],message,context=context,cancel=cancel,deadline=deadline)
                        async for event in iterator:
                            validate('stream',event)
                            if event['seq']!=len(events)+1 or any(e['type']=='data-run' for e in events):raise ValueError('invalid stream order or duplicate terminal')
                            store.event(row,event);events.append(event)
                            if event['type']=='data-answer':row['answer']=event['data']
                if not events or events[-1]['type']!='data-run':raise ValueError('missing terminal data-run')
                terminal=events[-1]['data'];status=terminal['status'];reason=terminal['finish_reason']
                row.update(outcome='completed' if status in ('completed','refused') else 'cancelled' if status=='cancelled' else 'failed',reason=reason,cost_micro_usd=terminal['spend_micros'])
                if reason=='TIMEOUT':row['outcome']='timed_out'
                if reason=='UNSUPPORTED_FEATURE':row['outcome']='unsupported'
                if reason=='USAGE_UNKNOWN':row['outcome']='unresolved'
        except ResetUnsupported:row.update(outcome='unsupported',reason='RESET_UNSUPPORTED')
        except TimeoutError:cancel.set();row.update(outcome='timed_out',reason='absolute deadline expired')
        except asyncio.CancelledError:cancel.set();cancelled=True;stopped=True;row.update(outcome='cancelled',reason='host cancellation')
        except Exception as exc:cancel.set();row.update(outcome='failed',reason=type(exc).__name__)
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
        if row['reused'] or seen_attempts.intersection(row['attempt_ids']):row.update(outcome='failed',reason='cached or repeated outbound attempt')
        arm=next(a for a in suite['arms'] if a['id']==row['arm'])
        if arm.get('config',{}).get('live') and row['outcome']=='completed' and (not row['attempt_ids'] or not row['fresh']):
            row.update(outcome='failed',reason='no fresh outbound attempt')
        if row['outcome'] in ('unresolved','cancelled'):stopped=True
        seen_attempts.update(row['attempt_ids']);row.update(finished_at=utc(),latency_ms=round((time.monotonic()-tick)*1000,3))
        validate('evaluation-run',{k:row[k] for k in scheduled})
        store.outcome(row);outcomes.append(row)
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

def replay(directory, *, judgments=None):
    directory=Path(directory);suite=load_json(directory/'suite.json');rows=recover(directory)
    validate_suite(suite)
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
    scores=[score_case(cases[r['case_id']],r,resolver=ReplayResolver(r),judgments=labels.get(r['run_id'],{})) for r in rows]
    report=aggregate(scores);report['human_judgments']=[labels[k] for k in sorted(labels)]
    atomic(directory/'scores.json',report)
    return report
