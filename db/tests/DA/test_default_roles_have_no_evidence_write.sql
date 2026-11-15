DO $$ DECLARE role_name text; tbl text; privilege text; BEGIN
    FOREACH role_name IN ARRAY ARRAY['view_owner','rail_catalog_reader','rail_stats_reader',
        'rail_record_reader','rail_document_reader','rail_result_writer','rail_result_reader',
        'rail_widget_writer','rail_step_runner','rail_fetch_requester','rail_query_logger',
        'rail_agent_writer','acq_writer','doc_writer','job_runner','review_writer',
        'rail_eval_runner','rail_prompt_builder','app_rw','admin_ro','admin_ops'] LOOP
        PERFORM pg_temp.assert_true(EXISTS(SELECT FROM pg_roles WHERE rolname=role_name
            AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolbypassrls
            AND NOT rolreplication), 'unprivileged role '||role_name);
        PERFORM pg_temp.assert_true(NOT pg_has_role(role_name,'data_owner','MEMBER'), 'no owner membership');
        FOR tbl IN SELECT format('%I.%I',schemaname,tablename) FROM pg_tables
            WHERE schemaname IN ('raw','acq','core','ops','app') LOOP
            FOREACH privilege IN ARRAY ARRAY['INSERT','UPDATE','DELETE','TRUNCATE','TRIGGER'] LOOP
                PERFORM pg_temp.assert_true(NOT has_table_privilege(role_name,tbl,privilege),
                    role_name||' denied '||privilege||' on '||tbl);
            END LOOP;
        END LOOP;
        PERFORM pg_temp.assert_true(NOT has_database_privilege(role_name,current_database(),'TEMP'),
            'no temporary privilege until lane S grants it');
        PERFORM pg_temp.assert_true(NOT has_schema_privilege(role_name,'public','CREATE'), 'no public create');
    END LOOP;
END $$;
SET LOCAL ROLE data_owner;
CREATE FUNCTION core.da_future_function() RETURNS int LANGUAGE sql AS 'SELECT 1';
CREATE TABLE core.da_future_table(id uuid);
RESET ROLE;
SELECT pg_temp.assert_true(NOT has_function_privilege('admin_ro','core.da_future_function()','EXECUTE'),
    'new functions do not regain PUBLIC execute');
SELECT pg_temp.assert_true(NOT has_table_privilege('acq_writer','core.da_future_table','INSERT'),
    'future tables stay denied');
-- The helper remains SECURITY INVOKER: it must exercise admin_ro permissions.
GRANT EXECUTE ON FUNCTION pg_temp.expect_error(text,text) TO admin_ro;
SET LOCAL ROLE admin_ro;
SELECT pg_temp.expect_error($q$INSERT INTO raw.source(source_key,publisher_label,kind)
    VALUES('forbidden','Forbidden','news')$q$, '42501');
SELECT pg_temp.expect_error('SELECT core.da_future_function()', '42501');
RESET ROLE;
