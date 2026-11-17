"""Synthetic cells: test counts are not claims about the live publisher dataset."""
import json
from copy import deepcopy
from pathlib import Path
from uuid import uuid5, NAMESPACE_URL

ROOT = Path(__file__).resolve().parents[3]
Q1 = 'passengers in hungurary in 2010-2015 vs austria'
Q2 = 'rail passenger kilometres in AT in 2025 in all countries'

def ask(question=1):
    return dict(schema='ask/2', skill='statistics',
        measures=[{'metric': 'rail.passengers' if question == 1 else 'rail.passenger_km',
                   'from': {'heard': 'passengers' if question == 1 else 'rail passenger kilometres'}}],
        geos=[{'id': 'HU', 'from': {'heard': 'hungurary'}}, {'id': 'AT', 'from': {'heard': 'austria'}}] if question == 1 else [],
        geo_set=None if question == 1 else {'id': 'all_reporting', 'from': {'heard': 'all countries'}},
        highlight=[] if question == 1 else [{'id': 'AT', 'from': {'heard': 'AT'}}],
        period={'from': '2010' if question == 1 else '2025', 'to': '2015' if question == 1 else '2025',
                'origin': {'heard': '2010-2015' if question == 1 else '2025'}},
        frequency={'value': 'A', 'origin': {'default': 'frequency.annual'}}, publisher=None,
        steps=[{'op': 'change.pct', 'from': '2010', 'to': '2015', 'by': 'geo'}] if question == 1 else
              [{'op': 'select_point', 'period': '2025'}, {'op': 'rank', 'order': 'desc'}],
        outputs=[{'show': 'series'}, {'show': 'step', 'step': 0}] if question == 1 else [{'show': 'step', 'step': 1, 'highlight': True}],
        missing='keep_gaps', not_applied=[], assumptions=[])

def snapshot():
    rows = json.loads((ROOT / 'config/catalogue/reference.json').read_text())['tables']
    snap = {k: deepcopy(rows[v]) for k, v in [('metrics','metric'),('semantics','column_semantics'),
        ('bindings','metric_binding'),('policies','preference_policy'),('rules','preference_rule'),('terms','term')]}
    for values in snap.values():
        for row in values: row['status'] = 'accepted'
    snap.update(series=[], observations=[], projects=[])
    geos = [g['code'] for g in json.loads((ROOT/'config/catalogue/geographies.json').read_text())['geographies'] if g.get('iso') and g['code'] not in ('MD','UA')]
    for b in snap['bindings']:
        b.update(publisher_id='fixture-publisher', publisher_label='Synthetic publisher', source_key='eurostat-statistics')
        if not b['binding_key'].startswith('eurostat.') or b['frequency'] != 'A': continue
        for i, geo in enumerate(geos + ['EU27_2020']):
            sid = str(uuid5(NAMESPACE_URL, b['binding_key'] + geo))
            snap['series'].append(dict(id=sid, dataset_id=b['dataset_id'], frequency='A', dimensions=b['native_filter'] | {'geo': geo}))
            for year in list(range(2010, 2016)) + [2025]:
                missing = (geo == 'HU' and year == 2015) or (geo in ['BE', 'ME', 'UK'] and year == 2025)
                rid = str(uuid5(NAMESPACE_URL, sid + str(year)))
                snap['observations'].append(dict(series_id=sid, period_key=str(year), record_id=rid,
                    evidence_id=str(uuid5(NAMESPACE_URL, 'evidence'+rid)), has_value=not missing,
                    value_num=None if missing else str((i+1)*100+year-2010), value_status=None if missing else 'observed',
                    missing_reason='not_observed' if missing else None, flags=[], cell_flags=[]))
    snap['captures']=[dict(record_id=o['record_id'],evidence_id=o['evidence_id'],
        publisher='Synthetic publisher',title='Synthetic B1 coverage fixture',edition_id=str(uuid5(NAMESPACE_URL,'B1 synthetic edition')),
        known_from='2026-11-17T00:00:00Z') for o in snap['observations']]
    return snap

TERRITORIES = {'schema_version':1, 'cldr_version':'fixture', 'sources':[], 'territories': [
    {'code':code, 'is_iso_3166':True, 'held':held, 'catalogue_code':code if held else None,
     'names':{'en':name}, 'aliases':{'en':[]}}
    for code,name,held in [('AU','Australia',False),('AT','Austria',True),('HU','Hungary',True)]]}
