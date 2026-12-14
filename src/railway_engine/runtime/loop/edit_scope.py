"""Host-owned admission, saved-effect checks and per-clause completion proof."""
from copy import deepcopy
from dataclasses import asdict, dataclass, fields, replace
from decimal import Decimal, InvalidOperation

from railway_engine.catalogue.service import periods
from railway_engine.runtime.routing.edit_request import EditSlots, EditOperation, resolve_edit_request
from railway_engine.statistics.types import ScopeError


@dataclass(frozen=True)
class EditScope(EditSlots):
    schema_version: int
    manifest_handle: str
    source_handle: str
    metric_id: str
    binding_id: str
    binding_version_id: str
    frequency: str
    period_from: str
    period_to: str
    field: str
    per: tuple[str, ...]
    definition_id: str
    unit: str
    publisher_id: str
    existing_index: bool
    geos: tuple[str, ...] = ()


@dataclass(frozen=True)
class Admission:
    operation_id: str | None
    arguments: dict
    name: str


@dataclass(frozen=True)
class EditCompletion:
    answer_status: str
    answer_reason: str | None
    run_status: str
    finish_reason: str
    limitations: tuple[str, ...]
    widget_refs: tuple[dict, ...]


def mismatch(message='The proposed edit differs from the requested edit.'):
    raise ScopeError('REQUEST_SCOPE_MISMATCH', message)


def bind_edit_scope(slots: EditSlots, *, widget: dict, source: dict, manifest_handle: str) -> EditScope:
    try:
        spec, extra = widget['spec'], source['render_tables']
        meta, binding, query = extra['source_metadata'], extra['binding'], extra['query_ref']
        if (not widget['ok'] or spec['id'] != slots.widget_id or spec['version'] != slots.version
                or widget['presentation']['render_hash'] != slots.render_hash):
            raise ScopeError('STALE_VERSION', 'The selected widget has changed.')
        derived=source['kind']=='analysis' and bool(extra.get('pipeline_sha256'))
        if derived and any(op.kind not in ('status','unsupported','filter_period','swap_measure') for op in slots.operations):
            mismatch('Select the original native series for arithmetic edits; this analysis supports status marks.')
        if (source['kind'] not in ('stats_query','analysis') or (source['kind']=='analysis' and not derived)
                or spec['sources'][0]['handle'] != source['handle']
                or query['tool'] != 'stats_query' or (meta['value_field'] != 'value' and not derived)
                or meta['period_field'] != 'period' or list(meta['series_key']) != ['geo']
                or list(meta['row_key']) != ['geo', 'period']):
            mismatch('This saved source has no supported native statistical edit scope.')
        args = query['arguments']
        if (args['rollup_to'] is not None or args['as_of'] is not None or args['other_publishers'] != 'none'
                or args['dim1'] is not None or args['dim2'] is not None or args['values1'] or args['values2']):
            mismatch('The selected source needs unsupported filter or frequency semantics.')
        shown = spec['view']['slots']['y']
        indexed = any(s['op'] == 'rescale' and s.get('as') == shown for s in spec['steps'])
        if shown != meta['value_field'] and not indexed:
            mismatch('The displayed field has no supported edit binding.')
        operations=[]
        for op in slots.operations:
            if op.kind == 'filter_period' and (op.period_from or op.period_to):
                first, last = op.period_from or args['period_from'], op.period_to or args['period_to']
                if first > last: mismatch('The resolved period start is after its end.')
                op = replace(op, period_from=first, period_to=last, label='Show periods '+first+' to '+last)
            operations.append(op)
        bound_slots = {f.name: getattr(slots, f.name) for f in fields(EditSlots)} | dict(operations=tuple(operations))
        return EditScope(**bound_slots, schema_version=1,
            manifest_handle=manifest_handle, source_handle=source['handle'], metric_id=meta['metric_id'],
            binding_id=binding['binding_id'], binding_version_id=binding['binding_version_id'],
            frequency=meta['frequency'], period_from=args['period_from'], period_to=args['period_to'],
            field=meta['value_field'], per=tuple(meta['series_key']), definition_id=meta['definition_id'],
            unit=binding['unit'], publisher_id=binding['publisher_id'], existing_index=indexed,
            geos=tuple(sorted({r['values']['geo'] for r in widget['execution']['table']})))
    except (KeyError, IndexError, TypeError) as exc:
        raise ScopeError('REQUEST_SCOPE_UNRESOLVED', 'Saved source metadata is unavailable.') from exc


