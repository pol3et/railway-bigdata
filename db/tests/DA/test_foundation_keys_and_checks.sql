SELECT pg_temp.seed_run();
INSERT INTO raw.source(source_key,publisher_label,kind) VALUES ('fixture','Fixture','statistical');
INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain)
SELECT id,'rail-test','annual','Synthetic','stats' FROM raw.source;
INSERT INTO core.edition(dataset_id,edition_key,captured_at,captured_basis,scope,completeness)
SELECT id,'2026','2026-11-15Z','import_time','{}','unknown' FROM core.dataset;
INSERT INTO core.reading(edition_id,processor_key,processor_version,config_digest,role,run_id,status,reason)
SELECT e.id,'test.fixture@1','1',repeat('a',64),'primary',r.id,'running','initial'
FROM core.edition e CROSS JOIN ops.run r;
INSERT INTO core.record(kind,lineage_key,reading_id,known_from,known_from_basis,recorded_at,state)
SELECT 'entity','fixture:entity',id,'2026-11-15Z','import_time','2026-11-16Z','present' FROM core.reading;
-- PostgreSQL forbids a temporary table's FK into permanent tables. This
-- transactional stand-in represents DB's typed table and is rolled back.
CREATE TABLE da_test_migration.typed_entity(id uuid PRIMARY KEY, kind text NOT NULL CHECK(kind='entity'),
    FOREIGN KEY(id,kind) REFERENCES core.record(id,kind) ON DELETE RESTRICT ON UPDATE RESTRICT);
INSERT INTO da_test_migration.typed_entity SELECT id,kind FROM core.record;
SELECT pg_temp.expect_error($q$INSERT INTO da_test_migration.typed_entity SELECT id,'entity' FROM core.record$q$, '23505');
INSERT INTO core.record(kind,lineage_key,reading_id,known_from,known_from_basis,recorded_at,state)
SELECT 'statement','fixture:statement',id,'2026-11-15Z','import_time','2026-11-16Z','present' FROM core.reading;
SELECT pg_temp.expect_error($q$INSERT INTO da_test_migration.typed_entity SELECT id,'entity'
    FROM core.record WHERE kind='statement'$q$, '23503');
SELECT pg_temp.expect_error($q$INSERT INTO core.record(kind,lineage_key,reading_id,known_from,
    known_from_basis,recorded_at,state) SELECT 'invented','bad',id,now(),'captured',now(),'present'
    FROM core.reading$q$, '23514');
SELECT pg_temp.expect_error($q$INSERT INTO core.reading(edition_id,processor_key,processor_version,
    config_digest,role,status,reason) SELECT edition_id,processor_key,processor_version,
    config_digest,role,status,reason FROM core.reading$q$, '23505');
SELECT pg_temp.expect_error($q$INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain)
    VALUES(uuidv7(),'x','x','x','stats')$q$, '23503');
SELECT pg_temp.expect_error($q$INSERT INTO core.reading(processor_key,processor_version,
    config_digest,role,status,reason) VALUES('test.fixture@1','1',repeat('b',64),'primary','running','initial')$q$, '23514');
INSERT INTO core.reading(processor_key,processor_version,config_digest,role,status,reason)
VALUES('test.fixture@1','1',repeat('b',64),'inference','running','initial');
SELECT pg_temp.expect_error($q$INSERT INTO ops.run_event(workspace_id,run_id,kind,data)
    SELECT w.id,r.id,'queued','{}' FROM app.workspace w CROSS JOIN ops.run r WHERE w.slug='team'$q$, '23503');
SELECT pg_temp.expect_error($q$INSERT INTO ops.run_event(workspace_id,run_id,kind,data)
    SELECT workspace_id,id,'invented','{}' FROM ops.run$q$, '23514');
SELECT pg_temp.expect_error($q$INSERT INTO ops.run_event(workspace_id,run_id,kind,data)
    SELECT workspace_id,id,'queued','[]' FROM ops.run$q$, '23514');
SELECT pg_temp.expect_error($q$INSERT INTO ops.host_budget(host_key,rate_per_min,burst,max_concurrent,tokens,running)
    VALUES('fixture',1,1,1,-1,0)$q$, '23514');
SELECT pg_temp.expect_error($q$INSERT INTO app.user_account(display_name,platform_role,preferences)
    VALUES('bad','admin','{"unknown":true}')$q$, '23514');
