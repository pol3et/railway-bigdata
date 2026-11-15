-- Bootstrap as the deployment role with extension-install privileges. The
-- migration tool records this file once; do not re-run DDL outside its manifest.
DO $$ BEGIN
    IF current_setting('server_version_num')::integer < 180000 THEN
        RAISE EXCEPTION 'Railway requires PostgreSQL 18 or newer';
    END IF;
END $$;
CREATE EXTENSION IF NOT EXISTS vector;

-- A durable migration note on the required extension avoids adding a business
-- table before app/ops exist. Consumers read obj_description(...,'pg_extension').
-- Every smoke builds an index, queries it, verifies the expected hit and checks
-- EXPLAIN selected that index. CREATE EXTENSION alone is not qualification.
DO $$
DECLARE
    lang text;
    term text;
    table_name text;
    index_name text;
    plan json;
    found_id integer;
    builtin jsonb := '{}';
    optional jsonb := '{"status":"unavailable","languages":{}}';
    languages jsonb := '{}';
    note jsonb;
    keyword_engine text := 'builtin';
BEGIN
    PERFORM set_config('enable_seqscan','off',true);
    FOREACH lang IN ARRAY ARRAY['english','german','hungarian','simple'] LOOP
        term := CASE lang WHEN 'german' THEN 'Eisenbahn' WHEN 'hungarian' THEN 'vasút' ELSE 'railway' END;
        table_name := '_rail_probe_' || lang;
        index_name := table_name || '_gin';
        EXECUTE format('CREATE TABLE public.%I (id integer PRIMARY KEY, content text NOT NULL,
            lex tsvector GENERATED ALWAYS AS (to_tsvector(%L::regconfig,content)) STORED)', table_name, lang);
        EXECUTE format('INSERT INTO public.%I(id,content) VALUES (1,%L),(2,''unrelated agriculture'')',table_name,term);
        EXECUTE format('CREATE INDEX %I ON public.%I USING gin(lex)',index_name,table_name);
        EXECUTE format('SELECT id FROM public.%I WHERE lex @@ plainto_tsquery(%L,%L)',table_name,lang,term) INTO found_id;
        EXECUTE format('EXPLAIN (FORMAT JSON) SELECT id FROM public.%I WHERE lex @@ plainto_tsquery(%L,%L)',table_name,lang,term) INTO plan;
        IF found_id IS DISTINCT FROM 1 OR position(index_name in plan::text)=0 THEN
            RAISE EXCEPTION 'Built-in keyword smoke failed for %',lang;
        END IF;
        builtin := builtin || jsonb_build_object(lang,jsonb_build_object('passed',true,'index','gin'));
        EXECUTE format('DROP TABLE public.%I',table_name);
    END LOOP;

    IF EXISTS(SELECT FROM pg_available_extensions WHERE name='pg_textsearch') THEN
        BEGIN
            CREATE EXTENSION IF NOT EXISTS pg_textsearch;
            FOREACH lang IN ARRAY ARRAY['english','german','hungarian','simple'] LOOP
                term := CASE lang WHEN 'german' THEN 'Eisenbahn' WHEN 'hungarian' THEN 'vasút' ELSE 'railway' END;
                table_name := '_rail_probe_' || lang;
                index_name := table_name || '_bm25';
                EXECUTE format('CREATE TABLE public.%I(id integer PRIMARY KEY,content text NOT NULL)',table_name);
                EXECUTE format('INSERT INTO public.%I VALUES (1,%L),(2,''unrelated agriculture'')',table_name,term);
                EXECUTE format('CREATE INDEX %I ON public.%I USING bm25(content) WITH (text_config=%L)',index_name,table_name,lang);
                EXECUTE format('SELECT id FROM public.%I ORDER BY content <@> %L LIMIT 1',table_name,term) INTO found_id;
                EXECUTE format('EXPLAIN (FORMAT JSON) SELECT id FROM public.%I ORDER BY content <@> %L LIMIT 1',table_name,term) INTO plan;
                IF found_id IS DISTINCT FROM 1 OR position(index_name in plan::text)=0 THEN
                    RAISE EXCEPTION 'BM25 index/query smoke failed for %',lang;
                END IF;
                languages := languages || jsonb_build_object(lang,jsonb_build_object('passed',true,'index','bm25'));
                EXECUTE format('DROP TABLE public.%I',table_name);
            END LOOP;
            optional := jsonb_build_object('status','passed','languages',languages,
                'version',(SELECT extversion FROM pg_extension WHERE extname='pg_textsearch'));
            keyword_engine := 'bm25';
        EXCEPTION WHEN OTHERS THEN
            -- Subtransaction rolls back extension/probe objects on any failure.
            optional := jsonb_build_object('status','failed','sqlstate',SQLSTATE,
                'failed_language',lang,'languages',languages);
        END;
    END IF;
    note := jsonb_build_object('probe','railway-foundation/1','keyword_engine',keyword_engine,
        'postgres_version',current_setting('server_version'),'builtin',builtin,'pg_textsearch',optional);
    EXECUTE format('COMMENT ON EXTENSION vector IS %L',note::text);
    RAISE NOTICE 'Railway extension probe: %',note;
END $$;
