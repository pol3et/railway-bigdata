"""Model-resolved comparison scope over a checked selected chart's metadata."""
from copy import deepcopy
from dataclasses import replace
import json

from railway_engine.calculations.contracts import validator
from railway_engine.catalogue.service import periods
from railway_engine.runtime.routing.service import selected_chart
from railway_engine.skills.explain_change.legacy import saved_subjects, one, SubjectChoice
from .planning import metadata
from .ports import TurnFailure


async def selected_change(ports, request, context, catalogue, skill_run):
    """Return a pinned subject and cost, or None for non-chart compatibility."""
    if len(request['selection']) != 1:
        return None
    pin = request['selection'][0]
    full = await ports.widget(context, pin['widget_id'], None)
    chart = selected_chart(full)
    if chart is None:
        return None
    if (not full.get('ok') or full['spec']['version'] != pin['version']
            or full['presentation']['render_hash'] != pin['render_hash']):
        raise TurnFailure('STALE_VERSION', 'Select the current saved chart before continuing.')
    rows = full['presentation']['render_tables']['main']
    if not set(pin['row_ids']) <= {r['row_id'] for r in rows}:
        raise TurnFailure('STALE_VERSION', 'The selected chart rows have changed.')
    focus = [r for r in rows if (not pin['row_ids'] or r['row_id'] in pin['row_ids'])
             and all(str(r['values'].get(k)) == v for k, v in pin['keys'].items())]
    if not focus:
        raise TurnFailure('STALE_VERSION', 'The selected chart context is unavailable.')
    # A clicked cell provides focus, not a restriction on an explicit request
    # about another country displayed in the same approved chart.
    whole = dict(pin, kind='widget', row_ids=[], keys={}, range=None)
    subjects = await saved_subjects(ports, dict(request, selection=[whole]), context)
    subjects = [s for s in subjects if s.geo in chart['countries']]
    if not subjects:
        raise SubjectChoice('Select a chart backed by one native statistical series.')
    from .service import strict_parameters
    tools = skill_run.definitions(('stats_query',))
    tools[0].update(strict=True, parameters=strict_parameters(tools[0]['parameters']))
    properties = tools[0]['parameters']['properties']
    for key, values in (('metric_id',{s.metric_id for s in subjects}),
                        ('binding_id',{s.binding_id for s in subjects}),
                        ('frequency',{s.frequency for s in subjects})):
        properties[key] = dict(type='string',enum=sorted(values))
    properties['geo'].update(maxItems=1,items=dict(type='string',enum=chart['countries']))
    # Only metadata for the saved definitions and displayed countries is needed.
    selected_catalogue = metadata(catalogue)
    selected_catalogue['metrics'] = [m for m in selected_catalogue.get('metrics',[])
        if m['metric_key'] in {s.metric_id for s in subjects}]
    selected_catalogue['bindings'] = [b for b in selected_catalogue.get('bindings',[])
        if b['binding_key'] in {s.binding_id for s in subjects}]
    keys = {s.metric_id for s in subjects} | set(chart['countries']) | {s.publisher_id for s in subjects}
    selected_catalogue['terms'] = [t for t in selected_catalogue.get('terms',[]) if t['target_key'] in keys]
    payload = dict(mode='comparison_scope', question=request['message']['text'], chart=chart,
        focus=dict(countries=sorted({r['values']['geo'] for r in focus if 'geo' in r['values']}),
                   periods=sorted({r['values']['period'] for r in focus if 'period' in r['values']})),
        catalogue=selected_catalogue)
    reply = await ports.complete([dict(role='system',content=skill_run.instructions),
        dict(role='user',content=json.dumps(payload))], tools, context, 0, tool_choice='stats_query')
    charge = reply.get('cost', {}).get('settled')
    if type(charge) is not int or charge < 0:
        raise TurnFailure('USAGE_UNKNOWN', 'Provider usage is unresolved; no automatic retry.')
    call = reply.get('tool_call') or {}
    if call.get('name') != 'stats_query' or not call.get('call_id'):
        raise TurnFailure('INVALID_MODEL_OUTPUT', 'Expected one typed comparison scope.')
    args = call['arguments']
    validator('tools/stats_query.model.schema.json').validate(args)
    if (len(args['geo']) != 1 or args['geo'][0] not in chart['countries']
            or any(args.get(k) is not None for k in ('rollup_to','dim1','dim2','as_of'))
            or any(args.get(k) for k in ('values1','values2','group_by'))
            or args['other_publishers'] != 'none'):
        raise SubjectChoice('Select one native series and exact comparison periods.')
    if args['period_from'] >= args['period_to']:
        raise SubjectChoice('The baseline must precede the target period.')
    periods(args['frequency'], args['period_from'], args['period_to'])
    subject = one([s for s in subjects if (s.metric_id,s.binding_id,s.frequency,s.geo) ==
                   (args['metric_id'],args['binding_id'],args['frequency'],args['geo'][0])])
    if subject is None:
        raise SubjectChoice('The proposed comparison does not match this saved native series.')
    ref = deepcopy(subject.series_ref)
    ref['comparison_periods'] = [args['period_from'], args['period_to']]
    return replace(subject, period_from=args['period_from'],period_to=args['period_to'],series_ref=ref), charge