def outcome(state='pending', code=None, version=None, tool_call_id=None):
    return dict(state=state, code=code, version=version, tool_call_id=tool_call_id)


def initial_outcomes(scope):
    result = {}
    for op in scope.operations:
        if op.kind in ('unsupported','swap_measure') or (op.kind == 'filter_period' and op.period_from is None and op.period_to is None):
            code = {'filter_period':'PERIOD_EDIT_UNAVAILABLE','swap_measure':'MEASURE_EDIT_UNAVAILABLE'}.get(op.kind,'UNSUPPORTED_FEATURE')
            result[op.id] = outcome('refused', code)
        elif op.kind == 'index' and scope.existing_index:
            result[op.id] = outcome('refused', 'BASE_CONTROL_REQUIRED')
        else:
            result[op.id] = outcome()
    block_dependencies(scope, result)
    return result


def block_dependencies(scope, outcomes):
    for op in scope.operations:
        if outcomes[op.id]['state'] in ('pending', 'asked') and any(
                outcomes[d]['state'] in ('refused', 'blocked') for d in op.depends_on):
            outcomes[op.id] = outcome('blocked', 'DEPENDENCY_REFUSED')


def _decimal(value):
    try:
        result = Decimal(value if value is not None else '100')
        if not result.is_finite(): mismatch()
        return result
    except (InvalidOperation, ValueError, TypeError):
        mismatch()


def check_append_query(scope, a):
    if (a['metric_id'] != scope.metric_id or a['binding_id'] not in (None, scope.binding_id, scope.binding_version_id)
            or a['geo'] != [next(o.geo for o in scope.operations if o.kind=='append')] or a['frequency'] != scope.frequency
            or a['period_from'] != scope.period_from or a['period_to'] != scope.period_to
            or a['rollup_to'] is not None or a['as_of'] is not None or a['other_publishers'] != 'none'
            or a['dim1'] is not None or a['dim2'] is not None or a['values1'] or a['values2']
            or a['group_by'] not in ([], ['geo'])):
        mismatch('The append query must preserve the saved measure, binding, frequency and range.')


def check_append_source(scope, source, handle):
    chart = next((o for o in scope.operations if o.kind in ('series','filter_period') and (o.kind!='filter_period' or o.period_from or o.period_to)),None)
    if chart:
        from railway_engine.widgets.versions.reconfigure import check_source, query_scope
        expected = dict(asdict(scope),geos=list(scope.geos))
        target = query_scope(expected,'series' if chart.kind=='series' else 'period',chart.geos,chart.period_from,chart.period_to)
        if source['handle'] != handle: mismatch()
        check_source(expected,source,target,scope.manifest_handle)
        return
    try:
        extra = source['render_tables']
        if source['handle'] != handle or source['kind'] != 'stats_query' or extra['manifest_handle'] != scope.manifest_handle:
            mismatch('The append handle is not a result of this frozen task.')
        if extra['query_ref']['tool'] != 'stats_query': mismatch()
        check_append_query(scope, extra['query_ref']['arguments'])
        meta, binding = extra['source_metadata'], extra['binding']
        if (meta['metric_id'] != scope.metric_id or meta['definition_id'] != scope.definition_id
                or meta['frequency'] != scope.frequency or meta['value_field'] != scope.field
                or meta['period_field'] != 'period' or tuple(meta['series_key']) != scope.per
                or list(meta['row_key']) != ['geo', 'period']
                or binding['binding_id'] != scope.binding_id or binding['binding_version_id'] != scope.binding_version_id
                or binding['publisher_id'] != scope.publisher_id or binding['unit'] != scope.unit
                or next((c['unit_code'] for c in source['columns'] if c['name'] == scope.field), None) != scope.unit):
            mismatch('The append result has a different native definition.')
        geo = next(o.geo for o in scope.operations if o.kind=='append')
        expected = {(geo, p) for p in periods(scope.frequency, scope.period_from, scope.period_to)}
        keys, ids = set(), set()
        for row in source['data']:
            key = (row['values']['geo'], row['values']['period'])
            if key not in expected or key in keys or row['row_id'] in ids: mismatch()
            keys.add(key); ids.add(row['row_id'])
            cell = row['cells'][scope.field]
            if cell['value'] != row['values'][scope.field]: mismatch()
            if cell['value'] is not None and (not row['evidence_ids'] or not extra['row_lineage'].get(row['row_id'])):
                mismatch('The append result lacks value lineage.')
        if keys != expected: mismatch('The complete append grid is required.')
    except (KeyError, TypeError) as exc:
        raise ScopeError('REQUEST_SCOPE_MISMATCH', 'The append result is incomplete.') from exc


