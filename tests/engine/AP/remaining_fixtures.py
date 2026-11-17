"""Typed requests; synthetic coverage is never a claim about held live data."""
from copy import deepcopy

from .fixtures import Q1, Q2, ask, snapshot


def normalized(kind='per_capita'):
    value = ask()
    value['normalization'] = {'kind': kind, 'denominator': None, 'origin': {'heard': kind}}
    return value, Q1+' '+kind


def future(*, step=False, cohort=False):
    value, question = (ask(2), Q2) if cohort else (ask(), Q1)
    if step:
        value['steps'] = [{'op': 'select_point', 'period': '2026'}]
        value['outputs'] = [{'show': 'step', 'step': 0}]
    else:
        value['period'].update({'from': '2026', 'to': '2028', 'origin': {'heard': '2026-2028'}})
        value['steps'] = []
        value['outputs'] = [{'show': 'series'}]
    return value, question+' 2026-2028'


def quarterly():
    data = snapshot()
    mid = next(m['id'] for m in data['metrics'] if m['metric_key'] == 'rail.passengers')
    binding = next(b for b in data['bindings'] if b['metric_id'] == mid and b['frequency'] == 'A' and b['binding_key'].startswith('eurostat.'))
    data['bindings'] = [binding]
    binding['frequency'] = 'Q'
    for policy in data['policies']:
        if policy['metric_id'] == mid:
            policy['scope']['primary_classes']['Q'] = binding['comparability_class']
    for rule in data['rules']:
        if rule['binding_id'] == binding['id']:
            rule['conditions']['frequency'] = 'Q'
    data['series'] = [s for s in data['series'] if s['dataset_id'] == binding['dataset_id']]
    for series in data['series']:
        series['frequency'] = 'Q'
    ids = {s['id'] for s in data['series']}
    data['observations'] = [o for o in data['observations'] if o['series_id'] in ids and o['period_key'] in ('2010', '2011', '2012', '2013')]
    for row in data['observations']:
        row['period_key'] = '2010-Q'+str(int(row['period_key'])-2009)
    value = ask()
    value['frequency'] = {'value': 'Q', 'origin': {'heard': 'quarterly'}}
    value['period'].update({'from': '2010-Q1', 'to': '2011-Q1'})
    value.update(steps=[], outputs=[{'show': 'series'}])
    return value, data, Q1+' quarterly'


def combined():
    value, question = normalized()
    value['period'].update({'from': '2026', 'to': '2028', 'origin': {'heard': '2026-2028'}})
    value['steps'] = [{'op': 'select_point', 'period': '2028'}, {'op': 'aggregate', 'fn': 'sum', 'across': 'geo'}]
    value['outputs'] = [{'show': 'step', 'step': 1}]
    return value, question+' 2026-2028'
