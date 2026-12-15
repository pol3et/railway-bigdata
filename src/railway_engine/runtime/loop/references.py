"""Scoped, resolved conversation subjects; no source bodies or generated prose."""
from copy import deepcopy


def reference_subjects(ask, key):
    period = {k: deepcopy(ask['period'][k]) for k in ('from','to','anchor') if k in ask['period']}
    subjects = dict(measures=[m['metric'] for m in ask['measures']], geos=[g['id'] for g in ask['geos']],
        period=period, frequency=ask['frequency']['value'],
        publisher=ask['publisher']['id'] if ask.get('publisher') else None)
    # Ask order expresses the comparison order; chart rows can be sorted for
    # display. Keep ordinal binding separate from that presentation order.
    subjects['country_positions'] = [dict(position=i, geo=geo)
        for i, geo in enumerate(subjects['geos'], 1)]
    subjects['series'] = [dict(position=i, metric=metric, geo=geo, period=deepcopy(period),
        frequency=subjects['frequency'], publisher=subjects['publisher'])
        for i, (metric, geo) in enumerate(
            ((metric, geo) for metric in subjects['measures'] for geo in subjects['geos']), 1)]
    values = [*subjects['measures'], *subjects['geos'], subjects['frequency']]
    values.extend(v for v in period.values() if isinstance(v,str))
    if period.get('from') and period.get('to'):
        values.append(period['from']+'/'+period['to'])
    if subjects['publisher']:
        values.append(subjects['publisher'])
    return subjects, {key:list(dict.fromkeys(values))}


async def conversation_references(ports, request, context, *, turn):
    """Load through the existing actor/report/conversation checked Ask accessor."""
    if not request.get('report_id') or getattr(ports, 'api', None) is None:
        return [], {}
    from railway_engine.api.stream.ask_store import AskStore
    from .chips import caller, stored_call
    from .ports import TurnFailure
    store = AskStore(ports.api)
    snapshot = await stored_call(ports, turn, store.sql, 'stream_snapshot', context, request['report_id'])
    if snapshot['conversation_id'] != context['conversation_id']:
        raise TurnFailure('SCOPE_MISMATCH','This report belongs to another conversation.')
    readings = {p['run_id']:p['event']['data']['stored_ask_ref'] for p in snapshot['parts']
                if p['event']['type']=='data-understood'}
    # Accepted report additions may have no data-understood: approval stops the
    # turn before Ask publication. Recover their checked, visible widget scope.
    from railway_engine.db.serving import ServingStore
    def report_read_available():
        return ports.api.execute("SELECT has_function_privilege(current_user,"
            "'serve.report_widgets(jsonb,uuid,integer)','EXECUTE')").fetchone()[0]
    if await stored_call(ports,turn,report_read_available):
        visible = await stored_call(ports,turn,ServingStore(ports.api)._call,
                                    'serve.report_widgets',context,request['report_id'])
    else:
        # A narrow agent role can read its admitted stream but cannot inspect
        # the saved report. Use only widgets already present in that stream.
        visible = [p['event']['data'] for p in snapshot['parts'] if p['event']['type']=='data-widget']
    by_run = {}
    for widget in visible:
        run = widget['spec']['provenance']['run_id']
        by_run.setdefault(run,[]).append(widget)
    runs = [m['run_id'] for m in snapshot['user_messages'] if m['run_id']!=context['agent_run_id']
            and (m['run_id'] in readings or m['run_id'] in by_run)]
    runs = runs[:4]+runs[max(4,len(runs)-28):]
    refs, trusted = [], {}
    for run in runs:
        widgets = [dict(widget_id=w['widget_id'],version=w['version'],preset=w['spec']['view']['preset'])
                   for w in by_run.get(run,[])]
        asks = []
        if run in readings:
            record = await stored_call(ports,turn,store.load,readings[run],caller(request,context,turn))
            asks.append(record['ask'])
        else:
            seen = set()
            for widget in by_run[run]:
                for source in widget['spec']['sources']:
                    if source['query_ref']['tool']!='stats_query' or source['handle'] in seen:
                        continue
                    seen.add(source['handle'])
                    checked = await ports.saved_query(context,source)
                    native_sources = checked['native_sources'] if 'native_sources' in checked else [
                        dict(query_ref=source['query_ref'],binding=checked['binding'])]
                    for native in native_sources:
                        query = native['query_ref']['arguments']
                        asks.append(dict(measures=[{'metric':query['metric_id']}],
                            geos=[{'id':g} for g in query['geo']],
                            period={'from':query['period_from'],'to':query['period_to']},
                            frequency={'value':query['frequency']},publisher=None))
        for ask in asks:
            key = 'conversation.'+str(len(refs)+1)
            subjects, proof = reference_subjects(ask,key)
            refs.append(dict(run_id=run,subjects=subjects,origin_key=key,widgets=widgets))
            trusted.update(proof)
    return refs, trusted