def admit_edit_call(scope: EditScope, outcomes: dict, name: str, arguments: dict, *, source: dict | None) -> Admission:
    a = arguments
    chart = next((o for o in scope.operations if o.kind in ('view','series','filter_period') and outcomes[o.id]['state']=='pending'), None)
    if chart is not None and name in ('widget_reconfigure','stats_query','catalog_search'):
        from railway_engine.widgets.versions.reconfigure import check_query, check_source, query_scope
        from dataclasses import asdict
        expected = dict(asdict(scope), geos=list(scope.geos))
        kind = {'view':'view','series':'series','filter_period':'period'}[chart.kind]
        target = None if kind=='view' else query_scope(expected,kind,chart.geos,chart.period_from,chart.period_to)
        if name == 'stats_query':
            if target is None: mismatch('A view change needs no new observations.')
            check_query(expected,a,target)
        elif name == 'catalog_search':
            if target is None or a['metric_id'] not in (None,scope.metric_id) or a['binding_id'] not in (None,scope.binding_id,scope.binding_version_id) or a['as_of'] is not None: mismatch()
        else:
            if kind == 'period' and (a['period_from'] is not None or a['period_to'] is not None):
                a = a | dict(period_from=a['period_from'] or scope.period_from, period_to=a['period_to'] or scope.period_to)
            if (a['widget_id'] != scope.widget_id or a['kind'] != kind or a['preset'] != chart.preset
                    or (tuple(sorted(a['geos'])) if a['geos'] else None) != chart.geos
                    or a['period_from'] != chart.period_from or a['period_to'] != chart.period_to): mismatch()
            if target is None:
                if a['handle'] is not None: mismatch()
            else:
                if source is None or source['handle'] != a['handle']: mismatch()
                check_source(expected,source,target,scope.manifest_handle)
        return Admission(chart.id,deepcopy(a),name)
    kind = {'step_rescale': 'index', 'step_append': 'append', 'stats_query': 'append',
            'catalog_search': 'append', 'widget_annotate': 'status'}.get(name)
    pending = [o for o in scope.operations if o.kind == kind and outcomes[o.id]['state'] == 'pending']
    if kind == 'status': pending = [o for o in pending if o.status == a['status']]
    if not pending: mismatch('This call does not address an unmet requested edit.')
    op = pending[0]
    if any(outcomes[d]['state'] != 'applied' for d in op.depends_on):
        mismatch('The append depends on the requested index succeeding first.')
    if kind == 'append' and op.geo is None:
        raise ScopeError('EU_MEANING', 'Choose the meaning of EU average before appending.')
    if name in ('step_rescale', 'step_append', 'widget_annotate') and a['widget_id'] != scope.widget_id:
        raise ScopeError('SCOPE_MISMATCH', 'The edit target cannot change.')
    if name == 'step_rescale':
        if (a['method'] != 'index_base' or a['base_period'] != op.base_period or a['base_item'] is not None
                or _decimal(a['scale']) != _decimal(op.scale) or a['show'] is not True or a['position'] != 'auto'
                or a['field'] not in (None, scope.field) or (a['per'] is not None and tuple(a['per']) != scope.per)):
            mismatch()
    elif name == 'widget_annotate':
        if (a['kind'] != 'status_callout' or any(a[k] is not None for k in ('text','axis','value','value_end','row_id'))
                or a['evidence_ids'] not in (None, [])):
            mismatch('Only the requested all-row derived status callout is admitted.')
    elif name == 'stats_query':
        check_append_query(scope, a)
    elif name == 'step_append':
        if a['position'] != 'auto' or a['show'] is not True or source is None: mismatch()
        check_append_source(scope, source, a['handle'])
    elif name == 'catalog_search':
        if a['metric_id'] not in (None, scope.metric_id) or a['binding_id'] not in (None, scope.binding_id, scope.binding_version_id) or a['as_of'] is not None:
            mismatch()
    return Admission(op.id, deepcopy(a), name)


