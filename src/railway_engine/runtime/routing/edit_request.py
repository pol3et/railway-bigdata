"""Bind model-proposed edit operations to one host-verified widget identity."""
from dataclasses import dataclass, replace
from decimal import Decimal

from jsonschema import ValidationError
from railway_engine.calculations.contracts import validator
from railway_engine.statistics.types import ScopeError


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


@dataclass(frozen=True)
class EditSlots:
    widget_id: str
    version: int
    render_hash: str
    operations: tuple[EditOperation, ...]


def selected_edit(selection):
    if (len(selection) != 1 or selection[0].get('kind') != 'widget'
            or not all(selection[0].get(k) for k in ('widget_id', 'version', 'render_hash'))
            or type(selection[0]['version']) is not int or selection[0]['version'] < 1
            or any(selection[0].get(k) for k in ('row_ids', 'keys', 'column', 'range', 'passage_id', 'char_span'))):
        raise ScopeError('REQUEST_SCOPE_UNRESOLVED', 'Select exactly one current whole saved widget.')
    return {k: selection[0][k] for k in ('widget_id', 'version', 'render_hash')}


def resolve_edit_request(plan: dict, *, selection: list[dict]) -> EditSlots:
    pin = selected_edit(selection)
    try:
        validator('tools/plan_edit.model.schema.json').validate(plan)
    except ValidationError:
        raise ScopeError('INVALID_MODEL_OUTPUT', 'The edit plan is not a valid typed operation list.') from None
    operations = []
    for item in plan['operations']:
        kind = item['kind']
        allowed = {'index': ('base_period','scale'), 'append': ('geo',), 'status': ('status',)}.get(kind, ())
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
        else:
            label = {'filter_period':'Change the displayed period', 'swap_measure':'Change the displayed measure',
                     'unsupported':'Requested unsupported edit'}[kind]
        operations.append(EditOperation(str(len(operations)+1), kind, label, **item))
    if sum(o.kind=='index' for o in operations)>1 or sum(o.kind=='append' for o in operations)>1:
        raise ScopeError('REQUEST_SCOPE_AMBIGUOUS', 'Use one base period and one reference series per edit.')
    dependencies = tuple(o.id for o in operations if o.kind=='index')
    return EditSlots(**pin, operations=tuple(replace(o,depends_on=dependencies) if o.kind=='append' else o for o in operations))
