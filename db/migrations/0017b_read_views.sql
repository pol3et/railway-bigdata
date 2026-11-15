-- S: scoped readers. Base access belongs to the non-login view owner only.
CREATE FUNCTION agent_v.records_at(source_asof timestamptz,system_asof timestamptz)
RETURNS SETOF core.record LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT (v.rec).* FROM (
  SELECT DISTINCT ON(rec.kind,rec.lineage_key) rec AS rec FROM core.record rec
  JOIN core.readings_at(system_asof) rd ON rd.id=rec.reading_id
  WHERE rec.known_from<=source_asof AND rec.recorded_at<=system_asof
  ORDER BY rec.kind,rec.lineage_key,rec.known_from DESC,rec.recorded_at DESC,rec.id DESC
 ) v WHERE (v.rec).state='present'
$$;
CREATE FUNCTION agent_v.observations_at(source_asof timestamptz,system_asof timestamptz)
RETURNS TABLE(series_id uuid,period_key text,state text,record_id uuid,value_num numeric,value_raw text,
 value_status text,cell_flags text[],missing_reason text,flags text[],known_from timestamptz,
 known_from_basis text,evidence_id uuid,reading_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT x.* FROM (
  SELECT DISTINCT ON(m.series_id,m.period_key) m.series_id,m.period_key,m.state,o.id,o.value_num,
   o.value_raw,o.value_status,o.cell_flags,o.missing_reason,o.flags,e.captured_at,e.captured_basis,m.evidence_id,m.reading_id
  FROM stats.edition_observation m JOIN core.readings_at(system_asof) rd ON rd.id=m.reading_id
  JOIN core.edition e ON e.id=rd.edition_id LEFT JOIN stats.observation o ON o.id=m.observation_id
  WHERE e.captured_at<=source_asof
  ORDER BY m.series_id,m.period_key,e.captured_at DESC,rd.published_at DESC,rd.id DESC
 ) x WHERE x.state='present'
$$;
CREATE FUNCTION agent_v.assertions_at(source_asof timestamptz,system_asof timestamptz)
RETURNS TABLE(id uuid,subject_id uuid,predicate text,object_id uuid,basis text,method text,status text,decision_id uuid,number_eligible boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT a.id,a.subject_id,a.predicate,a.object_id,a.basis,a.method,s.status,s.decision_id,
  s.status IN ('human_accepted','policy_accepted') FROM fact.assertion a
 JOIN agent_v.records_at(source_asof,system_asof) r ON r.id=a.id JOIN fact.link_status_at(system_asof) s ON s.assertion_id=a.id
$$;
-- Displaying a source money row is not permission to attribute it across a link.
CREATE FUNCTION agent_v.project_money_at(project uuid,source_asof timestamptz,system_asof timestamptz)
RETURNS TABLE(record_id uuid,amount numeric,currency text,kind text,link_id uuid,decision_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT m.id,m.amount,m.currency,m.kind,a.id,a.decision_id FROM fact.money_flow m
 JOIN agent_v.records_at(source_asof,system_asof) r ON r.id=m.id
 JOIN agent_v.assertions_at(source_asof,system_asof) a ON a.subject_id=m.context_id
  AND a.object_id=project AND a.predicate='funds' AND a.number_eligible
$$;
CREATE FUNCTION agent_v.catalog_entries_at(system_asof timestamptz)
RETURNS SETOF catalog.metric LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT DISTINCT ON(m.metric_key) m.* FROM catalog.metric m WHERE m.recorded_at<=system_asof AND m.status='accepted'
 ORDER BY m.metric_key,m.recorded_at DESC,m.version DESC
$$;
CREATE FUNCTION agent_v.bindings_at(system_asof timestamptz)
RETURNS SETOF catalog.metric_binding LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT DISTINCT ON(b.binding_key) b.* FROM catalog.metric_binding b
 JOIN agent_v.catalog_entries_at(system_asof) m ON m.id=b.metric_id
 JOIN catalog.column_semantics s ON s.id=b.semantics_id AND s.status='accepted' AND s.recorded_at<=system_asof
 WHERE b.recorded_at<=system_asof AND b.status='accepted' ORDER BY b.binding_key,b.recorded_at DESC,b.version DESC
$$;
CREATE VIEW agent_v.records WITH(security_barrier=true) AS SELECT * FROM agent_v.records_at(now(),now());
CREATE VIEW agent_v.observations WITH(security_barrier=true) AS SELECT * FROM agent_v.observations_at(now(),now());
CREATE VIEW agent_v.assertions WITH(security_barrier=true) AS SELECT * FROM agent_v.assertions_at(now(),now());
CREATE VIEW agent_v.statements WITH(security_barrier=true) AS
 SELECT s.*,r.evidence_id,r.known_from,r.known_from_basis,r.recorded_at FROM fact.statement s JOIN agent_v.records r USING(id);
CREATE VIEW agent_v.money_flows WITH(security_barrier=true) AS
 SELECT m.*,r.evidence_id,r.known_from,r.known_from_basis,r.recorded_at FROM fact.money_flow m JOIN agent_v.records r USING(id);
CREATE VIEW agent_v.catalog_entries WITH(security_barrier=true) AS SELECT * FROM agent_v.catalog_entries_at(now());
CREATE VIEW agent_v.bindings WITH(security_barrier=true) AS SELECT * FROM agent_v.bindings_at(now());
CREATE FUNCTION agent_v.coverage_rows() RETURNS TABLE(binding_id uuid,binding_key text,metric_id uuid,frequency text,
 dimension_map jsonb,population_note text,definition_note text,row_count bigint,value_count bigint,first_period text,last_period text,gap_count bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT b.id AS binding_id,b.binding_key,b.metric_id,b.frequency,b.dimension_map,b.population_note,b.definition_note,
 count(o.record_id) AS row_count,count(o.value_num) AS value_count,min(o.period_key) AS first_period,max(o.period_key) AS last_period,
 count(*) FILTER(WHERE o.missing_reason='not_observed') AS gap_count
 FROM agent_v.bindings b LEFT JOIN stats.series s ON s.dataset_id=b.dataset_id AND s.dimensions @> b.native_filter
 LEFT JOIN agent_v.observations o ON o.series_id=s.id
 GROUP BY b.id,b.binding_key,b.metric_id,b.frequency,b.dimension_map,b.population_note,b.definition_note
$$;
CREATE VIEW agent_v.binding_coverage WITH(security_barrier=true) AS SELECT * FROM agent_v.coverage_rows();
CREATE VIEW agent_v.aliases WITH(security_barrier=true) AS
 SELECT DISTINCT ON(term_norm,language,target_kind,target_key) * FROM catalog.term
 WHERE status='accepted' AND recorded_at<=now()
 ORDER BY term_norm,language,target_kind,target_key,recorded_at DESC,version DESC;
CREATE FUNCTION agent_v.document_readings() RETURNS TABLE(id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT r.id FROM core.readings_at(now()) r JOIN core.edition e ON e.id=r.edition_id AND e.captured_at<=now()
$$;
CREATE VIEW agent_v.passages WITH(security_barrier=true) AS
 SELECT p.* FROM doc.passage p JOIN agent_v.document_readings() r ON r.id=p.reading_id;
CREATE VIEW agent_v.pages WITH(security_barrier=true) AS
 SELECT p.* FROM doc.page p JOIN agent_v.document_readings() r ON r.id=p.reading_id;
CREATE VIEW agent_v.chunks WITH(security_barrier=true) AS
 SELECT c.* FROM doc.chunk c JOIN agent_v.document_readings() r ON r.id=c.reading_id;
CREATE VIEW agent_v.chunk_passages WITH(security_barrier=true) AS SELECT cp.* FROM doc.chunk_passage cp JOIN agent_v.chunks c ON c.id=cp.chunk_id;
CREATE VIEW agent_v.chunk_embeddings WITH(security_barrier=true) AS SELECT e.* FROM doc.chunk_embedding e JOIN agent_v.chunks c ON c.id=e.chunk_id WHERE e.state='ready';
CREATE VIEW agent_v.tables WITH(security_barrier=true) AS SELECT t.* FROM doc.doc_table t JOIN agent_v.passages p ON p.id=t.passage_id;
CREATE VIEW agent_v.table_cells WITH(security_barrier=true) AS SELECT c.* FROM doc.table_cell c JOIN agent_v.tables t ON t.id=c.table_id;
-- Figures have no business table in this cut; available captions remain passages.
CREATE VIEW agent_v.figures WITH(security_barrier=true) AS SELECT p.* FROM agent_v.passages p WHERE p.kind IN ('figure','figure_caption');
CREATE FUNCTION agent_v.evidence_rows() RETURNS SETOF raw.evidence
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
SELECT e.* FROM raw.evidence e
 WHERE EXISTS(SELECT FROM agent_v.records r WHERE r.evidence_id=e.id)
 OR EXISTS(SELECT FROM agent_v.passages p WHERE p.evidence_id=e.id)
 OR EXISTS(SELECT FROM agent_v.table_cells c WHERE c.evidence_id=e.id)
 OR EXISTS(SELECT FROM agent_v.observations o WHERE o.evidence_id=e.id)
$$;
CREATE VIEW agent_v.evidence WITH(security_barrier=true) AS SELECT * FROM agent_v.evidence_rows();
CREATE VIEW admin.v_tables AS
 SELECT n.nspname AS schema_name,c.relname AS table_name,c.reltuples::bigint AS estimated_rows,
 pg_total_relation_size(c.oid) AS size_bytes,NULL::timestamptz AS last_write
 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind='r'
 AND n.nspname IN ('raw','acq','core','stats','entity','fact','doc','catalog','review','eval','app','conv','serve','ops');
CREATE VIEW admin.v_conversations AS SELECT * FROM conv.conversation;
CREATE VIEW admin.v_messages AS SELECT * FROM conv.message;
CREATE VIEW admin.v_feedback AS SELECT DISTINCT ON(workspace_id,user_id,message_id,target_kind,target_id) * FROM conv.feedback
 ORDER BY workspace_id,user_id,message_id,target_kind,target_id,created_at DESC,id DESC;
CREATE VIEW admin.v_cases AS SELECT * FROM conv.case;
CREATE VIEW admin.v_flow_runs AS SELECT r.*,j.job_key,f.flow_key FROM ops.run r LEFT JOIN ops.job j ON j.id=r.job_id LEFT JOIN ops.flow f ON f.id=j.flow_id;
CREATE VIEW admin.v_jobs AS SELECT j.*,f.flow_key FROM ops.job j JOIN ops.flow f ON f.id=j.flow_id;
CREATE VIEW admin.v_sources AS SELECT * FROM raw.source;
CREATE VIEW admin.v_host_budgets AS SELECT * FROM ops.host_budget;
CREATE VIEW admin.v_rights_checks AS SELECT * FROM acq.rights_check;
CREATE VIEW admin.v_fetch_requests AS SELECT f.*,r.status AS run_status,r.result AS run_result FROM acq.fetch_request f LEFT JOIN ops.run r ON r.id=f.root_run_id;
CREATE VIEW admin.v_review_items AS SELECT i.*,d.label AS decision_label,d.decided_at FROM review.item i LEFT JOIN LATERAL(
 SELECT label,decided_at FROM review.decision d WHERE d.item_id=i.id ORDER BY decided_at DESC,id DESC LIMIT 1) d ON true;
CREATE VIEW admin.v_review_backlog AS SELECT kind,count(*) AS undecided_count,min(created_at) AS oldest_at FROM admin.v_review_items WHERE decision_label IS NULL GROUP BY kind;
CREATE VIEW admin.v_documents AS SELECT * FROM doc.document;
CREATE VIEW admin.v_pages AS SELECT * FROM doc.page;
CREATE VIEW admin.v_costs_daily AS SELECT (created_at AT TIME ZONE 'UTC')::date AS day,workspace_id,role_label,allowance,kind,
 sum(amount_micro_usd) AS amount_micro_usd,count(*) AS entries FROM ops.spend_entry GROUP BY 1,2,3,4,5;
CREATE VIEW admin.v_signal_rates AS SELECT (occurred_at AT TIME ZONE 'UTC')::date AS day,workspace_id,name,count(*) AS signal_count,
 count(DISTINCT agent_run_id) AS affected_runs FROM conv.signal GROUP BY 1,2,3;
CREATE VIEW admin.v_overview AS SELECT lane AS stage,count(*) AS run_count,count(*) FILTER(WHERE status='failed') AS failures,
 max(finished_at) FILTER(WHERE status='succeeded') AS last_success FROM ops.run GROUP BY lane;
DO $$ DECLARE f record; v record; BEGIN
 FOR f IN SELECT p.oid::regprocedure AS signature FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='agent_v' LOOP
  EXECUTE format('ALTER FUNCTION %s OWNER TO view_owner',f.signature);
  EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC',f.signature);
 END LOOP;
 FOR v IN SELECT schemaname,viewname FROM pg_views WHERE schemaname IN ('agent_v','admin') LOOP
  EXECUTE format('ALTER VIEW %I.%I OWNER TO view_owner',v.schemaname,v.viewname);
 END LOOP;
END $$;
