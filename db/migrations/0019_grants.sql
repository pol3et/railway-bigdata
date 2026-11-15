-- S: explicit capabilities, never a wildcard EXECUTE grant to runtime roles.
GRANT USAGE ON SCHEMA raw,acq,core,stats,entity,fact,doc,catalog,review,eval,app,conv,serve,ops,agent_v,admin TO view_owner,admin_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA raw,acq,core,stats,entity,fact,doc,catalog,review,eval,app,conv,serve,ops,agent_v,admin TO view_owner,admin_ro;
GRANT EXECUTE ON FUNCTION core.readings_at(timestamptz),fact.link_status_at(timestamptz) TO view_owner;
GRANT USAGE ON SCHEMA agent_v TO rail_catalog_reader,rail_stats_reader,rail_record_reader,rail_document_reader;
GRANT SELECT ON agent_v.catalog_entries,agent_v.bindings,agent_v.binding_coverage,agent_v.aliases TO rail_catalog_reader;
GRANT SELECT ON agent_v.observations,agent_v.catalog_entries,agent_v.bindings,agent_v.binding_coverage TO rail_stats_reader;
GRANT EXECUTE ON FUNCTION agent_v.observations_at(timestamptz,timestamptz),agent_v.bindings_at(timestamptz),agent_v.catalog_entries_at(timestamptz) TO rail_stats_reader;
GRANT EXECUTE ON FUNCTION agent_v.bindings_at(timestamptz),agent_v.catalog_entries_at(timestamptz) TO rail_catalog_reader;
GRANT SELECT ON agent_v.records,agent_v.statements,agent_v.money_flows,agent_v.assertions,agent_v.evidence TO rail_record_reader;
GRANT EXECUTE ON FUNCTION agent_v.records_at(timestamptz,timestamptz),agent_v.assertions_at(timestamptz,timestamptz),agent_v.project_money_at(uuid,timestamptz,timestamptz) TO rail_record_reader;
GRANT EXECUTE ON FUNCTION agent_v.document_readings() TO rail_document_reader;
GRANT SELECT ON agent_v.chunks,agent_v.chunk_passages,agent_v.chunk_embeddings,agent_v.passages,agent_v.pages,agent_v.tables,agent_v.table_cells,agent_v.figures,agent_v.evidence TO rail_document_reader;
GRANT USAGE ON SCHEMA serve TO rail_result_reader,rail_result_writer,rail_widget_writer,rail_step_runner,rail_agent_writer,app_rw;
GRANT EXECUTE ON FUNCTION serve.save_result(jsonb,jsonb,jsonb) TO rail_result_writer,rail_step_runner;
GRANT EXECUTE ON FUNCTION serve.read_result(jsonb,text,integer,integer),serve.result_lineage(jsonb,text) TO rail_result_reader,rail_step_runner;
GRANT EXECUTE ON FUNCTION serve.create_widget(jsonb,text),serve.append_widget_version(jsonb,uuid,integer,jsonb) TO rail_widget_writer;
GRANT EXECUTE ON FUNCTION serve.read_widget(jsonb,uuid,integer) TO rail_widget_writer,rail_result_reader,app_rw;
GRANT EXECUTE ON FUNCTION serve.create_report(jsonb,text),serve.save_report_version(jsonb,uuid,integer,jsonb,jsonb),serve.read_report(jsonb,uuid,integer) TO app_rw;
GRANT USAGE ON SCHEMA conv TO rail_agent_writer,app_rw;
GRANT EXECUTE ON FUNCTION conv.create_conversation(jsonb,text) TO rail_agent_writer,app_rw;
GRANT EXECUTE ON FUNCTION conv.append_message(jsonb,jsonb) TO rail_agent_writer;
GRANT EXECUTE ON FUNCTION conv.append_user_message(jsonb,jsonb) TO app_rw;
GRANT EXECUTE ON FUNCTION conv.start_run(jsonb,jsonb),conv.finish_run(jsonb,uuid,jsonb),conv.record_tool_call(jsonb,jsonb) TO rail_agent_writer;
GRANT EXECUTE ON FUNCTION conv.record_signal(jsonb,jsonb) TO rail_agent_writer;
GRANT EXECUTE ON FUNCTION conv.record_feedback(jsonb,jsonb) TO app_rw;
GRANT USAGE ON SCHEMA acq TO rail_fetch_requester,app_rw;
GRANT EXECUTE ON FUNCTION acq.request_fetch(jsonb,uuid,uuid,text),acq.fetch_status(jsonb,uuid) TO rail_fetch_requester,app_rw;
-- T's public APIs: no helper, trigger, or direct-table mutation grants.
GRANT USAGE ON SCHEMA core TO acq_writer,doc_writer;
GRANT USAGE ON SCHEMA stats TO acq_writer;
GRANT USAGE ON SCHEMA doc TO doc_writer;
GRANT EXECUTE ON FUNCTION core.create_dataset(jsonb),core.register_edition(jsonb),stats.create_series(jsonb) TO acq_writer;
GRANT EXECUTE ON FUNCTION core.start_reading(uuid,text,text,text,text,uuid,text),core.publish_reading(uuid,jsonb),
 core.finish_reading(uuid,text,jsonb) TO acq_writer,doc_writer;
