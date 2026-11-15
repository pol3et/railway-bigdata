"""Synthetic integrity tests; fixtures are not course evidence."""
from uuid import uuid4

import psycopg
import pytest

EXPECTED = {'stats': 3, 'entity': 8, 'fact': 5, 'doc': 10,
            'catalog': 6, 'review': 8, 'eval': 2}
TYPED = {'stats.observation': 'observation', 'entity.entity': 'entity',
         'entity.entity_name': 'entity_name', 'entity.entity_identifier': 'entity_identifier',
         'entity.organisation': 'organisation', 'entity.project': 'project',
         'entity.funding_record': 'funding_record', 'entity.contract': 'contract',
         'entity.party_role': 'party_role', 'fact.statement': 'statement',
         'fact.money_flow': 'money_flow', 'fact.claim': 'claim', 'fact.assertion': 'assertion'}


def test_tier_counts_per_schema(db):
    rows = db.execute("SELECT schemaname,count(*) FROM pg_tables WHERE schemaname = ANY(%s) GROUP BY 1", (list(EXPECTED),)).fetchall()
    assert dict(rows) == EXPECTED


@pytest.mark.parametrize('table,kind', TYPED.items())
def test_typed_record_kind_must_match(db, table, kind):
    constraints = db.execute('SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid=%s::regclass', (table,)).fetchall()
    definitions = '\n'.join(row[0] for row in constraints)
    discriminator = 'record_kind' if table == 'fact.money_flow' else 'kind'
    assert f'FOREIGN KEY (id, {discriminator}) REFERENCES core.record(id, kind)' in definitions
    assert f"{discriminator} = '{kind}'::text" in definitions
    nullable = db.execute("SELECT attnotnull FROM pg_attribute WHERE attrelid=%s::regclass AND attname=%s", (table,discriminator)).fetchone()
    assert nullable == (True,)


def test_wrong_envelope_kind_rejected(db):
    # LIKE preserves local checks but removes unrelated FKs, isolating the typed FK.
    db.execute('CREATE TEMP TABLE typed_probe (LIKE stats.observation INCLUDING ALL)')
    db.execute('CREATE TEMP TABLE record_probe (id uuid PRIMARY KEY, kind text, UNIQUE(id,kind))')
    db.execute('ALTER TABLE typed_probe ADD FOREIGN KEY(id,kind) REFERENCES record_probe(id,kind)')
    rid = uuid4()
    db.execute("INSERT INTO record_probe VALUES (%s,'claim')", (rid,))
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with db.transaction():
            db.execute("INSERT INTO typed_probe(id,series_id,period_key,valid_period,value_num,value_status,content_digest) VALUES (%s,%s,'2023','[2023-01-01,2024-01-01)',1,'observed',%s)", (rid,uuid4(),'a'*64))


@pytest.mark.parametrize('table', ['stats.observation', 'doc.table_cell'])
@pytest.mark.parametrize('value,status,reason,valid', [
    ('1','observed',None,True), (None,None,'not_applicable',True),
    (None,None,'suppressed',True), (None,None,None,False),
    ('1',None,None,False), ('1','observed','suppressed',False),
    (None,'observed','not_observed',False), ('1','partial',None,False),
    ('1','filled',None,False), ('1','estimated_chart_read',None,False),
    (None,None,'incomplete_period',False), ('NaN','observed',None,False),
])
def test_cell_value_xor_reason(db, table, value, status, reason, valid):
    db.execute(f'CREATE TEMP TABLE cell_probe (LIKE {table} INCLUDING ALL)')
    if table.startswith('stats'):
        sql = "INSERT INTO cell_probe(id,series_id,period_key,valid_period,content_digest,value_num,value_status,missing_reason) VALUES (%s,%s,'2023','[2023-01-01,2024-01-01)',%s,%s,%s,%s)"
        args = (uuid4(),uuid4(),'a'*64,value,status,reason)
    else:
        sql = "INSERT INTO cell_probe(table_id,r,c,text_raw,strength,value_num,value_status,missing_reason) VALUES (%s,0,0,'synthetic','native_verified',%s,%s,%s)"
        args = (uuid4(),value,status,reason)
    if valid:
        db.execute(sql,args)
    else:
        with pytest.raises(psycopg.errors.CheckViolation):
            with db.transaction():
                db.execute(sql,args)


def test_chunk_can_span_passages(db):
    db.execute('CREATE TEMP TABLE spans (LIKE doc.chunk_passage INCLUDING ALL)')
    cid = uuid4()
    db.execute('INSERT INTO spans(chunk_id,passage_id,ordinal,char_start,char_end) VALUES (%s,%s,0,0,4),(%s,%s,1,4,9)', (cid,uuid4(),cid,uuid4()))
    assert db.execute('SELECT count(*) FROM spans WHERE chunk_id=%s',(cid,)).fetchone() == (2,)
    with pytest.raises(psycopg.errors.UniqueViolation):
        with db.transaction():
            db.execute('INSERT INTO spans(chunk_id,passage_id,ordinal,char_start,char_end) VALUES (%s,%s,1,0,1)',(cid,uuid4()))


