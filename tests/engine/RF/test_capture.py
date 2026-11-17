from railway_engine.acquisition.gateway import handlers
from railway_engine.jobs.worker import HandlerContext
from .support import fixture_inputs
from .test_timer import installed, DUE


def test_window_requires_grouped_inputs(chain, config, db):
    timer = installed(chain, config)
    timer.tick(DUE)
    claim = chain.jobs.claim("RF-discover", lanes=["net"], queue_keys=["net"])
    handlers.discover(HandlerContext(chain.jobs, claim), claim.run["payload"])
    inputs = {dataset: fixture_inputs(dataset) for dataset in chain.spec["datasets"]}
    data_ids = {}
    for dataset, bodies in inputs.items():
        data_ids[dataset] = chain.fetch(dataset + ":data", bodies["data"])["fetch_id"]
        chain.fetch(dataset + ":structure", bodies["structure"])
    assert db.execute("SELECT count(*) AS n FROM ops.run WHERE processor_key='acq.stats_parse@1'").fetchone()["n"] == 0
    assert db.execute("SELECT count(*) AS n FROM core.reading").fetchone()["n"] == 0
    chain.fetch("eurostat:toc", b"<root>" + b"".join(v["toc"] for v in inputs.values()) + b"</root>")
    queued = db.execute("SELECT payload FROM ops.run WHERE processor_key='acq.stats_parse@1'").fetchall()
    assert len(queued) == 3
    for row in queued:
        payload = row["payload"]
        assert payload["fetch_id"] == data_ids[payload["parser_id"]]
        assert len(payload["input_manifest_sha"]) == 64
    chain.settle()
    assert db.execute("SELECT count(*) AS n FROM core.reading WHERE status='published' AND input_manifest_sha IS NOT NULL").fetchone()["n"] == 3
    assert timer.tick(DUE) == []
