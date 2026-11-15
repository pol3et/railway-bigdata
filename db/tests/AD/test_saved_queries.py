"""Query boundaries: missing views, hidden failures, fanout and misleading totals."""
from decimal import Decimal

import psycopg
import pytest


REQUIRED = {
    '01-flows', '02-jobs', '03-attempts', '04-conversations', '05-messages',
    '06-feedback', '07-cases', '08-spending-daily', '09-spending-totals',
    '10-review-backlog', '11-review-items', '12-storage-totals', '13-storage-files',
}


def test_each_saved_query_executes(admin, saved_queries):
    assert REQUIRED <= saved_queries.keys()
    for name, query in saved_queries.items():
        with admin.transaction():
            admin.execute('SET TRANSACTION READ ONLY')
            cursor = admin.execute(query)
            assert cursor.description, name
            cursor.fetchall()


@pytest.mark.parametrize('query', [
    "INSERT INTO app.workspace(slug,name,kind) VALUES('ad-forbidden','Forbidden','test')",
    "UPDATE ops.run SET status='cancelled' WHERE false",
    'DELETE FROM raw.artifact WHERE false',
    'TRUNCATE conv.feedback',
    'CREATE TABLE public.ad_forbidden(id integer)',
    'CREATE TEMP TABLE ad_forbidden(id integer)',
    'SELECT raw.storage_cleanup_gate(repeat(\'a\',64))',
    "SELECT admin.trash_conversation('{}',gen_random_uuid(),gen_random_uuid(),'forbidden')",
    'SET ROLE data_owner',
])
def test_admin_write_fails(admin, query):
    # A real login, without readonly transaction mode: grants are the enforcement boundary.
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        admin.execute(query)


def test_storage_totals_reconcile_register(admin, saved_queries, database):
    rows = admin.execute(saved_queries['12-storage-totals']).fetchall()
    assert sum(row['file_count'] for row in rows) == 7
    assert sum(row['byte_count'] for row in rows) == 444
    raw = admin.execute('SELECT count(*) AS n,sum(byte_count) AS bytes FROM raw.artifact').fetchone()
    assert (raw['n'], raw['bytes']) == (7,444)
    assert sum(row['byte_count'] for row in rows if row['state']=='present') == 384
    assert sum(row['byte_count'] for row in rows if row['state']=='removed') == 60
    expected = {
        ('ad-synthetic-0','original','present'):(1,100),
        ('ad-synthetic-0','regenerable','present'):(2,45),
        ('ad-synthetic-0','regenerable','removed'):(1,60),
        ('ad-synthetic-1','original','present'):(1,200),
        ('ad-synthetic-1','unique_derived','present'):(1,30),
        ('ad-synthetic-1','regenerable','present'):(1,9),
    }
    assert {(r['source_key'],r['retention_class'],r['state']):(r['file_count'],r['byte_count']) for r in rows} == expected
    files = admin.execute(saved_queries['13-storage-files']).fetchall()
    assert len(files)==7
    by_sha = {row['sha256']:row for row in files}
    accessed = by_sha[database['artifacts'][0]]
    assert accessed['last_use'] > accessed['stored_at']
    assert by_sha[database['artifacts'][5]]['state']=='present'  # dry run
    assert by_sha[database['artifacts'][6]]['state']=='present'  # restored


def test_query_views_show_failed_and_held_jobs(admin, saved_queries, database):
    rows = admin.execute(saved_queries['03-attempts']).fetchall()
    assert {row['id'] for row in rows} == set(database['runs'])
    assert sorted(row['attempt'] for row in rows if row['status']=='failed') == [1,2]
    held = next(row for row in rows if row['status']=='held')
    assert held['hold_reason']=='budget'
    failed = [row for row in rows if row['status']=='failed']
    assert all(row['error_code']=='synthetic_failure' for row in failed)
    flow = admin.execute(saved_queries['01-flows']).fetchall()
    assert sum(row['attempt_count'] for row in flow)==7
    assert sum(row['failed_attempts'] for row in flow)==2
    assert sum(row['held_attempts'] for row in flow)==1
    jobs = admin.execute(saved_queries['02-jobs']).fetchall()
    assert jobs[0]['job_key']=='ad.synthetic'


def test_conversation_and_feedback_counts_do_not_multiply(admin, saved_queries):
    conversations = admin.execute(saved_queries['04-conversations']).fetchall()
    assert sorted(row['message_count'] for row in conversations)==[0,2]
    assert len(admin.execute(saved_queries['05-messages']).fetchall())==2
    feedback = admin.execute(saved_queries['06-feedback']).fetchall()
    assert sorted(row['polarity'] for row in feedback)==['cleared','dislike']
    assert admin.execute('SELECT count(*) AS n FROM conv.feedback').fetchone()['n']==3
    assert len(admin.execute(saved_queries['07-cases']).fetchall())==1


def test_spending_keeps_reservations_and_signed_integer_amounts(admin, saved_queries):
    total = admin.execute(saved_queries['09-spending-totals']).fetchone()
    assert total['settled_micro_usd']==600
    assert total['outstanding_reserved_micro_usd']==2000
    assert total['adjustment_micro_usd']==-50
    assert total['liability_micro_usd']==2550
    assert total['entry_count']==5
    assert isinstance(total['liability_micro_usd'],(int,Decimal))
    daily=admin.execute(saved_queries['08-spending-daily']).fetchall()
    assert sum(row['amount_micro_usd'] for row in daily)==2550


def test_review_backlog_uses_real_h_items(admin, saved_queries):
    items=admin.execute(saved_queries['11-review-items']).fetchall()
    assert len(items)==2
    assert all(row['decision_label'] is None for row in items)
    backlog=admin.execute(saved_queries['10-review-backlog']).fetchall()
    assert [(row['kind'],row['undecided_count']) for row in backlog]==[('label.case',2)]
