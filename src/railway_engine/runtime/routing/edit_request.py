"""Bind model-proposed edit operations to one host-verified widget identity."""
from dataclasses import dataclass, replace
from decimal import Decimal

from jsonschema import ValidationError
from railway_engine.calculations.contracts import validator
from railway_engine.statistics.types import ScopeError


CHART_CONTEXT_KINDS = ('widget','point','range','row','cell','series')


@dataclass(frozen=True)
class EditOperation:
    id: str
    request_span: str
    label: str
    kind: str
    base_period: str | None = None
    scale: str | None = None
    geo: str | None = None
    status: str | None = None
    depends_on: tuple[str, ...] = ()
    preset: str | None = None
    geos: tuple[str, ...] | None = None
    period_from: str | None = None
    period_to: str | None = None


@dataclass(frozen=True)
class EditSlots:
    widget_id: str
    version: int
    render_hash: str
    operations: tuple[EditOperation, ...]


def selected_edit(selection, *, allow_chart_context=False):
    if (len(selection) != 1 or selection[0].get('kind') not in (CHART_CONTEXT_KINDS if allow_chart_context else ('widget',))
            or not all(selection[0].get(k) for k in ('widget_id', 'version', 'render_hash'))
            or type(selection[0]['version']) is not int or selection[0]['version'] < 1
            or (not allow_chart_context and any(selection[0].get(k) for k in ('row_ids', 'keys', 'column', 'range', 'passage_id', 'char_span')))):
        raise ScopeError('REQUEST_SCOPE_UNRESOLVED', 'Select exactly one current whole saved widget.')
    return {k: selection[0][k] for k in ('widget_id', 'version', 'render_hash')}


def resolve_edit_request(plan: dict, *, selection: list[dict]) -> EditSlots:
    try:
        validator('tools/plan_edit.model.schema.json').validate(plan)
    except ValidationError:
        raise ScopeError('INVALID_MODEL_OUTPUT', 'The edit plan is not a valid typed operation list.') from None
    chart_context = all(i['kind'] in ('view','series','filter_period','append') for i in plan['operations'])
    pin = selected_edit(selection, allow_chart_context=chart_context)
    operations = []
    for item in plan['operations']:
        item = dict(preset=None, geos=None, period_from=None, period_to=None) | item
        kind = item['kind']
        allowed = {'index': ('base_period','scale'), 'append': ('geo',), 'status': ('status',),
                   'view': ('preset',), 'series': ('geos',), 'filter_period': ('period_from','period_to')}.get(kind, ())
        if any(value is not None for key,value in item.items() if key != 'kind' and key not in allowed):
            raise ScopeError('INVALID_MODEL_OUTPUT', 'The edit plan mixes incompatible operation parameters.')
        if kind == 'index':
            item = item | {'scale': '100' if item['scale'] is None else item['scale']}
            if item['base_period'] is None or Decimal(item['scale']) <= 0:
                raise ScopeError('INVALID_MODEL_OUTPUT', 'Indexing needs an explicit base period and positive scale.')
            label = f"Index to {item['base_period']} = {item['scale']}"
        elif kind == 'append':
            label = 'Append reference series' if item['geo'] else 'EU reference meaning'
        elif kind == 'status':
            if item['status'] is None:
                raise ScopeError('INVALID_MODEL_OUTPUT', 'Status marking needs a supported status.')
            label = f"Show {item['status']} values"
        elif kind == 'view':
            if item['preset'] is None:
                raise ScopeError('INVALID_MODEL_OUTPUT', 'A chart type change needs a preset.')
            label = 'Change chart type to '+item['preset']
        elif kind == 'series':
            if not item['geos']:
                raise ScopeError('INVALID_MODEL_OUTPUT', 'A series change needs the complete desired country list.')
            item['geos'] = tuple(sorted(item['geos']))
            label = 'Show countries '+', '.join(item['geos'])
        elif kind == 'filter_period' and (item['period_from'] is not None or item['period_to'] is not None):
            if item['period_from'] and item['period_to'] and item['period_from'] > item['period_to']:
                raise ScopeError('INVALID_MODEL_OUTPUT', 'A period change needs an ordered start and end.')
            label = ('Show periods '+item['period_from']+' to '+item['period_to']
                     if item['period_from'] and item['period_to'] else 'Change the displayed period')
        else:
            label = {'filter_period':'Change the displayed period', 'swap_measure':'Change the displayed measure',
                     'unsupported':'Requested unsupported edit'}[kind]
        operations.append(EditOperation(str(len(operations)+1), kind, label, **item))
    if sum(o.kind=='index' for o in operations)>1 or sum(o.kind=='append' for o in operations)>1:
        raise ScopeError('REQUEST_SCOPE_AMBIGUOUS', 'Use one base period and one reference series per edit.')
    for kind in ('view','series','filter_period'):
        if sum(o.kind == kind for o in operations) > 1:
            raise ScopeError('REQUEST_SCOPE_AMBIGUOUS', 'Specify one target for each chart control.')
    dependencies = tuple(o.id for o in operations if o.kind=='index')
    return EditSlots(**pin, operations=tuple(replace(o,depends_on=dependencies) if o.kind=='append' else o for o in operations))


def chart_change(operations):
    """One declarative target for all compatible controls of one widget."""
    controls = {o.kind:o for o in operations if o.kind in ('view','series','filter_period')
                and (o.kind != 'filter_period' or o.period_from or o.period_to)}
    if not controls:
        return None
    series, period, view = (controls.get(k) for k in ('series','filter_period','view'))
    return dict(kind='series' if series else 'period' if period else 'view',
        geos=series.geos if series else None, preset=view.preset if view else None,
        period_from=period.period_from if period else None, period_to=period.period_to if period else None)
