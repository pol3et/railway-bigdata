SELECT pg_temp.assert_true(EXISTS(SELECT FROM pg_extension WHERE extname='vector'), 'vector required');
SELECT pg_temp.assert_true('[1,2,3]'::vector <-> '[1,2,3]'::vector = 0, 'vector usable');
DO $$ DECLARE note jsonb; lang text; BEGIN
    SELECT obj_description(oid,'pg_extension')::jsonb INTO note FROM pg_extension WHERE extname='vector';
    PERFORM pg_temp.assert_true(note->>'probe'='railway-foundation/1','durable extension probe note');
    PERFORM pg_temp.assert_true(note->>'keyword_engine' IN ('bm25','builtin'),'explicit keyword decision');
    PERFORM pg_temp.assert_true(note->'pg_textsearch'->>'status' IN ('passed','unavailable','failed'),
        'optional extension outcome recorded');
    FOREACH lang IN ARRAY ARRAY['english','german','hungarian','simple'] LOOP
        PERFORM pg_temp.assert_true((note->'builtin'->lang->>'passed')::boolean, lang||' GIN search smoke');
        IF note->>'keyword_engine'='bm25' THEN
            PERFORM pg_temp.assert_true((note->'pg_textsearch'->'languages'->lang->>'passed')::boolean,
                lang||' BM25 index and query smoke');
        END IF;
    END LOOP;
    PERFORM pg_temp.assert_true(NOT EXISTS(SELECT FROM pg_class WHERE relname LIKE '_rail_probe_%'),
        'probe leaves no scratch relations');
END $$;
