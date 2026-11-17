"""Synthetic safeguards; mutations affect the frozen fixture, never live data."""
from copy import deepcopy

from railway_engine.ask.catalogue import ReferenceData
from railway_engine.ask.compile import compile_ask
from .fixtures import Q1, TERRITORIES, ask, snapshot


def compile_value(value=None, data=None, **kwargs):
    return compile_ask(ask() if value is None else value, snapshot() if data is None else data,
                       question=kwargs.pop('question', Q1+' passenger kilometres fixture-publisher'),
                       reference=kwargs.pop('reference', ReferenceData(territories=TERRITORIES)), **kwargs)


def two_sources():
    value = ask()
    value['measures'].append({'metric': 'rail.passenger_km', 'from': {'heard': 'passenger kilometres'}})
    value['steps'].insert(0, {'op': 'append', 'source': 1})
    value['outputs'] = [{'show': 'step', 'step': 1}]
    return value


def endpoint(data, geo, period, **changes):
    ids = {s['id'] for s in data['series'] if s['dimensions']['geo'] == geo}
    for row in data['observations']:
        if row['series_id'] in ids and row['period_key'] == period:
            row.update(deepcopy(changes))


def semantics(data, metric='rail.passengers'):
    mid = next(m['id'] for m in data['metrics'] if m['metric_key'] == metric)
    ids = {b['semantics_id'] for b in data['bindings'] if b['metric_id'] == mid}
    return [s for s in data['semantics'] if s['id'] in ids]
