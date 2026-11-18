"""Fetch-only parsing must not admit enrichment or vision model jobs."""
from contextlib import contextmanager
from types import SimpleNamespace

from railway_engine.documents.parse.jobs import processor_manifests


def test_fetch_parser_has_separate_identity_and_no_enrichment():
    manifests = {m['processor_key']: m for m in processor_manifests()}
    assert 'doc.parse_on_request@2' in manifests
    current = manifests['doc.parse_on_request@2']
    assert current['continuations'] == []
    assert current['cost_class'] == 'none' and current['model_role_label'] is None
    assert current['idempotency_template'] != manifests['doc.parse_on_request@1']['idempotency_template']
    assert '{captured_at}' in current['idempotency_template']


def test_fetch_parse_publishes_without_enrichment(publication, parser, db, handoff, policy):
    from railway_engine.documents.parse.service import ParseService
    publisher, draft, images, tables, context, _ = publication
    parser.run_id = draft['parse']['job_id']
    children = []

    @contextmanager
    def fence(claim):
        with db.transaction():
            yield db

    def complete(claim, result, *, connection, continuations):
        assert connection is db
        assert db.execute('SELECT count(*) FROM doc.passage').fetchone()[0] > 0
        children.extend(continuations)

    ctx = SimpleNamespace(
        jobs=SimpleNamespace(publication=fence, complete=complete),
        claim=SimpleNamespace(run={'id': draft['parse']['job_id']},
                              processor={'processor_key': 'doc.parse_on_request@2', 'continuations': []}))
    service = ParseService(parser, lambda _: images, lambda _: tables,
        lambda _: publisher, context, policy=policy, embedding={}, claims={}, continuations=())
    assert service.run(ctx, handoff)['status'] == 'text_ready'
    assert children == []


def test_fetch_policy_cannot_enable_vision():
    from railway_engine.documents.parse import service
    assert hasattr(service, 'effective_policy')
    configured = {'mode': 'on_request', 'max_rung': 'R4', 'vision_token_budget': 9999, 'deadline_s': 900}
    assert service.effective_policy(configured, 'doc.parse_on_request@2', 'on_request') == {
        'mode': 'on_request', 'max_rung': 'R3', 'vision_token_budget': 0, 'deadline_s': 900}
    assert service.effective_policy(configured, 'doc.parse@1', 'batch')['vision_token_budget'] == 9999


def test_capture_policy_is_versioned_without_changing_historical_manifest():
    from railway_engine.jobs.bootstrap import manifests
    items = {m['processor_key']: m for m in manifests()}
    assert 'acq.fetch@2' in items
    assert items['acq.fetch@2']['continuations'] == ['doc.page_images@1', 'doc.parse_on_request@2']
    assert 'doc.parse_on_request@2' not in items['acq.fetch@1']['continuations']
