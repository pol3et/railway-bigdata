import json
from pathlib import Path

from infra.containers import test_support

import psycopg
from infra.containers.test_support import migrated_test_database
from infra.containers.platform_ops import migrate
from .conftest import Factory
from .test_occurrences import publish,repeat


def test_upgrade_backfills_proven_captures_and_replays_safely(tmp_path, monkeypatch):
    root=Path(__file__).resolve().parents[3]
    # An old database applied a historical prefix, not today's owner-filtered
    # migrations (which now include later J changes after TC).
    manifest = json.loads((root / 'contracts/migrations.json').read_text())
    boundary = next(i for i, entry in enumerate(manifest['migrations'])
                    if entry['file'] == '0026a_capture_occurrences.sql')
    manifest['migrations'] = manifest['migrations'][:boundary]
    (tmp_path / 'contracts').mkdir()
    (tmp_path / 'contracts/migrations.json').write_text(json.dumps(manifest))
    (tmp_path / 'db').mkdir()
    (tmp_path / 'db/migrations').mkdir()
    for entry in manifest['migrations']:
        relative = Path('db/migrations') / entry['file']
        (tmp_path / relative).write_bytes((root / relative).read_bytes())
    monkeypatch.setattr(test_support, 'ROOT', tmp_path)
    with migrated_test_database(None,'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        monkeypatch.setattr(test_support, 'ROOT', root)
        with psycopg.connect(url,autocommit=True) as db:
            f=Factory(db); a,_,cap=publish(f,'2026-01-01'); publish(f,'2026-02-01','98')
            repeat(f,cap); other=repeat(f,cap,request='different-request')
            assert f.at()[0][1]==98
            migrate(root,url,owners=None)
            assert f.at()[0][1]==100
            assert f.scalar('SELECT count(*) FROM core.edition_capture')==3
            assert f.scalar('SELECT count(*) FROM core.edition_capture WHERE fetch_id=%s',(other,))==0
            migrate(root,url,owners=None)
            assert f.scalar('SELECT count(*) FROM core.edition_capture')==3