def test_reader_shadow_not_served(db):
    # S owns serving views. DB keeps every representation bound to its reading,
    # and exposes no direct reader grant that could bypass S's primary filter.
    for table in ['parse_run','page','passage','doc_table','chunk','reader_cell']:
        constraints = db.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid=%s::regclass AND contype='f'",(f'doc.{table}',)).fetchall()
        assert any('reading_id' in row[0] for row in constraints)
    assert not db.execute("SELECT has_table_privilege('rail_document_reader','doc.reader_cell','SELECT')").fetchone()[0]
    assert db.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='fact' AND table_name='assertion' AND column_name IN ('status','review_status')").fetchall() == []


@pytest.mark.parametrize('policy,human,valid', [(False,False,False),(True,True,False),(True,False,True),(False,True,True)])
def test_review_actor_exactly_one(db, policy,human,valid):
    db.execute('CREATE TEMP TABLE actor_probe (LIKE review.decision INCLUDING ALL)')
    args = (uuid4(), 'auto_accept' if policy else 'human', uuid4() if policy else None,uuid4() if human else None)
    sql = "INSERT INTO actor_probe(item_id,basis,label,policy_version_id,decided_by_user_id) VALUES (%s,%s,'accept',%s,%s)"
    if valid:
        db.execute(sql,args)
    else:
        with pytest.raises(psycopg.errors.CheckViolation):
            with db.transaction():
                db.execute(sql,args)


@pytest.mark.parametrize('kind', ['match.funding_funds_project','match.contract_implements_project','test.reject_disabled'])
def test_funding_auto_rejection_forbidden(db, kind):
    db.execute("INSERT INTO review.item_kind(key,label_space,payload_schema,scope_keys,apply_action,allow_auto_reject) VALUES (%s,ARRAY['accept','reject'],'{}','{}','write_link',false)",(kind,))
    item = db.execute("INSERT INTO review.item(kind,payload,payload_sha256,origin) VALUES (%s,'{}',%s,'owner') RETURNING id",(kind,'a'*64)).fetchone()[0]
    policy = db.execute("INSERT INTO review.policy_version(policy_key,version,scope) VALUES (%s,1,%s) RETURNING id",(kind,kind)).fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation, match='automatic rejection'):
        with db.transaction():
            db.execute("INSERT INTO review.decision(item_id,basis,label,policy_version_id) VALUES (%s,'auto_reject','reject',%s)",(item,policy))


def test_evaluation_fence(db):
    assert db.execute("SELECT has_table_privilege('rail_prompt_builder','eval.case_pool','SELECT')").fetchone() == (False,)
    assert db.execute("SELECT has_table_privilege('rail_prompt_builder','eval.dev_cases','SELECT')").fetchone() == (True,)
    assert db.execute("SELECT has_table_privilege('rail_eval_runner','eval.case_pool','SELECT')").fetchone() == (True,)
    for pool in ['dev','golden_core']:
        db.execute("INSERT INTO eval.case_pool(case_id,case_version,pool,intent,answer_type,payload,payload_sha256) VALUES (%s,1,%s,'synthetic','text','{}',%s)",(pool,pool,'a'*64))
    db.execute('SET LOCAL ROLE rail_prompt_builder')
    assert db.execute('SELECT case_id FROM eval.dev_cases').fetchall() == [('dev',)]
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.transaction():
            db.execute('SELECT * FROM eval.case_pool')


def test_all_evidence_tables_append_only(db):
    for schema in EXPECTED:
        tables = db.execute('SELECT tablename FROM pg_tables WHERE schemaname=%s',(schema,)).fetchall()
        for (table,) in tables:
            for operation in [f'UPDATE {schema}.{table} SET ',f'DELETE FROM {schema}.{table}',f'TRUNCATE {schema}.{table} CASCADE']:
                if operation.startswith('UPDATE'):
                    col = db.execute('SELECT attname FROM pg_attribute WHERE attrelid=%s::regclass AND attnum>0 AND NOT attisdropped AND attgenerated=\'\' ORDER BY attnum LIMIT 1',(f'{schema}.{table}',)).fetchone()[0]
                    operation += f'"{col}"="{col}"'
                with pytest.raises(psycopg.Error) as error:
                    with db.transaction():
                        db.execute(operation)
                assert error.value.sqlstate in ('55000','23503'), (table,operation,error.value)


def test_eval_view_owner_and_exposure_writer(db):
    assert db.execute("SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid='eval.dev_cases'::regclass").fetchone() == ('view_owner',)
    assert db.execute("SELECT has_table_privilege('rail_eval_runner','eval.case_exposure','INSERT')").fetchone() == (True,)
    assert db.execute("SELECT has_table_privilege('rail_prompt_builder','eval.case_exposure','INSERT')").fetchone() == (False,)
