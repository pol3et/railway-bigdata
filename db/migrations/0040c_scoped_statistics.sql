-- SS: bounded statistics preparation; 0040b supplies scoped registration.
SET ROLE view_owner;
GRANT USAGE,CREATE ON SCHEMA agent_v TO data_owner;
GRANT EXECUTE ON FUNCTION agent_v.record_captures(jsonb) TO data_owner;
SET ROLE data_owner;

-- All callers use constant SQL below. Row sentinels precede aggregation, and
-- every fragment is checked before it can become input to the next stage.
CREATE FUNCTION serve._statistics_bound(value jsonb, row_limit integer DEFAULT 100000)
RETURNS jsonb LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF (jsonb_typeof(value)='array' AND jsonb_array_length(value)>row_limit)
 OR octet_length(value::text)>8388608 THEN
  RAISE EXCEPTION 'statistics scope exceeds bounds; narrow the request' USING ERRCODE='54000';
 END IF;
 RETURN value;
END $$;

CREATE FUNCTION serve._statistics_catalogue(at_time timestamptz, selector jsonb, routing boolean)
RETURNS jsonb LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE metrics jsonb; bindings jsonb; terms jsonb; semantics jsonb; policies jsonb; rules jsonb; result jsonb;
BEGIN
 WITH latest AS (SELECT DISTINCT ON(metric_key) * FROM catalog.metric
  WHERE recorded_at<=at_time AND (selector IS NULL OR metric_key=selector->>'metric_id')
  ORDER BY metric_key,version DESC), eligible AS (
 SELECT m.* FROM latest m JOIN catalog.column_semantics s ON s.id=m.semantics_id
 WHERE m.status='accepted' AND s.status='accepted' AND s.recorded_at<=at_time
 AND NOT EXISTS(SELECT FROM catalog.column_semantics n WHERE n.semantics_key=s.semantics_key
  AND n.recorded_at<=at_time AND n.version>s.version) ORDER BY m.id LIMIT 100001)
 SELECT serve._statistics_bound(coalesce(jsonb_agg(CASE WHEN routing THEN jsonb_build_object(
  'id',id,'metric_key',metric_key,'label',label,'status',status) ELSE to_jsonb(m) END),'[]')) INTO metrics FROM eligible m;

 WITH latest AS (SELECT DISTINCT ON(binding_key) b.* FROM catalog.metric_binding b
  JOIN jsonb_to_recordset(metrics) m(id uuid) ON m.id=b.metric_id
  WHERE recorded_at<=at_time AND NOT EXISTS(SELECT FROM catalog.metric_binding n
   WHERE n.binding_key=b.binding_key AND n.recorded_at<=at_time AND n.version>b.version)
  ORDER BY binding_key,version DESC), eligible AS (
 SELECT b.*,src.id publisher_id,src.publisher_label,src.source_key,d.publisher_code
 FROM latest b JOIN catalog.column_semantics s ON s.id=b.semantics_id
 JOIN core.dataset d ON d.id=b.dataset_id JOIN raw.source src ON src.id=d.source_id
 WHERE b.status='accepted' AND s.status='accepted' AND s.recorded_at<=at_time
 AND NOT EXISTS(SELECT FROM catalog.column_semantics n WHERE n.semantics_key=s.semantics_key
  AND n.recorded_at<=at_time AND n.version>s.version)
 AND (selector->>'frequency' IS NULL OR b.frequency=selector->>'frequency')
 AND (selector->>'publisher_id' IS NULL OR src.id=(selector->>'publisher_id')::uuid)
 ORDER BY b.id LIMIT 100001)
 SELECT serve._statistics_bound(coalesce(jsonb_agg(CASE WHEN routing THEN jsonb_build_object(
 'id',id,'binding_key',binding_key,'metric_id',metric_id,'publisher_id',publisher_id,
 'publisher_label',publisher_label,'frequency',frequency,'status',status)
 ELSE to_jsonb(b)||jsonb_build_object('conversion_scale',conversion_scale::text,'conversion_offset',conversion_offset::text) END),'[]'))
 INTO bindings FROM eligible b;

 WITH latest AS (SELECT DISTINCT ON(term_norm,language,target_kind,target_key) * FROM catalog.term
 WHERE recorded_at<=at_time AND target_kind IN ('metric','code')
 AND (selector IS NULL OR (target_kind='metric' AND target_key=selector->>'metric_id')
  OR (target_kind='code' AND selector->'geos' ? target_key))
 ORDER BY term_norm,language,target_kind,target_key,version DESC), eligible AS (
 SELECT * FROM latest WHERE status='accepted' ORDER BY id LIMIT 100001)
 SELECT serve._statistics_bound(coalesce(jsonb_agg(CASE WHEN routing THEN jsonb_build_object(
 'term',term,'target_kind',target_kind,'target_key',target_key,'is_default',is_default,'status',status)
 ELSE to_jsonb(t)||jsonb_build_object('weight',weight::text) END),'[]')) INTO terms FROM eligible t;
 result:=jsonb_build_object('metrics',metrics,'bindings',bindings,'terms',terms);
 IF routing THEN RETURN serve._statistics_bound(result); END IF;

 SELECT serve._statistics_bound(coalesce(jsonb_agg(to_jsonb(s)||jsonb_build_object('scale_to_base',s.scale_to_base::text)),'[]'))
 INTO semantics FROM (SELECT s.* FROM catalog.column_semantics s WHERE s.id IN (
 SELECT (m->>'semantics_id')::uuid FROM jsonb_array_elements(metrics) m UNION
 SELECT (b->>'semantics_id')::uuid FROM jsonb_array_elements(bindings) b) ORDER BY s.id LIMIT 100001) s;
 WITH latest AS (SELECT DISTINCT ON(policy_key) p.* FROM catalog.preference_policy p
 JOIN jsonb_to_recordset(metrics) m(id uuid) ON m.id=p.metric_id WHERE recorded_at<=at_time
 AND NOT EXISTS(SELECT FROM catalog.preference_policy n WHERE n.policy_key=p.policy_key AND n.recorded_at<=at_time AND n.version>p.version) ORDER BY policy_key,version DESC)
 SELECT serve._statistics_bound(coalesce(jsonb_agg(to_jsonb(p)||jsonb_build_object('agreement_tolerance',p.agreement_tolerance::text)),'[]'))
 INTO policies FROM (SELECT * FROM latest WHERE status='accepted' ORDER BY id LIMIT 100001) p;
 SELECT serve._statistics_bound(coalesce(jsonb_agg(to_jsonb(r)),'[]')) INTO rules FROM (
 SELECT r.* FROM catalog.preference_rule r JOIN jsonb_to_recordset(policies) p(id uuid) ON p.id=r.policy_id
 JOIN jsonb_to_recordset(bindings) b(id uuid) ON b.id=r.binding_id
 WHERE r.status='accepted' AND r.recorded_at<=at_time ORDER BY r.policy_id,r.ordinal LIMIT 100001) r;
 RETURN serve._statistics_bound(result||jsonb_build_object('semantics',semantics,'policies',policies,'rules',rules,
  'series','[]'::jsonb,'observations','[]'::jsonb,'projects','[]'::jsonb));
