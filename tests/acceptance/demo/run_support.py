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
    return dict(parts=parts,widgets=widgets,run_id=run_id,trace=snapshot.get('run_details',{}).get(run_id))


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


def published_preview_matches(widget, spec, rows):
    """Compare publisher values/cells/citations and editable view semantics.

    The public widget endpoint adds renderer-only `_vw_` values and a compiled
    IR. Those are absent from the approval's execution preview.
    """
    def view(value):
        return {k:v for k,v in value.items() if k!='ir'}
    for key,value in spec.items():
        observed=widget['spec'][key]
        if key=='view':
            if view(observed)!=view(value):return False
        elif key not in ('id','version') and observed!=value:return False
    observed=deepcopy(widget['render_tables']['main'][:20])
    for row in observed:
        row['values']={k:v for k,v in row['values'].items() if not k.startswith('_vw_')}
    # The declared view is checked above. Its renderer can order the same source
    # rows differently (for example, bars by value); compare immutable row IDs.
    if all('row_id' in row for row in [*observed,*rows]):
        return sorted(observed,key=lambda row:row['row_id'])==sorted(rows,key=lambda row:row['row_id'])
    return observed==rows


def approval_matches(before, after, preview):
    return (after['version']>before['version']
        and preview['base_version']==before['version']
        and published_preview_matches(before,preview['before'],preview['before_rows'])
        and published_preview_matches(after,preview['after'],preview['rows']))


def document_matches(expected, citation):
    return (all(citation.get(k) for k in ('opens','page_opened','image_sha_verified','image_loaded','highlight','raw_quote_verified'))
        and citation.get('page')==expected['page']
        and citation.get('artifact_sha')==expected['artifact_sha']
        and ' '.join(expected.get('quote_contains','').split()).casefold() in ' '.join(citation.get('quote','').split()).casefold())


def indexed_values_match(oracle, widget):
    """Independent source arithmetic, not agreement with the app's preview."""
    from decimal import Decimal
    base={c['geo']:Decimal(c['value']) for c in oracle if c['period']=='2010'}
    expected={(c['geo'],c['period']):Decimal(c['value'])/base[c['geo']]*100 for c in oracle}
    field=widget['spec']['view']['slots']['y']
    rows=widget['render_tables']['main']
    observed={(r['values']['geo'],str(r['values'].get('period',r['values'].get('period_key')))):Decimal(str(r['values'][field])) for r in rows}
    return expected.keys()==observed.keys() and all(abs(expected[k]-observed[k])<=Decimal('0.000000001') for k in expected)


def preview_value_matches(raw, displayed, decimals):
    from decimal import Decimal, ROUND_HALF_UP
    from rules import numbers
    if raw is None:return displayed.strip()=='Not reported'
    value=Decimal(str(raw))
    if decimals is not None:value=value.quantize(Decimal(1).scaleb(-decimals),rounding=ROUND_HALF_UP)
    return numbers(displayed)==[value]


def round_ledger(calls, started_at):
    """Per-round accounting; the unfiltered database ledger remains evidence."""
    from datetime import datetime
    start=datetime.fromisoformat(started_at)
    return [c for c in calls if datetime.fromisoformat(c['at'])>=start]


def spend_available(calls, cap, next_run_cap):
    """Keep qualification, earlier journeys and unresolved liability in the cap."""
    return sum(c['cost_micro_usd']+max(0,c['reserved_micro_usd']) for c in calls)+next_run_cap<cap
