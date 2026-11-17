"""Complete synthetic annual and quarterly evidence, explicitly not live data."""
from copy import deepcopy
from uuid import NAMESPACE_URL, uuid5
from .fixtures import snapshot


def arithmetic_snapshot():
    data=snapshot()
    existing={(s['dataset_id'],s['frequency'],tuple(sorted(s['dimensions'].items()))):s for s in data['series']}
    for binding in data['bindings']:
        if not binding['binding_key'].startswith('eurostat.'): continue
        for geo in ('HU','AT','EU27_2020'):
            dims=binding['native_filter']|{'geo':geo}
            key=(binding['dataset_id'],binding['frequency'],tuple(sorted(dims.items())))
            if key not in existing:
                series=dict(id=str(uuid5(NAMESPACE_URL,str(key))),dataset_id=binding['dataset_id'],frequency=binding['frequency'],dimensions=dims)
                data['series'].append(series); existing[key]=series
    present={(o['series_id'],o['period_key']) for o in data['observations']}
    for series in data['series']:
        for year in range(2010,2026):
            axis=[str(year)] if series['frequency']=='A' else [f'{year}-Q{q}' for q in range(1,5)]
            for period in axis:
                if (series['id'],period) in present: continue
                rid=str(uuid5(NAMESPACE_URL,series['id']+period))
                value=str((year-2000)*100+(int(period[-1])*10 if series['frequency']=='Q' else 0))
                data['observations'].append(dict(series_id=series['id'],period_key=period,record_id=rid,
                    evidence_id=str(uuid5(NAMESPACE_URL,'evidence'+rid)),has_value=True,value_num=value,
                    value_status='observed',missing_reason=None,flags=[],cell_flags=[]))
    data['captures']=[dict(record_id=o['record_id'],evidence_id=o['evidence_id'],publisher='Synthetic publisher',
        title='Synthetic arithmetic fixture',edition_id=str(uuid5(NAMESPACE_URL,'arithmetic-fixture')),
        known_from='2026-11-17T00:00:00Z') for o in data['observations']]
    return data
