"""Typed chart changes over checked immutable native sources."""
from copy import deepcopy

from railway_engine.calculations import CalculationError
from railway_engine.catalogue.service import periods
from .storage import read_complete, load_source


def fail(message):
    raise CalculationError('REQUEST_SCOPE_MISMATCH', message)


def native_scope(spec, execution, source):
    extra = source['render_tables']
    query, meta, binding = extra['query_ref']['arguments'], extra['source_metadata'], extra['binding']
    if (source['kind'] != 'stats_query' or extra['query_ref']['tool'] != 'stats_query'
            or meta['value_field'] != 'value' or meta['period_field'] != 'period'
            or meta['series_key'] != ['geo'] or meta['row_key'] != ['geo', 'period']
            or query['rollup_to'] is not None or query['as_of'] is not None
            or query['other_publishers'] != 'none' or query['dim1'] is not None or query['dim2'] is not None
            or query['values1'] or query['values2']):
        fail('Select a chart of native country statistics for a country or period change.')
    return dict(metric_id=meta['metric_id'], binding_id=binding['binding_id'],
        binding_version_id=binding['binding_version_id'], definition_id=meta['definition_id'],
        publisher_id=binding['publisher_id'], unit=binding['unit'], frequency=meta['frequency'],
        geos=sorted({r['values']['geo'] for r in execution['table']}),
        period_from=query['period_from'], period_to=query['period_to'])


def query_scope(scope, kind, geos=None, period_from=None, period_to=None):
    if kind == 'series':
        if not geos or period_from is not None or period_to is not None:
            fail('A series change needs the complete desired country list only.')
        return sorted(geos), scope['period_from'], scope['period_to']
    if kind != 'period' or geos is not None or (period_from is None and period_to is None):
        fail('A period change needs at least one endpoint and no country override.')
    first, last = period_from or scope['period_from'], period_to or scope['period_to']
    if first > last:
        fail('A period change needs an ordered start and end.')
    return scope['geos'], first, last


def check_query(scope, args, target):
    geos, first, last = target
    if (args['metric_id'] != scope['metric_id'] or args['binding_id'] not in (None, scope['binding_id'], scope['binding_version_id'])
            or sorted(args['geo']) != geos or args['frequency'] != scope['frequency']
            or args['period_from'] != first or args['period_to'] != last
            or args['rollup_to'] is not None or args['as_of'] is not None or args['other_publishers'] != 'none'
            or args['dim1'] is not None or args['dim2'] is not None or args['values1'] or args['values2']
            or args['group_by'] not in ([], ['geo'])):
        fail('The query must preserve the native measure and binding and match the requested countries and periods.')


def check_source(scope, source, target, manifest_handle):
    extra = source['render_tables']
    if (source['kind'] != 'stats_query' or extra.get('manifest_handle') != manifest_handle
            or extra['query_ref']['tool'] != 'stats_query'):
        fail('The replacement must be a checked native query from this frozen task.')
    check_query(scope, extra['query_ref']['arguments'], target)
    meta, binding = extra['source_metadata'], extra['binding']
    if (any(binding[k] != scope[k] for k in ('binding_id','binding_version_id','publisher_id','unit'))
            or any(meta[k] != scope[k] for k in ('metric_id','definition_id','frequency'))
            or meta['value_field'] != 'value' or meta['period_field'] != 'period'
            or meta['series_key'] != ['geo'] or meta['row_key'] != ['geo','period']
            or next((c['unit_code'] for c in source['columns'] if c['name']=='value'),None) != scope['unit']):
        fail('The replacement differs from the saved native definition.')
    geos, first, last = target
    expected = {(g,p) for g in geos for p in periods(scope['frequency'],first,last)}
    keys, ids, observed = set(), set(), set()
    citations = {c['evidence_id'] for c in extra.get('citations',[])}
    for row in source['data']:
        key = row['values']['geo'],row['values']['period']
        if key not in expected or key in keys or row['row_id'] in ids:
            fail('The replacement has duplicate or out-of-scope rows.')
        keys.add(key); ids.add(row['row_id'])
        if row['values']['value'] != row['cells']['value']['value']:
            fail('The replacement has inconsistent values.')
        if row['values']['value'] is not None:
            observed.add(key[0])
            if not row['evidence_ids'] or not set(row['evidence_ids']) <= citations or not extra['row_lineage'].get(row['row_id']):
                fail('The replacement lacks checked citations or lineage.')
    if keys != expected or observed != set(geos):
        fail('The complete requested grid and checked observations for each country are required.')


def apply(versions, ctx, spec, args, previous, source_context=None):
    if args['kind'] == 'view':
        if args['preset'] not in ('line','bar','table') or any(args[k] is not None for k in ('geos','period_from','period_to','handle')):
            fail('A view change needs only a supported preset.')
        from .edits import control
        return control(spec, dict(kind='view',preset=args['preset'],base_period=None)), None
    if args['preset'] is not None or not args['handle'] or versions.manifest is None:
        fail('A country or period change requires a checked task source.')
    old = read_complete(versions.store, ctx, spec['sources'][0]['handle'])
    scope = native_scope(spec, previous, old)
    target = query_scope(scope, args['kind'], args['geos'], args['period_from'], args['period_to'])
    source = read_complete(versions.store, ctx, args['handle'])
    from railway_engine.tools.evidence.snapshot import require_result
    require_result(versions.manifest, source, source_context or ctx, args['handle'])
    check_source(scope, source, target, versions.manifest['manifest_handle'])
    if any(a['row_ids'] for a in spec['annotations']):
        fail('A chart with row-specific annotations needs a new statistics question.')
    resolved = load_source(versions.store, ctx, args['handle'], 'source')
    spec['sources'] = [deepcopy(resolved.descriptor)]
    spec['steps'] = [s for s in spec['steps'] if s['op'] != 'append']
    geos, first, last = target
    return 'Series: '+', '.join(geos)+'; periods: '+first+' to '+last, {'source':resolved}
