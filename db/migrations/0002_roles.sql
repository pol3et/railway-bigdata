-- Passwords and connection provisioning belong to the owner. These roles never
-- embed credentials. Runtime grants are deliberately deferred to 0019 (lane S).
DO $$
DECLARE role_name text;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['data_owner','view_owner','migrator',
        'rail_catalog_reader','rail_stats_reader','rail_record_reader','rail_document_reader',
        'rail_result_writer','rail_result_reader','rail_widget_writer','rail_step_runner',
        'rail_fetch_requester','rail_query_logger','rail_agent_writer','acq_writer','doc_writer',
        'job_runner','review_writer','rail_eval_runner','rail_prompt_builder','app_rw','admin_ro','admin_ops'] LOOP
        IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname=role_name) THEN
            EXECUTE format('CREATE ROLE %I %s NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS',
                role_name,CASE WHEN role_name IN ('data_owner','view_owner') THEN 'NOLOGIN' ELSE 'LOGIN' END);
        ELSIF EXISTS(SELECT FROM pg_roles WHERE rolname=role_name
            AND (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls
                OR (rolname IN ('data_owner','view_owner') AND rolcanlogin))) THEN
            RAISE EXCEPTION 'Existing role % violates the foundation role boundary',role_name;
        END IF;
        -- Global revoke is required: an IN SCHEMA revoke cannot remove the
        -- implicit PUBLIC execute privilege of newly created functions.
        EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I REVOKE ALL ON TABLES FROM PUBLIC',role_name);
        EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I REVOKE ALL ON SEQUENCES FROM PUBLIC',role_name);
        EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I REVOKE ALL ON FUNCTIONS FROM PUBLIC',role_name);
        EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I REVOKE ALL ON TYPES FROM PUBLIC',role_name);
        EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I REVOKE ALL ON SCHEMAS FROM PUBLIC',role_name);
    END LOOP;
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC',current_database());
END $$;
GRANT data_owner, view_owner TO migrator WITH INHERIT FALSE;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO data_owner, view_owner;

-- Cover later DDL executed by the bootstrap session as well as SET ROLE owners.
ALTER DEFAULT PRIVILEGES REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES REVOKE ALL ON SEQUENCES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES REVOKE ALL ON FUNCTIONS FROM PUBLIC;
ALTER DEFAULT PRIVILEGES REVOKE ALL ON TYPES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES REVOKE ALL ON SCHEMAS FROM PUBLIC;
