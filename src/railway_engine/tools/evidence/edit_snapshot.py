"""Reuse selected numeric evidence; never discover an unrelated corpus."""
from copy import deepcopy
from psycopg.types.json import Jsonb

from railway_engine.calculations import CalculationError
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions.storage import read_complete
from .capture_refs import pack, unpack
from .snapshot import selected_widget, _persist, merge_identities


def freeze_selected(db, context, widget_ref, *, expires_at, cancel=None, append_geos=(), chart_change=None):
    manifest = dict(version=2, source_asof=context['source_asof'], system_asof=context['system_asof'],
                    catalogue={}, readings=[], captures=[], decisions=[], representations={}, selected_results=[])
    selection = selected_widget(db, context, widget_ref, manifest)
    store = ServingStore(db)
    snapshots = {}
    for source in selection['widget_sources']:
        result = read_complete(store, context, source['handle'])
        original = read_complete(store, context, result['render_tables']['manifest_handle'])
        if original['evidence_manifest_sha'] != result['evidence_manifest_sha']:
            raise CalculationError('SCOPE_MISMATCH', 'Saved statistics pin differs.')
        snapshots[original['handle']] = original
    catalogue, captures, observations = {}, [], []
    for original in snapshots.values():
        extra = original['render_tables']
        cat, caps = (unpack(extra['snapshot_data']) if 'snapshot_data' in extra
                     else (extra['catalogue_snapshot'], unpack(extra['capture_details'])))
        merge_snapshot(catalogue, cat)
        captures.extend(c for c in caps if c not in captures)
        observations.extend(r for r in original['data'] if r not in observations)
    if append_geos or chart_change:
        from railway_engine.ask.runtime import _manifest, _read_catalogue
        from railway_engine.catalogue.service import periods
        source = read_complete(store, context, selection['widget_sources'][0]['handle'])
        metadata = source['render_tables']
        args = deepcopy(metadata['query_ref']['arguments'])
        if chart_change:
            from railway_engine.widgets.versions import WidgetVersions
            full = WidgetVersions(db).read(context,widget_ref['widget_id'])
            from railway_engine.widgets.versions.reconfigure import native_scope, query_scope
            scope = native_scope(full['spec'],full['execution'],source)
            geos,first,last = query_scope(scope,'series' if chart_change['kind']=='series' else 'period',
                chart_change['geos'],chart_change['period_from'],chart_change['period_to'])
            append_geos = tuple(geos)
            args.update(period_from=first,period_to=last)
        cat = _read_catalogue(db, context, [dict(metric_id=metadata['source_metadata']['metric_id'], geos=list(append_geos),
            period_from=args['period_from'], period_to=args['period_to'], frequency=args['frequency'],
            publisher_id=metadata['binding']['publisher_id'])])
        binding = next((b for b in cat['bindings'] if b['id']==metadata['binding']['binding_version_id']), None)
        if binding is None:
            raise CalculationError('SCOPE_MISMATCH', 'The saved binding is no longer available for a reference query.')
        cat['series'] = [s for s in cat['series'] if s['dataset_id']==binding['dataset_id']
            and s['frequency']==binding['frequency'] and s['dimensions'].get(binding['dimension_map']['geo']) in append_geos
            and all(s['dimensions'].get(k)==v for k,v in binding['native_filter'].items())]
        axis = periods(args['frequency'],args['period_from'],args['period_to'])
        selected_cells = [dict(binding_version_id=binding['id'],series_id=s['id'],
            geo=s['dimensions'][binding['dimension_map']['geo']],period=p) for s in cat['series'] for p in axis]
        prepared = db.execute('SELECT agent_v.ask_cells(%s,%s)',(Jsonb(context),Jsonb(selected_cells))).fetchone()[0]
        ids = {s['id'] for s in cat['series']}
        cat['observations'] = [o for o in cat['observations'] if o['series_id'] in ids and o['period_key'] in axis]
        fragment = _manifest(context, cat, prepared['observations'])
        merge_identities(manifest, {k:fragment[k]
            for k in ('catalogue','readings','captures','decisions','representations')})
        merge_snapshot(catalogue, cat)
        captures.extend(c for c in prepared['captures'] if c not in captures)
        observations.extend(r for r in prepared['observations'] if r not in observations)
    # The old and exact-cell readers have different metadata projections of
    # the same immutable record. Lineage has one edge per record, not per shape.
    observations = list({r['record_id']:r for r in observations}.values())
    captures = list({r['record_id']:r for r in captures}.values())
    extra = dict(manifest=manifest, widget_selection=selection, task_id=context['task_id'],
                 snapshot_data=pack([catalogue, captures], compress=True), evidence_manifest_sha='0'*64)
    return _persist(db, context, manifest, observations, extra, expires_at, cancel)


def merge_snapshot(target, source):
    for key, value in source.items():
        if key not in target:
            target[key] = deepcopy(value)
        elif isinstance(value, list):
            if key == 'observations':
                merged = {(r['series_id'],r['period_key']):r for r in target[key]}
                merged.update({(r['series_id'],r['period_key']):deepcopy(r) for r in value})
                target[key] = list(merged.values())
            elif all('id' in r for r in target[key]+value):
                merged = {r['id']:r for r in target[key]}
                merged.update({r['id']:deepcopy(r) for r in value})
                target[key] = list(merged.values())
            else:
                target[key].extend(deepcopy(row) for row in value if row not in target[key])
        elif target[key] != value:
            raise CalculationError('SCOPE_MISMATCH', 'Selected sources have incompatible catalogue pins.')
