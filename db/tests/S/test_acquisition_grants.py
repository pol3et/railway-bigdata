"""Actual acquisition login: registration/read capabilities, default-deny writes."""
import psycopg
import pytest
from uuid import uuid4


def test_statistics_writer_can_read_publication_identity_but_not_write_tables(migrated_database):
    with psycopg.connect(**dict(migrated_database, user='acq_writer', autocommit=True)) as db:
        db.execute('SELECT id,dimensions,unit_code,unit_multiplier,population_note FROM stats.series WHERE dataset_id IS NULL AND series_key IS NULL')
        assert db.execute('SELECT count(*) FROM stats.edition_observation WHERE reading_id IS NULL').fetchone() == (0,)
        for query in (
            'INSERT INTO stats.series DEFAULT VALUES',
            'DELETE FROM stats.edition_observation',
            'UPDATE stats.observation SET value_num=0',
            'SELECT * FROM stats.observation',
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute(query)


@pytest.mark.parametrize('role,allowed', [
    ('acq_writer', True), ('doc_writer', True), ('job_runner', False),
    ('admin_ro', False), ('rail_result_writer', False),
])
def test_json_publication_has_only_canonical_writer_authority(migrated_database, role, allowed):
    with psycopg.connect(**dict(migrated_database, autocommit=True)) as audit:
        assert audit.execute(
            "SELECT has_function_privilege(%s,'core.publish_reading_json(uuid,json)','EXECUTE')", (role,)
        ).fetchone()[0] is allowed
    with psycopg.connect(**dict(migrated_database, user=role, autocommit=True)) as db:
        if not allowed:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute("SELECT core.publish_reading_json(NULL,'{}'::json)")


def test_acquisition_can_register_sources_and_read_publication_dependencies(migrated_database):
    options = dict(migrated_database, user='acq_writer', autocommit=True)
    with psycopg.connect(**options) as db:
        assert db.execute('SELECT current_user').fetchone()[0] == 'acq_writer'
        key = 's-grants-' + uuid4().hex
        db.execute("INSERT INTO raw.source(source_key,publisher_label,kind,home_url) VALUES (%s,'Synthetic','registry',NULL) ON CONFLICT DO NOTHING", (key,))
        assert db.execute('SELECT id FROM raw.source WHERE source_key=%s', (key,)).fetchone()
        for query in [
            'SELECT * FROM raw.fetch LIMIT 0',
            'SELECT id,source_id,publisher_code,release_lineage FROM core.dataset LIMIT 0',
            'SELECT id,dataset_id,edition_key FROM core.edition LIMIT 0',
            'SELECT id,status,counters FROM core.reading LIMIT 0',
            'SELECT id,origin_source_id FROM entity.entity LIMIT 0',
            'SELECT id,artifact_sha,selector_digest FROM raw.evidence LIMIT 0',
            # 0043a grants the payload read needed by statistics input groups.
            'SELECT id,workspace_id,payload FROM ops.run LIMIT 0',
            'SELECT id,slug FROM app.workspace LIMIT 0',
        ]:
            db.execute(query)


@pytest.mark.parametrize('query', [
    'UPDATE raw.source SET publisher_label=publisher_label',
    'DELETE FROM raw.fetch',
    "INSERT INTO core.record(kind) VALUES ('entity')",
    'INSERT INTO raw.evidence DEFAULT VALUES',
    'INSERT INTO entity.entity DEFAULT VALUES',
    'INSERT INTO doc.document DEFAULT VALUES',
    'INSERT INTO catalog.metric DEFAULT VALUES',
    'SELECT * FROM ops.run',
    'UPDATE ops.host_budget SET tokens=0',
    'SELECT * FROM conv.message',
    'SELECT * FROM serve.derived_result',
    'SELECT core._record(NULL,NULL)',
])
def test_acquisition_registration_does_not_grant_other_writes(migrated_database, query):
    with psycopg.connect(**dict(migrated_database, user='acq_writer', autocommit=True)) as db:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute(query)