def check_edit_receipt(scope: EditScope, admission: Admission, before: dict, after: dict, *, tool_call_id: str) -> None:
    try:
        old, spec, version = before['spec'], after['spec'], after['version']
        if (not after['ok'] or spec['id'] != scope.widget_id or spec['version'] != old['version'] + 1
                or version['version'] != spec['version'] or version['parent_version'] != old['version']
                or version['call_id'] != tool_call_id or version['origin'] != 'chat'):
            mismatch('The saved receipt does not identify the admitted edit.')
        a, name = admission.arguments, admission.name
        if name in ('step_rescale', 'step_append'):
            prior = {s['id']: s for s in old['steps']}
            added = [s for s in spec['steps'] if s['id'] not in prior]
            if len(added) != 1 or any(s != next((n for n in spec['steps'] if n['id'] == s['id']), None) for s in old['steps']): mismatch()
            step = added[0]
            if not step['enabled'] or step['source_id'] != 'source': mismatch()
            if name == 'step_rescale':
                if (step['op'] != 'rescale' or step['method'] != 'index_base' or step['basis'] != 'period'
                        or step['base_period'] != a['base_period'] or step['base_item'] is not None
                        or step['field'] != scope.field or tuple(step['per']) != scope.per or step['order_by'] != 'period'
                        or _decimal(step['scale']) != _decimal(a['scale']) or spec['view']['slots']['y'] != step['as']): mismatch()
            elif (step['op'] != 'append' or not any(s['id'] == step['right_source'] and s['handle'] == a['handle'] for s in spec['sources'])):
                mismatch()
        elif name == 'widget_annotate':
            added = [n for n in spec['annotations'] if n['id'] not in {o['id'] for o in old['annotations']}]
            if len(added) != 1 or spec['steps'] != old['steps']: mismatch()
            note = added[0]
            from railway_engine.widgets.versions.display import annotation_text
            if (note['kind'] != 'status_callout' or note['status'] != a['status'] or note['row_ids']
                    or note['text'] != annotation_text(a)):
                mismatch()
    except (KeyError, TypeError) as exc:
        raise ScopeError('REQUEST_SCOPE_MISMATCH', 'The saved edit receipt is incomplete.') from exc


def finish_edit(scope: EditScope, outcomes: dict, *, head: dict | None, stop_code: str | None) -> EditCompletion:
    block_dependencies(scope, outcomes)
    for op in scope.operations:
        if outcomes[op.id]['state'] == 'pending':
            outcomes[op.id] = outcome('refused', stop_code or 'EDIT_INCOMPLETE')
    applied = [o for o in outcomes.values() if o['state'] == 'applied']
    asked = any(o['state'] == 'asked' for o in outcomes.values())
    current = bool(head and head.get('ok') and head['spec']['id'] == scope.widget_id
        and head['spec']['version'] == scope.version and head['presentation']['render_hash'] == scope.render_hash)
    if not current and not stop_code: stop_code = 'STALE_VERSION'
    status = 'needs_input' if asked and not stop_code else ('partial' if applied else 'refused')
    if len(applied) == len(outcomes) and current and not stop_code: status = 'completed'
    code = stop_code or ('EU_MEANING' if asked else next((o['code'] for o in outcomes.values() if o['code']), 'edited'))
    reason = ('awaiting_choice' if status == 'needs_input' else 'budget_reached' if code in ('TIMEOUT','BUDGET_REACHED')
              else 'no_progress' if code in ('EDIT_INCOMPLETE','NO_PROGRESS') else None)
    lines = []
    for op in scope.operations:
        item = outcomes[op.id]
        detail = f"saved v{item['version']}" if item['state'] == 'applied' else item['code'] or 'awaiting choice'
        if item['code'] == 'BASE_CONTROL_REQUIRED': detail += '; use the base-period control'
        if item['code'] == 'BASE_MISSING': detail += '; no usable value at the selected index base'
        if item['code'] in ('PERIOD_EDIT_UNAVAILABLE','MEASURE_EDIT_UNAVAILABLE'):
            detail = 'This widget tool cannot change its '+('period' if op.kind=='filter_period' else 'measure')+'; use a new statistics question.'
        lines.append(f'{op.label}: {item["state"]} ({detail}).'[:200])
    if stop_code and all(o['state'] == 'applied' for o in outcomes.values()):
        lines[-1] = (lines[-1] + f' Turn stopped: {stop_code}.')[:200]
    refs = (dict(widget_id=scope.widget_id, version=head['spec']['version']),) if applied and head and head.get('ok') else ()
    return EditCompletion(status, reason, 'cancelled' if code == 'CANCELLED' and not applied else status, code, tuple(lines), refs)


