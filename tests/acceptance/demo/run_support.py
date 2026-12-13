"""Pure measurement helpers; never interpret a user's question."""
from copy import deepcopy
import math


def current_turn(snapshot, run_id):
    parts=[p for p in snapshot.get('parts',[]) if p.get('run_id')==run_id]
    refs=set()
    for entry in parts:
        part=entry.get('part',entry)
        if part.get('type')=='data-answer':
            data=part.get('data',{})
            for ref in data.get('widgetRefs',data.get('widget_refs',[])):
                refs.add((ref.get('widgetId',ref.get('widget_id')),ref['version']))
    widgets=[w for w in snapshot.get('widgets',[]) if (w.get('widget_id',w.get('widgetId')),w['version']) in refs]
    return dict(parts=parts,widgets=widgets,run_id=run_id)


def canonical_board(snapshot):
    # Undo can create a new journal/version receipt. Compare the entire restored
    # spec, render tables, cells and geometry, excluding only receipt versions.
    data=deepcopy({k:snapshot.get(k,[]) for k in ('widgets','layout')})
    for w in data['widgets']:
        w.pop('version',None)
        if w.get('spec'):w['spec'].pop('version',None)
        w.pop('interaction',None)
    for item in data['layout']:item.pop('widget_version',None)
    data['widgets'].sort(key=lambda w:w.get('widget_id',w.get('widgetId','')))
    data['layout'].sort(key=lambda w:w.get('item_id',''))
    return data


def quality_status(rows,journey,minimum,rate):
    selected=[r for r in rows if journey in r.get('journeys',[]) and r.get('profile')!='scripted' and not r.get('not_tested')]
    if not selected:return dict(n=0,correct=0,status='WAITING FOR MODEL')
    correct=sum(r.get('correct') is True for r in selected)
    return dict(n=len(selected),correct=correct,status='PASS' if len(selected)>=minimum and correct/len(selected)>=rate else 'FAIL')


def percentile(values,q):
    return sorted(values)[max(0,math.ceil(len(values)*q)-1)] if values else None


def api_log_errors(text):
    markers=('Traceback (most recent call last):','Exception in ASGI application','Unhandled exception','ERROR:')
    return [dict(line=i,text=line) for i,line in enumerate(text.splitlines(),1) if any(m in line for m in markers)]


def require_snapshot(value):
    required={'conversation_id','parts','widgets','user_messages','cursors'}
    if not isinstance(value,dict) or not required<=value.keys():
        raise ValueError('Response is not a conversation snapshot')
    return value
