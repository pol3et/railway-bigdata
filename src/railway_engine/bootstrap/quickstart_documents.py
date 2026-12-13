"""Load the pinned retained PDFs with R1 and keyword search, one receipt at a time."""
import json
import os
from pathlib import Path
import threading
import time

import psycopg
from railway_engine.data_root import data_root, default_marker
from railway_engine.documents.load.service import load
from railway_engine.storage import Storage


def main():
    root = data_root()
    manifest = Path(__file__).with_name('quickstart-documents.json')
    items = json.loads(manifest.read_text())['items']
    output = root/'quickstart'
    output.mkdir(parents=True, exist_ok=True)
    result = dict(schema_version=1, items=[])
    with psycopg.connect(os.environ['RAIL_DOCUMENT_LOAD_DATABASE_URL'], autocommit=True) as db:
        store = Storage(root/'raw', db, mount_marker=default_marker())
        for item in items:
            start = time.monotonic()
            config = dict(capture_manifest=str(manifest), source_root=str(root/'eng-b/raw'),
                raw_root=str(root/'raw'), capture_ids=[item['id']], output_dir=str(output))
            receipt = load(config, connection=db, storage=store, cancel=threading.Event(),
                           deadline=time.monotonic()+900)['items'][0]
            result['items'].append(receipt)
            temporary = output/'documents.partial.json'
            temporary.write_text(json.dumps(result, indent=2)+'\n')
            temporary.replace(output/'documents.json')
            print(json.dumps({k:receipt[k] for k in ('id','published','page_count','passages','document_id')} |
                             dict(seconds=round(time.monotonic()-start,3))), flush=True)
    if not all(item['published'] for item in result['items']):
        raise SystemExit('Some PDFs have no published text; inspect quickstart/documents.json')


if __name__ == '__main__':
    main()
