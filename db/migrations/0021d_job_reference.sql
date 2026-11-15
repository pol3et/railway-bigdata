-- J owns the registry loader and flow definitions. Component manifests remain
-- in their owners' packages and are installed by jobs register after migrations.
SET LOCAL ROLE data_owner;
CREATE OR REPLACE FUNCTION ops.register_processor(p jsonb)
RETURNS text LANGUAGE plpgsql SET search_path = pg_catalog, ops AS $$
DECLARE existing ops.processor; candidate ops.processor;
BEGIN
  candidate := jsonb_populate_record(NULL::ops.processor, p);
  SELECT * INTO existing FROM ops.processor WHERE processor_key=candidate.processor_key;
  IF FOUND THEN
    IF (to_jsonb(existing) - 'created_at') IS DISTINCT FROM
       (to_jsonb(candidate) - 'created_at') THEN
      RAISE EXCEPTION 'processor version already registered with different manifest';
    END IF;
    RETURN existing.processor_key;
  END IF;
  INSERT INTO ops.processor (
    processor_key,owner_role,lane,queue_key,priority_class,max_attempts,retryable_errors,
    backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,
    cost_class,model_role_label,concurrency_cap,network,event_fields,continuations,handler,test_ref)
  VALUES (candidate.processor_key,candidate.owner_role,candidate.lane,candidate.queue_key,
    candidate.priority_class,candidate.max_attempts,candidate.retryable_errors,candidate.backoff,
    candidate.timeout_s,candidate.heartbeat_s,candidate.idempotency_template,candidate.payload_schema,
    candidate.result_schema,candidate.cost_class,candidate.model_role_label,candidate.concurrency_cap,
    candidate.network,candidate.event_fields,candidate.continuations,candidate.handler,candidate.test_ref);
  RETURN candidate.processor_key;
END $$;
REVOKE ALL ON FUNCTION ops.register_processor(jsonb) FROM PUBLIC;

INSERT INTO ops.flow (flow_key,title,kind,owner_role,description,enabled) VALUES
 ('stats_refresh','Statistics refresh','ingest','acquisition','Structured statistics acquisition',true),
 ('cef_trail','Funding trail','ingest','acquisition','Funding records acquisition',true),
 ('documents','Documents','process','documents','Document processing',true),
 ('on_request','On request','ingest','acquisition','Explicit user fetch requests',true),
 ('matching','Matching','process','review','Deterministic matching and review',true),
 ('evaluation','Evaluation','evaluate','evaluation','Evaluation runs',true)
ON CONFLICT (flow_key) DO NOTHING;
RESET ROLE;
