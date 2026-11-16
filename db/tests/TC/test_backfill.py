from pathlib import Path

import psycopg
from infra.containers.test_support import migrated_test_database
from infra.containers.platform_ops import migrate
from .conftest import Factory
from .test_occurrences import publish,repeat


def test_upgrade_backfills_proven_captures_and_replays_safely():
    owners={'DA','DB','DC','T','S','G','H','R','K','J','I'}
    root=Path(__file__).resolve().parents[3]
    with migrated_test_database(owners,'postgresql://postgres@127.0.0.1:55430/postgres') as url:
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
