import time
from threading import Event

import psycopg
import pytest

from .test_gateway import gateway


def test_default_generations_are_fresh(gateway):
    obj, ref, calls = gateway
    a = obj.complete("eval.case", [], None, None, None, ref, "batch")
    b = obj.complete("eval.case", [], None, None, None, ref, "batch")
    assert len(calls) == 2
    assert a["attempt_id"] != b["attempt_id"]


def test_cancelled_or_expired_call_makes_no_remote_attempt(gateway):
    obj, ref, calls = gateway
    cancel = Event()
    cancel.set()
    with pytest.raises(TimeoutError):
        obj.complete("eval.case", [], None, None, None, ref, "batch", cancel=cancel)
    with pytest.raises(TimeoutError):
        obj.complete("eval.case", [], None, None, None, ref, "batch", deadline=time.monotonic()-1)
    assert not calls


def test_scope_budget_counts_prior_reservations_across_workspaces(db, request_factory, database):
    from railway_engine.models.ledger import PostgresLedger
    ledger = PostgresLedger(database)
    req = request_factory()
    req.update(budget_scope="test-lane", scope_cap_micro_usd=500, run_cap_micro_usd=500)
    assert ledger.reserve(req)["admitted"]
    second = request_factory()
    second.update(budget_scope="test-lane", scope_cap_micro_usd=500, run_cap_micro_usd=500)
    refused = ledger.reserve(second)
    assert refused == dict(admitted=False,reason='scope_cap',attempt_id=None,reserved=0)
    assert db.execute("SELECT sum(amount_micro_usd) FROM ops.spend_entry").fetchone()[0] == 500


def test_request_lock_respects_remaining_deadline(gateway):
    obj, _, _ = gateway
    with obj.ledger.request_lock("held"):
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            with obj.ledger.request_lock("held", deadline=started+.1):
                pytest.fail("competing lock was admitted")
        assert time.monotonic() - started < 1