-- A job call has nullable unknown usage, one originating run, and scoped costs.
INSERT INTO ops.model_call(workspace_id,role_label,model_profile,provider,model_id,prompt_version,
    input_digest,status,role_setting_version,run_id)
SELECT workspace_id,'fixture','fixture','fixture','fixture','1',repeat('a',64),'ok','1',id FROM ops.run;
SELECT pg_temp.expect_error($q$INSERT INTO ops.model_call(workspace_id,role_label,model_profile,provider,
    model_id,prompt_version,input_digest,status,role_setting_version,run_id,input_tokens,usage_known)
    SELECT workspace_id,'fixture','fixture','fixture','fixture','1',repeat('a',64),'ok','1',id,0,false
    FROM ops.run$q$, '23514');
SELECT pg_temp.expect_error($q$INSERT INTO ops.model_call(workspace_id,role_label,model_profile,provider,
    model_id,prompt_version,input_digest,status,role_setting_version,run_id)
    SELECT w.id,'fixture','fixture','fixture','fixture','1',repeat('a',64),'ok','1',r.id
    FROM app.workspace w CROSS JOIN ops.run r WHERE w.slug='team'$q$, '23503');
INSERT INTO ops.spend_entry(workspace_id,kind,allowance,role_label,amount_micro_usd,model_call_id,run_id)
SELECT workspace_id,'settlement','pipeline','fixture',9007199254740993,id,run_id FROM ops.model_call;
SELECT pg_temp.assert_true((SELECT amount_micro_usd::text FROM ops.spend_entry)='9007199254740993',
    'micro-dollar amounts remain exact beyond binary64 precision');
SELECT pg_temp.expect_error($q$INSERT INTO ops.spend_entry(workspace_id,kind,allowance,role_label,
    amount_micro_usd,model_call_id) SELECT w.id,'settlement','pipeline','fixture',1,c.id
    FROM app.workspace w CROSS JOIN ops.model_call c WHERE w.slug='team'$q$, '23503');
SELECT pg_temp.expect_error($q$INSERT INTO ops.spend_entry(workspace_id,kind,allowance,role_label,
    amount_micro_usd) SELECT id,'invented','pipeline','fixture',1 FROM app.workspace WHERE slug='system'$q$, '23514');
INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,result)
SELECT id,'fixture','fixture','fixture',uuidv7(),'{}' FROM app.workspace WHERE slug='system';
SELECT pg_temp.expect_error($q$INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,result)
    SELECT workspace_id,action,target_kind,target_id,request_id,result FROM ops.admin_action$q$, '23505');
INSERT INTO acq.link_ref(url,host,origin) VALUES('https://example.invalid/fixture','example.invalid','registry_candidate');
SELECT pg_temp.expect_error($q$INSERT INTO acq.fetch_request(request_id,link_id,workspace_id,requested_by_kind,root_run_id)
    SELECT uuidv7(),l.link_id,w.id,'user',r.id FROM acq.link_ref l CROSS JOIN app.workspace w
    CROSS JOIN ops.run r WHERE w.slug='team'$q$, '23503');
INSERT INTO acq.fetch_request(request_id,link_id,workspace_id,requested_by_kind,root_run_id)
SELECT uuidv7(),l.link_id,r.workspace_id,'system',r.id FROM acq.link_ref l CROSS JOIN ops.run r;
DO $$ DECLARE relation text; BEGIN
    FOREACH relation IN ARRAY ARRAY['raw.source','raw.artifact','raw.fetch','raw.evidence',
        'acq.host_policy','acq.rights_check','acq.link_ref','acq.fetch_request',
        'core.dataset','core.edition','core.reading','core.record',
        'ops.processor','ops.flow','ops.rate_card','ops.run_event','ops.model_call',
        'ops.spend_entry','ops.admin_action'] LOOP
        PERFORM pg_temp.expect_error(format('DELETE FROM %s',relation),'55000');
        PERFORM pg_temp.expect_error(format('TRUNCATE %s CASCADE',relation),'55000');
    END LOOP;
END $$;
SELECT pg_temp.expect_error('UPDATE core.record SET state=''withdrawn''','55000');
SELECT pg_temp.expect_error('UPDATE raw.source SET publisher_label=''changed''','55000');
SELECT pg_temp.expect_error('UPDATE ops.run SET workspace_id=(SELECT id FROM app.workspace WHERE slug=''team'')','55000');
UPDATE ops.run SET status='running',heartbeat_at=now(),checkpoint='{}';
