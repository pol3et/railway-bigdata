from decimal import Decimal
import pytest
from railway_engine.seed_import import prepare, import_seed


def counts(db):
    return db.execute('''SELECT (SELECT count(*) FROM core.record), (SELECT count(*) FROM core.reading),
      (SELECT count(*) FROM raw.artifact),(SELECT count(*) FROM raw.fetch),
      (SELECT count(*) FROM ops.admin_action),(SELECT count(*) FROM review.proposal)''').fetchone()


def test_import_rerun_no_effect(db, store, manifest):
    prepared = prepare(manifest)
    first = import_seed(db, store, prepared)
    before = counts(db)
    second = import_seed(db, store, prepared)
    assert first == second
    assert counts(db) == before
    assert len(first['accounting']) == 404
    assert db.execute("SELECT count(*) FROM entity.entity_identifier WHERE scheme='legacy_seed'").fetchone()[0] == 404
    assert db.execute('SELECT count(*) FROM stats.observation').fetchone()[0] == 585
    assert db.execute('SELECT sum(amount) FILTER (WHERE balance_role=\'after\') - sum(amount) FILTER (WHERE balance_role=\'before\') FROM fact.money_flow').fetchone()[0] == Decimal('2997158.55')
    assert db.execute("SELECT count(*) FROM review.decision").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM fact.assertion WHERE method='legacy_rule' AND score IS NULL").fetchone()[0] == 4
    assert db.execute("SELECT count(*) FROM review.proposal WHERE probability IS NULL AND raw_score IS NULL").fetchone()[0] == 4
    assert db.execute("SELECT count(*) FROM core.record r JOIN stats.observation o ON o.id=r.id WHERE r.known_from_basis='inherited_unverified'").fetchone()[0] == 102
    assert db.execute("SELECT max(value_date)-min(value_date) FROM fact.statement WHERE property_code='opening_date'").fetchone()[0] == 0
    for sha in prepared.artifacts:
        with store.open(sha, {'purpose':'test', 'actor_context':{'workspace_id': first['workspace_id']}}) as stream:
            assert stream.read() == prepared.artifacts[sha]['bytes']


def test_import_rolls_back_every_row(db, store, manifest, monkeypatch):
    from railway_engine.db.time import CanonicalWriter
    before = counts(db)
    def fail(*args, **kwargs):
        raise RuntimeError('synthetic publication crash')
    monkeypatch.setattr(CanonicalWriter, 'publish_reading', fail)
    with pytest.raises(RuntimeError, match='synthetic'):
        import_seed(db, store, prepare(manifest))
    assert counts(db) == before


def test_receipt_rejects_untrusted_role(db):
    db.execute('SET LOCAL ROLE rail_record_reader')
    with pytest.raises(Exception, match='permission denied'):
        db.execute("SELECT ops.seed_import_receipt(%s)", ('0'*64,))
