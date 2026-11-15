SELECT pg_temp.assert_true(current_setting('server_version_num')::int >= 180000, 'Postgres 18');
SELECT pg_temp.assert_true(
    (SELECT count(*) FROM pg_tables WHERE schemaname IN ('app','ops','raw','acq','core'))=24,
    'exactly 24 foundation business tables');
SELECT pg_temp.assert_true(
    (SELECT count(*) FROM pg_namespace WHERE nspname IN
        ('app','ops','raw','acq','core','stats','entity','fact','doc','catalog','review','eval',
         'conv','serve','agent_v','admin'))=16, 'all data and view schemas');
SELECT pg_temp.assert_true((SELECT array_agg(slug ORDER BY slug) FROM app.workspace)
    = ARRAY['system','team'], 'workspaces seeded');
SELECT pg_temp.assert_true((SELECT array_agg(platform_role ORDER BY platform_role) FROM app.user_account)
    = ARRAY['admin','editor','reviewer'], 'three local identities without credentials');
SELECT pg_temp.assert_true(NOT EXISTS (
    SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname IN ('app','ops','raw','acq','core') AND c.relkind IN ('r','S')
    AND pg_get_userbyid(c.relowner)<>'data_owner'), 'data owner owns tables and sequences');
SELECT pg_temp.assert_true(NOT EXISTS (
    SELECT 1 FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace
    WHERE n.nspname IN ('app','ops','raw','acq','core') AND c.contype='f'
    AND (c.confdeltype<>'r' OR c.confupdtype<>'r')), 'foreign keys restrict changes');
SELECT pg_temp.assert_true(to_regprocedure('core.publish_reading(uuid)') IS NULL,
    'publication remains lane T responsibility');
