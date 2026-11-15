-- S: acquisition registration and dependency reads (M 3.14).
-- Registration rows remain append-only. Canonical evidence still goes through T;
-- no direct raw.evidence/core/stats/entity/fact mutation capability is granted.
GRANT USAGE ON SCHEMA acq,entity,app TO acq_writer;
GRANT SELECT (id,source_key,kind) ON raw.source TO acq_writer;
GRANT INSERT (source_key,publisher_label,kind,home_url) ON raw.source TO acq_writer;
GRANT SELECT ON raw.fetch TO acq_writer;
GRANT INSERT (source_id,run_id,request_key,requested_uri,request,trigger,capture_kind,
 conditional_request,http_status,response_headers,outcome,artifact_sha,prior_fetch_id,
 failure_code,captured_at,rights_check_id) ON raw.fetch TO acq_writer;
GRANT SELECT (id,artifact_sha,selector_digest) ON raw.evidence TO acq_writer;
GRANT SELECT (id,rights_case,retention,display) ON acq.rights_check TO acq_writer;
GRANT INSERT (host,url,display) ON acq.rights_check TO acq_writer;
GRANT SELECT (link_id) ON acq.link_ref TO acq_writer;
GRANT INSERT (link_id,url,host,origin,found_in_artifact_sha,found_in_record_id,locator)
 ON acq.link_ref TO acq_writer;
GRANT SELECT (id,source_id,publisher_code,release_lineage) ON core.dataset TO acq_writer;
GRANT SELECT (id,dataset_id,edition_key) ON core.edition TO acq_writer;
GRANT SELECT (id,status,counters) ON core.reading TO acq_writer;
GRANT SELECT (id,origin_source_id) ON entity.entity TO acq_writer;
GRANT SELECT (id,slug) ON app.workspace TO acq_writer;
GRANT SELECT (id,workspace_id) ON ops.run TO acq_writer;
-- HTTP capacity is operational state, owned by job_runner, not acq_writer.
GRANT USAGE ON SCHEMA acq TO job_runner;
GRANT SELECT (host,politeness,valid_from) ON acq.host_policy TO job_runner;
GRANT INSERT (host_key,rate_per_min,burst,max_concurrent,tokens)
 ON ops.host_budget TO job_runner;
