from psycopg.conninfo import make_conninfo
from railway_engine.jobs import Jobs
from railway_engine.acquisition.gateway import handlers
from railway_engine.jobs.worker import HandlerContext
from .support import fixture_inputs
from .test_timer import installed, DUE


def test_freshness_waits_for_all_datasets_and_publication(chain, config, db):
    from railway_engine.refresh.status import status
    reader = Jobs(make_conninfo(db.info.dsn, options="-c role=admin_ro"))
    timer = installed(chain, config)
    assert status(reader, config)["state"] == "never"
    timer.tick(DUE)
    claim = chain.jobs.claim("RF-discover", lanes=["net"], queue_keys=["net"])
    handlers.discover(HandlerContext(chain.jobs, claim), claim.run["payload"])
    inputs = {d: fixture_inputs(d) for d in chain.spec["datasets"]}
    chain.fetch("eurostat:toc", b"<root>" + b"".join(v["toc"] for v in inputs.values()) + b"</root>")
    for dataset, bodies in inputs.items():
        chain.fetch(dataset + ":data", bodies["data"])
        chain.fetch(dataset + ":structure", bodies["structure"])
    before = status(reader, config)
    assert before["last_successful_capture_at"] is not None
    assert before["last_published_capture_at"] is None
    assert before["state"] == "never"
    chain.settle()
    after = status(reader, config)
    assert after["state"] == "fresh"
    assert after["latest_published_at"] is not None
    assert after["last_published_capture_at"] == before["last_successful_capture_at"]
    assert after["review_dependent_corpus_cap"] == 0


def test_pending_partial_window_never_advances_freshness(chain, config, db):
    from railway_engine.refresh.status import status
    timer = installed(chain, config)
    timer.tick(DUE)
    claim = chain.jobs.claim("RF-discover", lanes=["net"], queue_keys=["net"])
    handlers.discover(HandlerContext(chain.jobs, claim), claim.run["payload"])
    chain.fetch("rail_pa_total:data", fixture_inputs()["data"])
    report = status(chain.admin_jobs, config)
    assert report["last_successful_capture_at"] is None
    assert report["last_published_capture_at"] is None
    assert report["lag_s"] is None


def test_held_child_is_visible_even_when_root_remains_running(chain, config, db):
    from railway_engine.refresh.status import status
    timer = installed(chain, config)
    timer.tick(DUE)
    db.execute("UPDATE ops.run SET status='held',hold_reason='approval' WHERE queue_key<>'flow'")
    assert status(chain.admin_jobs, config)["state"] == "held"
