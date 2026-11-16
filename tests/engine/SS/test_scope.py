"""U1/U3/U4: real accepted catalogue, exact scoped values and binding parity."""
from dataclasses import asdict
import pytest
from psycopg.types.json import Jsonb
from railway_engine.catalogue import Catalogue
from railway_engine.runtime.routing.statistics import resolve_request, candidate_projection
from railway_engine.runtime.loop.statistics_scope import bind_scope
from .fixtures import QUESTION, expiry


@pytest.mark.parametrize('question', [QUESTION, QUESTION.replace(' from 2010 to 2014', ''),
    QUESTION.replace('annual ', ''), QUESTION.replace('2014', '2023'),
    QUESTION.replace('Hungary and Austria', 'Hungary').replace('annual ', 'annual KSH ')])
def test_selection_and_values_match_original(db, ctx, question):
    from railway_engine.runtime.loop.statistics_snapshot import freeze_statistics
    from railway_engine.tools.evidence.snapshot import load
    old = Catalogue.from_connection(db, source_asof=ctx['source_asof'], system_asof=ctx['system_asof'])
    # Use the actual accepted publisher label for the explicit publisher case.
    if ' KSH ' in question:
        label = next(b['publisher_label'] for b in old.snapshot['bindings'] if b['source_key'] == 'ksh-statistics')
        question = question.replace('KSH', label)
    slots = resolve_request(question, candidates=candidate_projection(old.snapshot))
    expected = bind_scope(slots, manifest={'catalogue': old.snapshot}, manifest_handle='pending')
    handle, scope = freeze_statistics(db, ctx, question, expires_at=expiry())
    manifest = load(db, ctx, handle)
    assert asdict(scope) | {'manifest_handle': 'pending'} == asdict(expected)
    assert manifest['catalogue']['projects'] == []
    assert {m['metric_key'] for m in manifest['catalogue']['metrics']} == {slots.metric_id}
    old_rows = db.execute('SELECT series_id::text,period_key,value_num::text,record_id::text FROM agent_v.observations_at(%s,%s)',
                         (ctx['source_asof'], ctx['system_asof'])).fetchall()
    expected_rows = {(sid,p): (v,r) for sid,p,v,r in old_rows}
    assert manifest['observations']
    for row in manifest['observations']:
        assert (row['value_num'],row['record_id']) == expected_rows[row['series_id'],row['period_key']]
    assert all(not manifest['identity_manifest']['representations'][key] for key in
               ('documents','passages','pages','tables','cells','chunks','chunk_passages','embeddings'))


def test_preparation_never_calls_global_collectors(db, ctx):
    from railway_engine.tools.evidence.scoped import read_statistics, routing_candidates
    # Trap every global preparation dependency. Registration is stage 2 and is not called here.
    db.execute("""CREATE OR REPLACE FUNCTION agent_v.manifest_candidates(family text,source_asof timestamptz,system_asof timestamptz)
      RETURNS jsonb LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'GLOBAL COLLECTOR'; END $$""")
    db.execute("""CREATE OR REPLACE FUNCTION catalog.read_reference(system_asof timestamptz,source_asof timestamptz)
      RETURNS jsonb LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'GLOBAL CATALOGUE'; END $$""")
    db.execute("""CREATE OR REPLACE FUNCTION agent_v.observation_occurrences(source_asof timestamptz,system_asof timestamptz)
      RETURNS TABLE(record_id uuid,reading_id uuid,fetch_id uuid) LANGUAGE plpgsql AS $$
      BEGIN RAISE EXCEPTION 'GLOBAL OCCURRENCES'; END $$""")
    db.execute("""CREATE OR REPLACE FUNCTION core.readings_at(system_asof timestamptz DEFAULT statement_timestamp())
      RETURNS SETOF core.reading LANGUAGE plpgsql AS $$
      BEGIN RAISE EXCEPTION 'GLOBAL READINGS'; END $$""")
    slots = resolve_request(QUESTION, candidates=routing_candidates(db, ctx))
    prepared = read_statistics(db, ctx, slots)
    assert prepared['observations'] and prepared['catalogue']['projects'] == []
    assert set(routing_candidates(db, ctx)) == {'metrics','bindings','terms'}
