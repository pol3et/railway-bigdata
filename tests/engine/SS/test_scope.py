"""Typed planning preserves the exact scoped selector and native value parity."""
import pytest
from railway_engine.catalogue import Catalogue
from railway_engine.tools.evidence.snapshot import load
from .fixtures import ask_value,freeze_planned,read_spec,QUESTION


@pytest.mark.parametrize('variant',['explicit','range-default','frequency-default','missing-endpoint','publisher'])
def test_selection_and_values_match_original(db,ctx,variant):
    old=Catalogue.from_connection(db,source_asof=ctx['source_asof'],system_asof=ctx['system_asof'])
    value=ask_value()
    if variant=='range-default':
        value['period']={'from':None,'to':None,'anchor':'full_range','origin':{'default':'period.full_range'}}
        value['steps']=[];value['outputs']=[{'show':'series'}]
        binding=next(b for b in old.snapshot['bindings'] if b['binding_key']=='eurostat.rail_pa_total.mio_pkm')
        value['publisher']={'id':binding['publisher_id'],'from':{'context':'fixture.interpretation'}}
    if variant=='frequency-default':value['frequency']={'value':'A','origin':{'default':'frequency.annual'}}
    if variant=='missing-endpoint':value=ask_value(last='2023')
    if variant=='publisher':
        binding=next(b for b in old.snapshot['bindings'] if b['source_key']=='ksh-statistics')
        value=ask_value(geos=('HU',))
        value['publisher']={'id':binding['publisher_id'],'from':{'context':'fixture.interpretation'}}
    frozen=freeze_planned(db,ctx,value)
    manifest=load(db,ctx,frozen.manifest_handle)
    assert manifest['catalogue']['projects']==[]
    assert {m['metric_key'] for m in manifest['catalogue']['metrics']}=={'rail.passenger_km'}
    rows=db.execute('SELECT series_id::text,period_key,value_num::text,record_id::text FROM agent_v.observations_at(%s,%s)',
        (ctx['source_asof'],ctx['system_asof'])).fetchall()
    expected={(sid,p):(v,r) for sid,p,v,r in rows}
    assert manifest['observations']
    for row in manifest['observations']:
        assert (row['value_num'],row['record_id'])==expected[row['series_id'],row['period_key']]
    assert all(not manifest['identity_manifest']['representations'][key] for key in
        ('documents','passages','pages','tables','cells','chunks','chunk_passages','embeddings'))
    assert frozen.pipeline.frequency=='A'


def test_preparation_never_calls_global_collectors(db,ctx):
    from railway_engine.tools.evidence.scoped import read_statistics,routing_candidates
    for query in (
        "CREATE OR REPLACE FUNCTION agent_v.manifest_candidates(family text,source_asof timestamptz,system_asof timestamptz) RETURNS jsonb LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'GLOBAL COLLECTOR'; END $$",
        "CREATE OR REPLACE FUNCTION catalog.read_reference(system_asof timestamptz,source_asof timestamptz) RETURNS jsonb LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'GLOBAL CATALOGUE'; END $$",
        "CREATE OR REPLACE FUNCTION agent_v.observation_occurrences(source_asof timestamptz,system_asof timestamptz) RETURNS TABLE(record_id uuid,reading_id uuid,fetch_id uuid) LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'GLOBAL OCCURRENCES'; END $$",
        "CREATE OR REPLACE FUNCTION core.readings_at(system_asof timestamptz DEFAULT statement_timestamp()) RETURNS SETOF core.reading LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'GLOBAL READINGS'; END $$"):
        db.execute(query)
    prepared=read_statistics(db,ctx,read_spec())
    assert prepared['observations'] and prepared['catalogue']['projects']==[]
    assert set(routing_candidates(db,ctx))=={'metrics','bindings','terms'}
    assert freeze_planned(db,ctx).pipeline.coverage['observed']>0
