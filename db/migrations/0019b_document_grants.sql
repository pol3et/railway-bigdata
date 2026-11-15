-- S: document workers use doc_writer for derived bytes, job_runner for ops.
-- Reaffirm the named raw capabilities from 0019a; no evidence grant to job_runner.
GRANT USAGE ON SCHEMA raw,ops TO doc_writer;
GRANT SELECT ON raw.artifact TO doc_writer;
GRANT EXECUTE ON FUNCTION raw.storage_lock(text),raw.storage_write_lock(text),raw.storage_register(jsonb),
 raw.storage_audit(text,text,jsonb,jsonb,jsonb,text) TO doc_writer;
-- Administrative rendering validates attribution without exposing payloads.
GRANT SELECT (id,workspace_id) ON ops.run TO doc_writer;