END $$;

CREATE FUNCTION agent_v.statistics_routing_candidates(system_asof timestamptz)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb;
BEGIN
 PERFORM serve._capability('rail_catalog_reader');
 result:=serve._statistics_catalogue(system_asof,NULL,true);
 IF serve._manifest_entries(result)>100000 THEN
  RAISE EXCEPTION 'routing vocabulary bound exceeded' USING ERRCODE='54000';
 END IF;
 RETURN result;
END $$;

-- Restrict editions AND both membership arms before expansion. Select the
-- winning occurrence before presence filtering, including partial captures.
CREATE FUNCTION serve._statistics_memberships(series_ids uuid[], source_asof timestamptz, system_asof timestamptz)
RETURNS TABLE(reading_id uuid,series_id uuid,period_key text,observation_id uuid,state text,evidence_id uuid,fetch_id uuid)
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 WITH scoped_series AS (
 SELECT s.id,s.dataset_id FROM unnest(series_ids) x(id) JOIN stats.series s ON s.id=x.id
 ), eligible AS (
 SELECT rd.id,rd.published_at,e.dataset_id,e.scope,e.completeness,oc.*
 FROM core.edition e JOIN core.reading rd ON rd.edition_id=e.id
 AND rd.role='primary' AND rd.status='published' AND rd.published_at<=system_asof
 AND NOT EXISTS(SELECT FROM core.reading newer WHERE newer.edition_id=rd.edition_id
  AND newer.processor_key=rd.processor_key AND newer.role='primary' AND newer.status='published'
  AND newer.published_at<=system_asof AND (newer.published_at,newer.id)>(rd.published_at,rd.id))
 CROSS JOIN LATERAL (
 SELECT f.id fetch_id,core.source_time(CASE WHEN f.id=e.first_fetch_id AND e.captured_basis<>'captured'
  THEN e.captured_at ELSE f.captured_at END,e.publisher_released_at,'captured') source_time,f.captured_at
 FROM core.edition_capture ec JOIN raw.fetch f ON f.id=ec.fetch_id
 WHERE ec.edition_id=e.id AND f.captured_at<=system_asof
 UNION ALL SELECT NULL,e.captured_at,e.captured_at WHERE e.first_fetch_id IS NULL
 ) oc
 WHERE e.dataset_id IN (SELECT dataset_id FROM scoped_series) AND oc.source_time<=source_asof
 ), candidates AS (
 SELECT e.id,e.published_at,e.source_time,e.captured_at,e.fetch_id,m.series_id,m.period_key,m.observation_id,m.state,m.evidence_id
 FROM scoped_series s JOIN stats.edition_observation m ON m.series_id=s.id JOIN eligible e ON e.id=m.reading_id
 UNION ALL
 SELECT e.id,e.published_at,e.source_time,e.captured_at,e.fetch_id,s.id,p,NULL,'absent',NULL
 FROM scoped_series s JOIN eligible e ON e.dataset_id=s.dataset_id AND e.scope->'series_ids' @> jsonb_build_array(s.id)
 CROSS JOIN LATERAL jsonb_array_elements_text(e.scope->'period_keys') p
 WHERE e.completeness='complete_scoped' AND NOT EXISTS(SELECT FROM stats.edition_observation m
  WHERE m.reading_id=e.id AND m.series_id=s.id AND m.period_key=p)
 ) SELECT DISTINCT ON(c.series_id,c.period_key) c.id,c.series_id,c.period_key,c.observation_id,c.state,c.evidence_id,c.fetch_id
 FROM candidates c ORDER BY c.series_id,c.period_key,c.source_time DESC,c.captured_at DESC,c.fetch_id DESC NULLS LAST,c.published_at DESC,c.id DESC
