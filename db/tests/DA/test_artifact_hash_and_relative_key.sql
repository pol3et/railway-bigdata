INSERT INTO raw.source(source_key,publisher_label,kind) VALUES ('fixture','Fixture','document');
INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,durability)
VALUES(repeat('a',64),4,'text/plain','sha256/aa/aa/'||repeat('a',64),'document_original','original');
SELECT pg_temp.expect_error($q$INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,durability)
    VALUES('short',1,'text/plain','sha256/sh/or/short','document_original','original')$q$, '23514');
DO $$ DECLARE key text; BEGIN
    FOREACH key IN ARRAY ARRAY['/tmp/file','../file','sha256/aa/../file',
        'sha256/aa/aa/'||repeat('b',64),'sha256\\bb\\bb\\'||repeat('b',64),
        'sha256/bb/bb/'||repeat('b',64)||'/extra'] LOOP
        PERFORM pg_temp.expect_error(format('INSERT INTO raw.artifact(sha256,byte_count,media_type,
            storage_key,artifact_class,durability) VALUES(%L,1,''text/plain'',%L,''parse_output'',''regenerable'')',
            repeat('b',64),key),'23514');
    END LOOP;
END $$;
SELECT pg_temp.expect_error($q$INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,durability)
    VALUES(repeat('b',64),-1,'text/plain','sha256/bb/bb/'||repeat('b',64),'parse_output','regenerable')$q$, '23514');
INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome)
SELECT id,'failed','https://example.invalid/fixture','{}','manual','http','failed' FROM raw.source;
SELECT pg_temp.expect_error($q$INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,
    capture_kind,outcome,http_status) SELECT id,'bad-304','https://example.invalid/fixture','{}',
    'manual','http','not_modified',304 FROM raw.source$q$, '23514');
INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,http_status,artifact_sha)
SELECT id,'new','https://example.invalid/fixture','{}','manual','http','new_bytes',200,repeat('a',64) FROM raw.source;
INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,http_status,artifact_sha,prior_fetch_id)
SELECT source_id,'304','https://example.invalid/fixture','{}','manual','http','not_modified',304,artifact_sha,id
FROM raw.fetch WHERE request_key='new';
INSERT INTO raw.evidence(artifact_sha,selector_type,selector,selector_digest,retention,display,strength)
VALUES(repeat('a',64),'text','{"start":0,"end":4}',repeat('c',64),'original_bytes','full','native_verified');
SELECT pg_temp.expect_error($q$INSERT INTO raw.evidence(artifact_sha,selector_type,selector,selector_digest,
    retention,display,strength) SELECT artifact_sha,selector_type,selector,selector_digest,retention,display,strength
    FROM raw.evidence$q$, '23505');
