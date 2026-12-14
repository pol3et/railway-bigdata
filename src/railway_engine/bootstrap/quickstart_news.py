"""Explicit retained-news import beside the keyword-only PDF quickstart."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import threading
import time

import psycopg
from railway_engine.data_root import data_root, default_marker
from railway_engine.documents.news.load import load
from railway_engine.storage import Storage


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lane', help='run in this already-started quickstart lane')
    args = parser.parse_args(argv)
    if args.lane:
        # Reuse the PDF launcher's verified images, public configuration and
        # opaque provider-file handling. Only this explicit command loads news.
        from infra.containers import quickstart
        from railway_engine.api.stream.bootstrap import local_environment
        env = local_environment(dict(os.environ, **quickstart.prepare(quickstart.ROOT, args.lane)))
        env.update(RAIL_LANE=args.lane, RAIL_LIFECYCLE='lane')
        command = ['docker', 'compose', '--env-file', os.devnull, '-p', args.lane,
            '--profile', 'system', '-f', str(quickstart.ROOT/'compose.yaml'),
            '-f', str(quickstart.ROOT/'infra/containers/quickstart.compose.yaml'),
            'run', '--rm', '--no-deps', '--pull', 'never', 'keyword-loader',
            'python', '-m', 'railway_engine.bootstrap.quickstart_news']
        subprocess.run(command, env=env, check=True)
        return 0
    root = data_root()
    manifest = Path(__file__).with_name('quickstart-news.json')
    items = json.loads(manifest.read_text())['items']
    output = root/'quickstart'
    output.mkdir(parents=True, exist_ok=True)
    config = dict(capture_manifest=str(manifest), source_root=str(root/'eng-b/raw'),
        raw_root=str(root/'raw'), capture_ids=[i['id'] for i in items], output_dir=str(output))
    with psycopg.connect(os.environ['RAIL_DOCUMENT_LOAD_DATABASE_URL'], autocommit=True) as db:
        store = Storage(root/'raw', db, mount_marker=default_marker())
        result = load(config, connection=db, storage=store, cancel=threading.Event(),
                      deadline=time.monotonic()+900)
    pending = output/'news.partial.json'
    pending.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    pending.replace(output/'news.json')
    for receipt in result['items']:
        print(json.dumps({k: receipt[k] for k in ('id','published','page_count','passages','document_id')}), flush=True)
    if not all(i['published'] for i in result['items']):
        raise SystemExit('Some news has no published text; inspect quickstart/news.json')
    return 0


if __name__ == '__main__':
    main()
