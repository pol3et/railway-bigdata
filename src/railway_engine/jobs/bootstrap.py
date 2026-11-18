"""Trusted deployment composition. Component adapters retain manifest ownership."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def project_links_manifest():
    """Preserve 0036a's immutable CLI publisher definition in the registry.

    This applied row uses the legacy database manifest format and identifies
    the direct review CLI publisher. Worker adapters use closed manifests.
    """
    return dict(
        processor_key='review.project_links@1', owner_role='acq_writer',
        lane='cpu', queue_key='review', priority_class='admin', max_attempts=1,
        retryable_errors=[], backoff={}, timeout_s=60, heartbeat_s=10,
        idempotency_template='project:{digest}', payload_schema={}, result_schema={},
        cost_class='none', model_role_label=None, concurrency_cap=1, network='none',
        event_fields={}, continuations=[],
        handler='railway_engine.review.project.service:publish_candidates',
        test_ref='db/tests/AR',
    )


def config(name):
    path = Path(os.environ.get('RAIL_' + name.upper() + '_CONFIG', ROOT / 'config/jobs' / (name + '.json')))
    return json.loads(path.read_text())


def manifests():
    from railway_engine.acquisition.stats.service import processor_manifest
    from railway_engine.acquisition.projects.registry import manifests as projects
    from railway_engine.documents.images.jobs import register_processor
    from railway_engine.documents.parse.jobs import processor_manifests as parse
    from railway_engine.documents.legacy.jobs import processor_manifests as legacy
    from railway_engine.documents.tables.jobs import processor_manifests as tables
    from railway_engine.documents.search.jobs import processor_manifests as search
    from railway_engine.documents.news.jobs import processor_manifests as news
    from railway_engine.review.handlers import processor_manifests as review

    items = json.loads((ROOT / 'src/railway_engine/acquisition/gateway/processors.json').read_text())
    # Browser acquisition has a closed, model-free child graph. Registered v1
    # manifests are immutable and remain available to scheduled/CLI acquisition.
    from copy import deepcopy
    fetch_only = deepcopy(next(m for m in items if m['processor_key'] == 'acq.fetch@1'))
    fetch_only.update(processor_key='acq.fetch@2',
        continuations=['doc.page_images@1', 'doc.parse_on_request@2'])
    items.append(fetch_only)
    class Collector:
        def register(self, manifest):
            items.append(manifest)
    register_processor(Collector(), contracts_root=ROOT / 'contracts')
    return items + [processor_manifest()] + projects() + parse(config('parse')) + legacy() + tables(config('tables')) + search() + news() + review()


def setup(jobs):
    from railway_engine.documents.news.jobs import register_processors as register_news
    # Worker manifests drive queue readiness; this CLI publisher has no consumer.
    items = manifests() + [project_links_manifest()]
    jobs.install_transport()
    for manifest in items:
        if manifest['processor_key'] == 'review.project_links@1':
            # The database compares every field against applied migration history.
            # Do not translate its old schemas/test_ref into a different version.
            from psycopg.types.json import Jsonb
            with jobs.connection() as db, db.transaction():
                db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                           ('registry:' + manifest['processor_key'],))
                db.execute('SELECT ops.register_processor(%s)', (Jsonb(manifest),))
        elif manifest['cost_class'] != 'model':
            jobs.register(manifest)
    # N owns the adapter for C's role/model identity names.
    register_news(jobs)
    seed_sources(jobs)
    return sorted(item['processor_key'] for item in items)


def verify_fetch(jobs):
    expected = {m['processor_key']: m for m in manifests()}
    with jobs.connection() as db:
        for key in ('acq.fetch@2', 'doc.parse_on_request@2'):
            row = db.execute('SELECT * FROM ops.processor WHERE processor_key=%s', (key,)).fetchone()
            if not row or row['idempotency_template'] != expected[key]['idempotency_template']:
                return False
    return True


def seed_sources(jobs):
    """Register reviewed source metadata without collecting any network bytes."""
    from urllib.parse import urlsplit
    from uuid import NAMESPACE_URL, uuid5
    import yaml
    from psycopg.types.json import Jsonb
    from railway_engine.acquisition.stats.service import prepare_sources
    with jobs.connection() as db, db.transaction():
        prepare_sources(db)
        portfolio = yaml.safe_load((ROOT/'config/sources/projects.yaml').read_text())
        db.execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,%s,'registry') ON CONFLICT DO NOTHING", (portfolio['source_key'],portfolio['publisher']))
        for item in yaml.safe_load((ROOT/'config/sources/documents.yaml').read_text())['documents']:
            kind = item.get('source_kind', 'document')
            if kind not in {'news', 'document'}:
                raise ValueError('document seed source_kind must be news or document')
            sid = uuid5(NAMESPACE_URL, 'railway:document-source:'+item['id'])
            lid = uuid5(NAMESPACE_URL, 'railway:document-link:'+item['id'])
            db.execute("INSERT INTO raw.source(id,source_key,publisher_label,kind,home_url,reuse_class) VALUES (%s,%s,%s,%s,%s,'public_document') ON CONFLICT DO NOTHING", (sid,'document:'+item['id'],item['publisher'],kind,item['url']))
            db.execute("INSERT INTO acq.link_ref(link_id,url,host,origin,locator) VALUES (%s,%s,%s,'registry_candidate',%s) ON CONFLICT DO NOTHING", (lid,item['url'],urlsplit(item['url']).hostname,Jsonb({'source_id':str(sid),'seed_id':item['id']})))