GRANT EXECUTE ON FUNCTION doc.append_search(uuid,jsonb) TO doc_writer;
GRANT EXECUTE ON FUNCTION core.source_time(timestamptz,timestamptz,text),core.records_at(timestamptz,timestamptz,text,text),
 stats.memberships_at(uuid[],timestamptz,timestamptz,text),stats.observations_at(uuid[],timestamptz,timestamptz,text) TO view_owner;
-- G/H/R retain their own grants; those optional later functions are not widened here.
DO $$ DECLARE r text; BEGIN
 FOREACH r IN ARRAY ARRAY['migrator','rail_catalog_reader','rail_stats_reader','rail_record_reader','rail_document_reader',
  'rail_result_writer','rail_result_reader','rail_widget_writer','rail_step_runner','rail_fetch_requester','rail_query_logger',
  'rail_agent_writer','acq_writer','doc_writer','job_runner','review_writer','rail_eval_runner','rail_prompt_builder','app_rw','admin_ro','admin_ops'] LOOP
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I',current_database(),r);
 END LOOP;
 EXECUTE format('GRANT TEMPORARY ON DATABASE %I TO rail_step_runner',current_database());
 FOREACH r IN ARRAY ARRAY['rail_catalog_reader','rail_stats_reader','rail_record_reader','rail_document_reader','rail_result_reader'] LOOP
  EXECUTE format('ALTER ROLE %I SET statement_timeout = %L',r,'10s');
  EXECUTE format('ALTER ROLE %I SET lock_timeout = %L',r,'1s');
  EXECUTE format('ALTER ROLE %I SET idle_in_transaction_session_timeout = %L',r,'15s');
  EXECUTE format('ALTER ROLE %I SET work_mem = %L',r,'16MB');
  EXECUTE format('ALTER ROLE %I SET temp_file_limit = %L',r,'128MB');
  EXECUTE format('ALTER ROLE %I CONNECTION LIMIT 4',r);
 END LOOP;
END $$;

GRANT EXECUTE ON FUNCTION agent_v.coverage_rows() TO rail_catalog_reader,rail_stats_reader;
GRANT EXECUTE ON FUNCTION agent_v.evidence_rows() TO rail_record_reader,rail_document_reader;
GRANT USAGE ON SCHEMA admin TO admin_ops,data_owner;
GRANT EXECUTE ON FUNCTION admin.revoke_handle(jsonb,text,uuid,text),admin.trash_conversation(jsonb,uuid,uuid,text) TO admin_ops;
-- Job rows are operational, with immutable attribution guarded by DA's trigger.
GRANT USAGE ON SCHEMA ops TO job_runner;
GRANT SELECT ON ops.processor,ops.flow,ops.job,ops.run,ops.run_event,ops.host_budget TO job_runner;
GRANT INSERT ON ops.run,ops.run_event TO job_runner;
GRANT USAGE ON SEQUENCE ops.run_event_seq_seq TO job_runner;
GRANT UPDATE(status,final,hold_reason,cancel_requested,run_after,lease_owner,lease_expires_at,heartbeat_at,
 checkpoint,result,counters,error_code,error_detail,cost_estimate_micro_usd,log_artifact_sha,started_at,finished_at) ON ops.run TO job_runner;
GRANT UPDATE(last_planned_window,next_due_at) ON ops.job TO job_runner;
GRANT UPDATE(tokens,refilled_at,running,paused_until,pause_reason,consecutive_failures,updated_at) ON ops.host_budget TO job_runner;