def restore_scope(payload):
    """Strict versioned private payload; no legacy inference or permissive defaults."""
    try:
        raw, ledger = payload['edit_scope'], deepcopy(payload['edit_outcomes'])
        if set(raw) != {f.name for f in fields(EditScope)} or type(raw['schema_version']) is not int or raw['schema_version'] != 1:
            raise ValueError()
        raw = deepcopy(raw)
        if not isinstance(raw['operations'], list) or not 1 <= len(raw['operations']) <= 8: raise ValueError()
        operations = []
        for item in raw['operations']:
            if set(item) != {f.name for f in fields(EditOperation)}: raise ValueError()
            if item['kind'] not in ('index','append','status','unsupported','filter_period','swap_measure','view','series'): raise ValueError()
            if not all(isinstance(item[k],str) for k in ('id','request_span','label')): raise ValueError()
            if not isinstance(item['depends_on'], list): raise ValueError()
            canonical = resolve_edit_request(dict(operations=[{k:item[k] for k in ('kind','base_period','scale','geo','status','preset','geos','period_from','period_to')}]), selection=[dict(kind='widget',
                widget_id=raw['widget_id'],version=raw['version'],render_hash=raw['render_hash'])]).operations
            if len(canonical) != 1 or any(getattr(canonical[0], key) != item[key]
                    for key in ('kind','base_period','scale','geo','status','preset','period_from','period_to','label','request_span')):
                raise ValueError()
            item['geos'] = tuple(item['geos']) if item['geos'] else None
            if canonical[0].geos != item['geos']: raise ValueError()
            item['depends_on'] = tuple(item['depends_on'])
            operations.append(EditOperation(**item))
        raw['operations'], raw['per'] = tuple(operations), tuple(raw['per'])
        raw['geos'] = tuple(raw['geos'])
        if (type(raw['version']) is not int or raw['version'] < 1 or type(raw['existing_index']) is not bool
                or any(not isinstance(raw[k], str) or not raw[k] for k in ('widget_id','render_hash','manifest_handle','source_handle',
                    'metric_id','binding_id','binding_version_id','frequency','period_from','period_to','field','definition_id','unit','publisher_id'))):
            raise ValueError()
        scope = EditScope(**raw)
        ids = {o.id for o in operations}
        if len(ids) != len(operations) or set(ledger) != ids: raise ValueError()
        for op in operations:
            item = ledger[op.id]
            if (set(item) != {'state','code','version','tool_call_id'} or item['state'] not in ('applied','refused','asked','blocked')
                    or not set(op.depends_on) <= ids or op.id in op.depends_on): raise ValueError()
            if item['state'] == 'applied' and (type(item['version']) is not int or item['version'] > scope.version or not isinstance(item['tool_call_id'],str)):
                raise ValueError()
            if item['state'] == 'asked' and (op.kind != 'append' or op.geo is not None): raise ValueError()
        if sum(o['state'] == 'asked' for o in ledger.values()) != 1: raise ValueError()
        if any(payload[k] != raw[k] for k in ('widget_id','version','render_hash','manifest_handle')): raise ValueError()
        return scope, ledger
    except (KeyError, TypeError, ValueError, ScopeError) as exc:
        raise ScopeError('EDIT_SCOPE_UNAVAILABLE', 'This pending question has no valid saved edit scope; saved versions remain available.') from exc
