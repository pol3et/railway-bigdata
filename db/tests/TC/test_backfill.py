from pathlib import Path
from contextlib import ExitStack
from infra.containers import platform_ops

import psycopg
from infra.containers.test_support import migrated_test_database
from infra.containers.platform_ops import migrate
from .conftest import Factory
from .test_occurrences import publish,repeat


def test_upgrade_backfills_proven_captures_and_replays_safely(monkeypatch):
    root=Path(__file__).resolve().parents[3]
    migration_files = platform_ops.migration_files

    def historical_prefix(root, *, owners=None):
        # Owners now also own later migrations. Reconstruct the actual applied
        # prefix before TC, then restore the unmodified migrator for the upgrade.
        files = migration_files(root)
        stop = next(i for i,p in enumerate(files) if p.name == '0026a_capture_occurrences.sql')
        return files[:stop]

    with ExitStack() as lifetime:
        with monkeypatch.context() as patch:
            patch.setattr(platform_ops, 'migration_files', historical_prefix)
            url = lifetime.enter_context(migrated_test_database(None,
                'postgresql://postgres@127.0.0.1:55430/postgres'))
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