$$;

CREATE FUNCTION agent_v.statistics_snapshot_candidates(c jsonb, selector jsonb)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE cat jsonb; series jsonb; observations jsonb; caps jsonb; details jsonb; manifest jsonb; identities jsonb;
 series_ids uuid[]; result jsonb; key text; value jsonb;
BEGIN
 PERFORM serve._capability('rail_catalog_reader');
 PERFORM serve._capability('rail_stats_reader');
 PERFORM serve._capability('rail_record_reader');
 PERFORM serve._context(c);
 PERFORM serve._keys(selector,ARRAY['metric_id','geos','period_from','period_to','frequency','publisher_id'],
  ARRAY['metric_id','geos']);
 IF NOT selector ?& ARRAY['metric_id','geos','period_from','period_to','frequency','publisher_id']
 OR jsonb_typeof(selector->'metric_id') IS DISTINCT FROM 'string'
 OR jsonb_typeof(selector->'geos') IS DISTINCT FROM 'array'
 OR jsonb_array_length(selector->'geos') NOT BETWEEN 1 AND 30
 OR EXISTS(SELECT FROM jsonb_array_elements(selector->'geos') x WHERE jsonb_typeof(x)<>'string')
 OR EXISTS(SELECT FROM jsonb_array_elements(selector->'geos') x GROUP BY x HAVING count(*)>1)
 OR (selector->>'frequency' IS NOT NULL AND selector->>'frequency' NOT IN ('A','Q','M'))
 OR ((selector->>'period_from' IS NULL)<>(selector->>'period_to' IS NULL)) THEN
  RAISE EXCEPTION 'invalid statistics selector' USING ERRCODE='22023';
 END IF;
 FOR key,value IN SELECT e.key,e.value FROM jsonb_each(selector) e WHERE e.key IN ('period_from','period_to','frequency','publisher_id') LOOP
  IF jsonb_typeof(value) NOT IN ('string','null') THEN
   RAISE EXCEPTION 'invalid selector field type' USING ERRCODE='22023';
  END IF;
 END LOOP;
 IF selector->>'period_from' IS NOT NULL THEN
  PERFORM stats.period_range(selector->>'period_from'); PERFORM stats.period_range(selector->>'period_to');
  IF selector->>'period_from'>selector->>'period_to' THEN RAISE EXCEPTION 'invalid statistics periods' USING ERRCODE='22023'; END IF;
 END IF;
 cat:=serve._statistics_catalogue((c->>'system_asof')::timestamptz,selector,false);
 IF jsonb_array_length(cat->'metrics')<>1 OR EXISTS(
  SELECT geo FROM jsonb_array_elements_text(selector->'geos') geo WHERE NOT EXISTS(
   SELECT FROM jsonb_array_elements(cat->'terms') t WHERE t->>'target_kind'='code' AND t->>'target_key'=geo)) THEN
  RAISE EXCEPTION 'statistics selector outside accepted catalogue' USING ERRCODE='42501';
 END IF;
 SELECT serve._statistics_bound(coalesce(jsonb_agg(to_jsonb(s)||jsonb_build_object('unit_multiplier',s.unit_multiplier::text)),'[]'))
 INTO series FROM (SELECT DISTINCT s.* FROM jsonb_to_recordset(cat->'bindings')
 b(dataset_id uuid,native_filter jsonb,frequency text) JOIN stats.series s
 ON s.dataset_id=b.dataset_id AND s.dimensions @> b.native_filter AND s.frequency=b.frequency
 WHERE s.created_at<=(c->>'system_asof')::timestamptz ORDER BY s.id LIMIT 100001) s;
 SELECT coalesce(array_agg((s->>'id')::uuid),'{}') INTO series_ids FROM jsonb_array_elements(series) s;
 -- Requested-country history preserves the catalogue's ranking. Other places
 -- contribute only deterministic endpoint and per-flag witnesses for metadata.
 WITH memberships AS MATERIALIZED (
 SELECT * FROM serve._statistics_memberships(series_ids,(c->>'source_asof')::timestamptz,(c->>'system_asof')::timestamptz)
 WHERE state='present' AND EXISTS(SELECT FROM core.reading rd WHERE rd.id=reading_id AND rd.input_manifest_sha IS NOT NULL)
 ), bound AS (
 SELECT b.id binding_id,s.id series_id,selector->'geos' ? (s.dimensions->>(b.dimension_map->>'geo')) requested
 FROM jsonb_to_recordset(cat->'bindings') b(id uuid,dataset_id uuid,native_filter jsonb,frequency text,dimension_map jsonb)
 JOIN stats.series s ON s.id=ANY(series_ids) AND s.dataset_id=b.dataset_id AND s.dimensions @> b.native_filter AND s.frequency=b.frequency
 ), witnesses AS (
 (SELECT DISTINCT ON(b.binding_id) m.series_id,m.period_key FROM memberships m JOIN bound b USING(series_id)
 ORDER BY b.binding_id,m.period_key,m.series_id)
 UNION
 (SELECT DISTINCT ON(b.binding_id) m.series_id,m.period_key FROM memberships m JOIN bound b USING(series_id)
 ORDER BY b.binding_id,m.period_key DESC,m.series_id)
 UNION
 (SELECT DISTINCT ON(b.binding_id,flag) m.series_id,m.period_key FROM memberships m JOIN bound b USING(series_id)
 JOIN stats.observation o ON o.id=m.observation_id CROSS JOIN LATERAL unnest(o.flags) flag
 ORDER BY b.binding_id,flag,m.period_key,m.series_id)
 ), selected AS (
 SELECT m.* FROM memberships m WHERE EXISTS(SELECT FROM bound b WHERE b.series_id=m.series_id AND b.requested)
 OR EXISTS(SELECT FROM witnesses w WHERE w.series_id=m.series_id AND w.period_key=m.period_key)
 ORDER BY m.series_id,m.period_key LIMIT 50001
 ), rows AS (
 SELECT m.series_id,m.period_key,'present'::text state,m.observation_id record_id,o.value_num::text value_num,o.value_raw,
 o.value_status,o.cell_flags,o.missing_reason,o.flags,e.captured_at known_from,e.captured_basis known_from_basis,
 m.evidence_id,m.reading_id,m.fetch_id FROM selected m JOIN stats.observation o ON o.id=m.observation_id
 JOIN core.reading rd ON rd.id=m.reading_id JOIN core.edition e ON e.id=rd.edition_id
 ) SELECT serve._statistics_bound(coalesce(jsonb_agg(to_jsonb(r) ORDER BY r.series_id,r.period_key),'[]'),50000) INTO observations FROM rows r;
 SELECT coalesce(jsonb_agg(jsonb_build_object('record_id',o->'record_id','reading_id',o->'reading_id','fetch_id',o->'fetch_id')),'[]')
 INTO caps FROM jsonb_array_elements(observations) o;
 details:=agent_v.record_captures(caps);
 PERFORM serve._statistics_bound(details,50000);
 cat:=cat||jsonb_build_object('series',series,'observations',(SELECT coalesce(jsonb_agg(jsonb_build_object(
 'series_id',o->'series_id','period_key',o->'period_key','has_value',o->>'value_num' IS NOT NULL,
 'missing_reason',o->'missing_reason','flags',o->'flags','cell_flags',o->'cell_flags','record_id',o->'record_id','evidence_id',o->'evidence_id')),'[]')
 FROM jsonb_array_elements(observations) o));
 identities:='{}';
 FOREACH key IN ARRAY ARRAY['metrics','bindings','semantics','policies','terms','series'] LOOP
  SELECT coalesce(jsonb_agg(x->'id'),'[]') INTO value FROM jsonb_array_elements(cat->key) x;
  identities:=identities||jsonb_build_object(key,value);
 END LOOP;
 identities:=identities||jsonb_build_object('rules',(SELECT coalesce(jsonb_agg(jsonb_build_object('policy_id',r->'policy_id','ordinal',r->'ordinal')),'[]') FROM jsonb_array_elements(cat->'rules') r));
 manifest:=jsonb_build_object('version',2,'source_asof',c->'source_asof','system_asof',c->'system_asof','catalogue',identities,
 'readings',(SELECT coalesce(jsonb_agg(DISTINCT o->'reading_id'),'[]') FROM jsonb_array_elements(observations) o),
 'captures',caps,'decisions','[]'::jsonb,'selected_results','[]'::jsonb,
 'representations',jsonb_build_object('records',(SELECT coalesce(jsonb_agg(DISTINCT o->'record_id'),'[]') FROM jsonb_array_elements(observations) o),
 'evidence',(SELECT coalesce(jsonb_agg(DISTINCT o->'evidence_id'),'[]') FROM jsonb_array_elements(observations) o),
 'documents','[]'::jsonb,'passages','[]'::jsonb,'pages','[]'::jsonb,'tables','[]'::jsonb,'cells','[]'::jsonb,
 'chunks','[]'::jsonb,'chunk_passages','[]'::jsonb,'embeddings','[]'::jsonb,
 'document_manifests','[]'::jsonb,'input_manifests',(
 SELECT coalesce(jsonb_agg(DISTINCT rd.input_manifest_sha),'[]') FROM
 (SELECT DISTINCT (o->>'reading_id')::uuid id FROM jsonb_array_elements(observations) o) ids
 JOIN core.reading rd ON rd.id=ids.id)));
 IF serve._manifest_entries(manifest)>100000 THEN RAISE EXCEPTION 'statistics identity bound exceeded' USING ERRCODE='54000'; END IF;
 result:=jsonb_build_object('manifest',manifest,'catalogue',cat,'observations',observations,'captures',details);
 RETURN serve._statistics_bound(result);
END $$;
REVOKE ALL ON FUNCTION serve._statistics_bound(jsonb,integer),serve._statistics_catalogue(timestamptz,jsonb,boolean),
 serve._statistics_memberships(uuid[],timestamptz,timestamptz),agent_v.statistics_routing_candidates(timestamptz),
 agent_v.statistics_snapshot_candidates(jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_v.statistics_routing_candidates(timestamptz) TO rail_catalog_reader;
GRANT EXECUTE ON FUNCTION agent_v.statistics_snapshot_candidates(jsonb,jsonb) TO rail_stats_reader;
RESET ROLE;
SET ROLE view_owner;
REVOKE CREATE ON SCHEMA agent_v FROM data_owner;
RESET ROLE;
