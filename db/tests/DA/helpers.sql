CREATE FUNCTION pg_temp.assert_true(ok boolean, message text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    IF ok IS DISTINCT FROM true THEN RAISE EXCEPTION 'Assertion failed: %', message; END IF;
END $$;

CREATE FUNCTION pg_temp.expect_error(statement text, expected_state text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    BEGIN
        EXECUTE statement;
    EXCEPTION WHEN OTHERS THEN
        IF SQLSTATE = expected_state THEN RETURN; END IF;
        RAISE EXCEPTION 'Expected SQLSTATE %, got %: %', expected_state, SQLSTATE, SQLERRM;
    END;
    RAISE EXCEPTION 'Expected SQLSTATE %, statement succeeded: %', expected_state, statement;
END $$;

-- Synthetic contract fixture, never collected course data.
CREATE FUNCTION pg_temp.seed_run(key text DEFAULT 'fixture:one', state text DEFAULT 'queued')
RETURNS uuid LANGUAGE plpgsql AS $$
DECLARE result_id uuid;
BEGIN
    INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,max_attempts,
        retryable_errors,backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,
        result_schema,cost_class,concurrency_cap,network,event_fields,continuations,handler,test_ref)
    VALUES ('test.fixture@1','acq_writer','cpu','scheduled','scheduled',2,'{}','{}',60,10,'fixture:{id}',
        '{"type":"object","additionalProperties":false}',
        '{"type":"object","additionalProperties":false}',
        'none',1,'none','{}','[]','test:fixture','db/tests/DA')
    ON CONFLICT DO NOTHING;
    INSERT INTO ops.run(workspace_id,processor_key,trigger,requested_by_kind,lane,queue_key,priority,
        idempotency_key,payload,status,max_attempts)
    SELECT id,'test.fixture@1','manual','system','cpu','scheduled',50,key,'{}',state,2
    FROM app.workspace WHERE slug='system' RETURNING id INTO result_id;
    RETURN result_id;
END $$;
