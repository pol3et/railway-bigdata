-- S integration: G/R deliberately deferred these capabilities to the grants step.
GRANT USAGE ON SCHEMA ops TO rail_agent_writer,acq_writer,doc_writer,review_writer,rail_eval_runner;
GRANT EXECUTE ON FUNCTION ops.model_room_left(uuid,text,text)
 TO job_runner,rail_agent_writer,acq_writer,doc_writer,review_writer,rail_eval_runner;
GRANT EXECUTE ON FUNCTION ops.reserve_model_call(jsonb),ops.record_model_call(uuid,jsonb)
 TO rail_agent_writer,acq_writer,doc_writer,review_writer,rail_eval_runner;
GRANT USAGE ON SCHEMA raw TO acq_writer,doc_writer,admin_ops;
GRANT SELECT ON raw.artifact TO acq_writer,doc_writer,admin_ops;
GRANT EXECUTE ON FUNCTION raw.storage_lock(text),raw.storage_write_lock(text),raw.storage_register(jsonb)
 TO acq_writer,doc_writer;
GRANT EXECUTE ON FUNCTION raw.storage_lock(text),raw.storage_cleanup_gate(text),raw.storage_is_cited(text)
 TO admin_ops;
GRANT EXECUTE ON FUNCTION raw.storage_audit(text,text,jsonb,jsonb,jsonb,text)
 TO acq_writer,doc_writer,admin_ops;
GRANT SELECT ON admin.v_storage TO admin_ops;
