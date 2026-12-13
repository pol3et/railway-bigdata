"""Advisory capabilities derived from immutable history, never authorization."""
from copy import deepcopy
from railway_engine.calculations import CalculationError
from . import edits


def undo(versions, history, scope, *, historical=False):
    dependencies=[]
    try:
        if historical:
            raise CalculationError('STALE_VERSION','Historical versions cannot be edited.')
        versions._undo_targets(history,scope)
        return dict(eligible=True,code=None,dependencies=[],safe_actions=['keep_current'])
    except CalculationError as exc:
        if exc.code=='DEPENDENT_ITEMS':
            task=lambda v:v.get('approval_task_id') or v['turn_id']
            latest=next(v for v in reversed(history) if task(v) is not None)
            start=min(v['version'] for v in history if task(v)==task(latest))
            dependencies=[{k:v[k] for k in ('widget_version_id','version','origin','summary')}
                          for v in history if v['version']>=start and task(v)!=task(latest)]
        safe=['keep_current']
        if scope=='turn' and not historical and undo(versions,history,'call')['eligible']:
            safe.append('undo_call')
        return dict(eligible=False,code=exc.code,dependencies=dependencies,safe_actions=safe)


def interaction(versions, full, context, packet):
    history=versions._history(context,full['spec']['id'])
    historical=full['version']['version']!=history[-1]['version']
    periods=[]
    spec=full['spec']
    shown=spec['view']['slots']['y']
    step=next((s for s in spec['steps'] if s['op']=='rescale' and s['as']==shown),None)
    if step and not historical:
        periods=edits.common_bases(versions.executor,spec,versions._resolved(context,spec),step['id'])
    return dict(widget_id=spec['id'],version=spec['version'],head_version=history[-1]['version'],
                render_hash=packet['render_hash'],allowed_presets=[] if historical else packet['allowed_presets'],
                base_periods=periods,undo={scope:undo(versions,history,scope,historical=historical) for scope in ('turn','call')})
