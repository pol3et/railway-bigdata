"""Bulk insertion retains the closed envelope and frozen lineage guards."""
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest

from railway_engine.db.serving import ServingStore
from railway_engine.tools.evidence.snapshot import freeze, load


def test_bulk_lineage_checks_each_row_and_rolls_back(db, ctx):
    handle = freeze(db, ctx, expires_at=(datetime.now(UTC) + timedelta(seconds=30)).isoformat())
    frozen = load(db, ctx, handle)
    record = frozen['observations'][0]['record_id']
    payload = dict(kind='analysis', normalised_args={}, source_time_basis='captured', engine_version='TF-test',
        evidence_manifest_sha=frozen['evidence_manifest_sha'], status='success', output=[], row_count=0)
    valid = dict(output_row_key='one', output_column='value', input_record_id=record, role='value')
    store = ServingStore(db)
    before = db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0]
    for invalid in [valid | {'input_record_id': str(uuid4())}, valid | {'input_record_id': None},
                    valid | {'workspace_id': str(uuid4())}, valid | {'role': 'link'},
                    valid | {'decision_id': str(uuid4())}, valid | {'role': 'unknown'}]:
        with pytest.raises(psycopg.Error), db.transaction():
            store.save_result(ctx | {'idempotency_key': str(uuid4())}, payload, [valid, invalid])
        assert db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0] == before
    saved = store.save_result(ctx | {'idempotency_key': str(uuid4())}, payload,
        [valid, valid | {'output_row_key': 'two'}])
    assert db.execute('SELECT count(*) FROM serve.result_input WHERE result_id=%s', (saved['id'],)).fetchone()[0] == 2
    with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
        store.save_result(ctx | {'idempotency_key': str(uuid4())}, payload, [valid, valid])
    assert db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0] == before + 1
