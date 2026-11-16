"""Freight uses the same strict three-dimension SDMX decoder as passengers."""
import json
from pathlib import Path

import pytest

from railway_engine.acquisition.stats.parser import parse_bytes, SchemaDrift


def test_freight_native_units():
    data = ("DATAFLOW,LAST UPDATE,freq,unit,geo,TIME_PERIOD,OBS_VALUE,OBS_FLAG,CONF_STATUS\n"
            "ESTAT:RAIL_GO_TOTAL(1.0),16/11/26,A,THS_T,AT,2023,100,p,\n"
            "ESTAT:RAIL_GO_TOTAL(1.0),16/11/26,A,MIO_TKM,HU,2023,200,,\n").encode()
    batch = parse_bytes(data, 'rail_go_total')
    assert [(c.dimensions['unit'], str(c.value_num)) for c in batch.cells] == [('THS_T', '100'), ('MIO_TKM', '200')]
    assert batch.counters['source_values'] == 2


def test_unknown_dimension_is_still_schema_drift():
    data = b'DATAFLOW,LAST UPDATE,freq,unit,geo,unknown,TIME_PERIOD,OBS_VALUE,OBS_FLAG,CONF_STATUS\nESTAT:RAIL_GO_TOTAL(1.0),now,A,THS_T,AT,x,2023,100,\n'
    with pytest.raises(SchemaDrift):
        parse_bytes(data, 'rail_go_total')


def test_freight_catalogue_has_distinct_native_measures_and_terms():
    config = json.loads((Path(__file__).resolve().parents[3]/'config/catalogue/reference.json').read_text())
    tables = config['tables']
    metrics = {m['metric_key']: m for m in tables['metric']}
    for key, unit in [('rail.freight_tonnes', 'THS_T'), ('rail.freight_tonne_km', 'MIO_TKM')]:
        metric = metrics[key]
        binding = next(b for b in tables['metric_binding'] if b['metric_id'] == metric['id'])
        assert binding['native_filter'] == {'freq': 'A', 'unit': unit}
        assert binding['conversion_scale'] == '1'
        assert any(p['metric_id'] == metric['id'] for p in tables['preference_policy'])
    terms = {t['term'] for t in tables['term'] if t['target_key'].startswith('rail.freight')}
    assert {'freight', 'goods transport', 'Güterverkehr', 'áruszállítás'} <= terms


def test_registered_freight_media_exceptions_keep_host_boundary():
    from railway_engine.acquisition.gateway.gateway import accepted_media
    url = 'https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/data/rail_go_total'
    assert 'application/vnd.sdmx.data+csv' in accepted_media('eurostat-statistics', url)
    assert 'application/vnd.sdmx.data+csv' not in accepted_media('eurostat-statistics', url.replace('ec.europa.eu', 'example.com'))
    assert 'application/vnd.sdmx.data+csv' not in accepted_media('eurostat-statistics', url.replace('rail_go_total', 'unregistered'))
