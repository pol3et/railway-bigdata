"""Trusted deployment composition. Component adapters retain manifest ownership."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def config(name):
    path = Path(os.environ.get('RAIL_' + name.upper() + '_CONFIG', ROOT / 'config/jobs' / (name + '.json')))
    return json.loads(path.read_text())


def manifests():
    from railway_engine.acquisition.stats.service import processor_manifest
    from railway_engine.acquisition.projects.registry import manifests as projects
    from railway_engine.documents.images.jobs import register_processor
    from railway_engine.documents.parse.jobs import processor_manifests as parse
    from railway_engine.documents.tables.jobs import processor_manifests as tables
    from railway_engine.documents.search.jobs import processor_manifests as search
    from railway_engine.documents.news.jobs import processor_manifests as news
    from railway_engine.review.handlers import processor_manifests as review

    items = json.loads((ROOT / 'src/railway_engine/acquisition/gateway/processors.json').read_text())
    class Collector:
        def register(self, manifest):
            items.append(manifest)
    register_processor(Collector(), contracts_root=ROOT / 'contracts')
    return items + [processor_manifest()] + projects() + parse(config('parse')) + tables(config('tables')) + search() + news() + review()


def setup(jobs):
    from railway_engine.documents.news.jobs import register_processors as register_news
    items = manifests()
    jobs.install_transport()
    for manifest in items:
        if manifest['cost_class'] != 'model':
            jobs.register(manifest)
    # N owns the adapter for C's role/model identity names.
    register_news(jobs)
    return sorted(item['processor_key'] for item in items)
