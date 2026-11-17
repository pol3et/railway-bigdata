-- AP: bounded availability and exact cell reads for typed Asks.
SET ROLE view_owner;
GRANT USAGE,CREATE ON SCHEMA agent_v TO data_owner;
SET ROLE data_owner;

CREATE FUNCTION serve._ask_catalogue_one(c jsonb, selector jsonb)
RETURNS jsonb LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE cat jsonb; series jsonb; observations jsonb; series_ids uuid[]; key text; value jsonb;
BEGIN
 IF selector IS NOT NULL THEN
  PERFORM serve._keys(selector,ARRAY['metric_id','geos','period_from','period_to','frequency','publisher_id'],
   ARRAY['metric_id','geos']);
  IF NOT selector ?& ARRAY['metric_id','geos','period_from','period_to','frequency','publisher_id']
   OR jsonb_typeof(selector->'metric_id') IS DISTINCT FROM 'string'
   OR jsonb_typeof(selector->'geos') IS DISTINCT FROM 'array' THEN
   RAISE EXCEPTION 'invalid Ask selector' USING ERRCODE='22023';
  END IF;
  IF jsonb_array_length(selector->'geos')>40 THEN
   RAISE EXCEPTION 'Ask country bound exceeded' USING ERRCODE='54000';
  END IF;
  IF jsonb_array_length(selector->'geos')<1
   OR EXISTS(SELECT FROM jsonb_array_elements(selector->'geos') x WHERE jsonb_typeof(x)<>'string')
   OR EXISTS(SELECT FROM jsonb_array_elements(selector->'geos') x GROUP BY x HAVING count(*)>1)
   OR (selector->>'frequency' IS NOT NULL AND selector->>'frequency' NOT IN ('A','Q','M'))
   OR ((selector->>'period_from' IS NULL)<>(selector->>'period_to' IS NULL)) THEN
   RAISE EXCEPTION 'invalid Ask selector' USING ERRCODE='22023';
  END IF;
  FOR key,value IN SELECT e.key,e.value FROM jsonb_each(selector) e
   WHERE e.key IN ('period_from','period_to','frequency','publisher_id') LOOP
   IF jsonb_typeof(value) NOT IN ('string','null') THEN
    RAISE EXCEPTION 'invalid Ask selector type' USING ERRCODE='22023';
   END IF;
  END LOOP;
  IF selector->>'period_from' IS NOT NULL THEN
   PERFORM stats.period_range(selector->>'period_from');
   PERFORM stats.period_range(selector->>'period_to');
   IF selector->>'period_from'>selector->>'period_to' THEN
    RAISE EXCEPTION 'invalid Ask periods' USING ERRCODE='22023';
   END IF;
  END IF;
 END IF;
 cat:=serve._statistics_catalogue((c->>'system_asof')::timestamptz,selector,false);
 SELECT serve._statistics_bound(coalesce(jsonb_agg(to_jsonb(s)||jsonb_build_object('unit_multiplier',s.unit_multiplier::text)),'[]'))
 INTO series FROM (SELECT DISTINCT s.* FROM jsonb_to_recordset(cat->'bindings')
  b(dataset_id uuid,native_filter jsonb,frequency text) JOIN stats.series s
  ON s.dataset_id=b.dataset_id AND s.dimensions @> b.native_filter AND s.frequency=b.frequency
  WHERE s.created_at<=(c->>'system_asof')::timestamptz ORDER BY s.id LIMIT 100001) s;
 cat:=cat||jsonb_build_object('series',series);
 -- Empty selector list is a bounded routing card, with no observation scan.
 IF selector IS NULL THEN RETURN serve._statistics_bound(cat); END IF;
 SELECT coalesce(array_agg((s->>'id')::uuid),'{}') INTO series_ids FROM jsonb_array_elements(series) s;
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
  SELECT m.series_id,m.period_key,o.value_num IS NOT NULL has_value,o.missing_reason,o.flags,o.cell_flags,
   m.observation_id record_id,m.evidence_id
  FROM selected m JOIN stats.observation o ON o.id=m.observation_id
 ) SELECT serve._statistics_bound(coalesce(jsonb_agg(to_jsonb(r) ORDER BY r.series_id,r.period_key),'[]'),50000)
 INTO observations FROM rows r;
 RETURN serve._statistics_bound(cat||jsonb_build_object('observations',observations));
END $$;

CREATE FUNCTION agent_v.ask_catalogue(c jsonb, selectors jsonb)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb; fragment jsonb; selector jsonb; key text; value jsonb;
BEGIN
 PERFORM serve._capability('rail_catalog_reader');
 PERFORM serve._capability('rail_stats_reader');
 PERFORM serve._capability('rail_record_reader');
 PERFORM serve._context(c);
 IF jsonb_typeof(selectors) IS DISTINCT FROM 'array' THEN
  RAISE EXCEPTION 'Ask selectors must be an array' USING ERRCODE='22023';
 END IF;
 PERFORM serve._statistics_bound(selectors,40);
 IF (SELECT count(DISTINCT geo) FROM jsonb_array_elements(selectors) s
     CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(s->'geos')='array'
       THEN s->'geos' ELSE '[]'::jsonb END) geo)>40 THEN
  RAISE EXCEPTION 'Ask country bound exceeded' USING ERRCODE='54000';
 END IF;
 IF jsonb_array_length(selectors)=0 THEN
  result:=serve._ask_catalogue_one(c,NULL);
 ELSE
  result:='{}';
  FOR selector IN SELECT * FROM jsonb_array_elements(selectors) LOOP
   fragment:=serve._ask_catalogue_one(c,selector);
   FOR key IN SELECT jsonb_object_keys(fragment) LOOP
    SELECT coalesce(jsonb_agg(x ORDER BY x),'[]') INTO value FROM (
     SELECT DISTINCT x FROM jsonb_array_elements(coalesce(result->key,'[]')||(fragment->key)) x
    ) unique_rows;
    PERFORM serve._statistics_bound(value,CASE WHEN key='observations' THEN 50000 ELSE 100000 END);
    result:=result||jsonb_build_object(key,value);
   END LOOP;
  END LOOP;
 END IF;
 IF serve._manifest_entries(result)>100000 THEN
  RAISE EXCEPTION 'Ask metadata identity bound exceeded' USING ERRCODE='54000';
 END IF;
 RETURN serve._statistics_bound(result);
END $$;

CREATE FUNCTION agent_v.ask_cells(c jsonb, cells jsonb)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE cell jsonb; observations jsonb; captures jsonb; refs jsonb; series_ids uuid[];
BEGIN
 PERFORM serve._capability('rail_catalog_reader');
 PERFORM serve._capability('rail_stats_reader');
 PERFORM serve._capability('rail_record_reader');
 PERFORM serve._context(c);
 IF jsonb_typeof(cells) IS DISTINCT FROM 'array' THEN
  RAISE EXCEPTION 'Ask cells must be an array' USING ERRCODE='22023';
 END IF;
 PERFORM serve._statistics_bound(cells,50000);
 IF (SELECT count(DISTINCT x->>'geo') FROM jsonb_array_elements(cells) x)>40 THEN
  RAISE EXCEPTION 'Ask country bound exceeded' USING ERRCODE='54000';
 END IF;
 IF EXISTS(SELECT FROM jsonb_array_elements(cells) x GROUP BY x HAVING count(*)>1) THEN
  RAISE EXCEPTION 'duplicate Ask cell' USING ERRCODE='22023';
 END IF;
 FOR cell IN SELECT * FROM jsonb_array_elements(cells) LOOP
  PERFORM serve._keys(cell,ARRAY['binding_version_id','series_id','geo','period'],
   ARRAY['binding_version_id','series_id','geo','period']);
  IF EXISTS(SELECT FROM jsonb_each(cell) x WHERE jsonb_typeof(x.value)<>'string') THEN
   RAISE EXCEPTION 'invalid Ask cell type' USING ERRCODE='22023';
  END IF;
  PERFORM stats.period_range(cell->>'period');
 END LOOP;
 -- Check binding version, metric/semantics acceptance, native series and grain.
 IF EXISTS(
  SELECT FROM jsonb_to_recordset(cells) x(binding_version_id uuid,series_id uuid,geo text,period text)
  LEFT JOIN catalog.metric_binding b ON b.id=x.binding_version_id AND b.status='accepted'
   AND b.recorded_at<=(c->>'system_asof')::timestamptz
  LEFT JOIN catalog.metric m ON m.id=b.metric_id AND m.status='accepted' AND m.recorded_at<=(c->>'system_asof')::timestamptz
  LEFT JOIN catalog.column_semantics sem ON sem.id=b.semantics_id AND sem.status='accepted'
   AND sem.recorded_at<=(c->>'system_asof')::timestamptz
  LEFT JOIN stats.series s ON s.id=x.series_id AND s.dataset_id=b.dataset_id AND s.dimensions @> b.native_filter
   AND s.frequency=b.frequency AND s.dimensions->>(b.dimension_map->>'geo')=x.geo
   AND s.created_at<=(c->>'system_asof')::timestamptz
  WHERE b.id IS NULL OR m.id IS NULL OR sem.id IS NULL OR s.id IS NULL
   OR (s.frequency='A' AND length(x.period)<>4) OR (s.frequency='Q' AND position('-Q' IN x.period)<>5)
   OR (s.frequency='M' AND (length(x.period)<>7 OR position('-Q' IN x.period)>0))
   OR EXISTS(SELECT FROM catalog.metric_binding n WHERE n.binding_key=b.binding_key AND n.version>b.version AND n.recorded_at<=(c->>'system_asof')::timestamptz)
   OR EXISTS(SELECT FROM catalog.metric n WHERE n.metric_key=m.metric_key AND n.version>m.version AND n.recorded_at<=(c->>'system_asof')::timestamptz)
   OR EXISTS(SELECT FROM catalog.column_semantics n WHERE n.semantics_key=sem.semantics_key AND n.version>sem.version AND n.recorded_at<=(c->>'system_asof')::timestamptz)
 ) THEN RAISE EXCEPTION 'Ask cell outside accepted scope' USING ERRCODE='42501'; END IF;
 SELECT coalesce(array_agg(DISTINCT (x->>'series_id')::uuid),'{}') INTO series_ids FROM jsonb_array_elements(cells) x;
 WITH selected AS (
  SELECT m.* FROM serve._statistics_memberships(series_ids,(c->>'source_asof')::timestamptz,(c->>'system_asof')::timestamptz) m
  WHERE m.state='present' AND EXISTS(SELECT FROM jsonb_to_recordset(cells) x(series_id uuid,period text)
   WHERE x.series_id=m.series_id AND x.period=m.period_key)
 ), rows AS (
  SELECT m.series_id,m.period_key,'present'::text state,m.observation_id record_id,o.value_num::text value_num,o.value_raw,
   o.value_status,o.cell_flags,o.missing_reason,o.flags,e.captured_at known_from,e.captured_basis known_from_basis,
   m.evidence_id,m.reading_id,m.fetch_id,rd.input_manifest_sha
  FROM selected m JOIN stats.observation o ON o.id=m.observation_id
  JOIN core.reading rd ON rd.id=m.reading_id AND rd.input_manifest_sha IS NOT NULL JOIN core.edition e ON e.id=rd.edition_id
 ) SELECT serve._statistics_bound(coalesce(jsonb_agg(to_jsonb(r) ORDER BY r.series_id,r.period_key),'[]'),50000) INTO observations FROM rows r;
 SELECT coalesce(jsonb_agg(jsonb_build_object('record_id',o->'record_id','reading_id',o->'reading_id','fetch_id',o->'fetch_id')),'[]')
 INTO refs FROM jsonb_array_elements(observations) o;
 captures:=agent_v.record_captures(refs);
 IF jsonb_array_length(captures)<>jsonb_array_length(observations) THEN
  RAISE EXCEPTION 'Ask cells lack capture provenance' USING ERRCODE='42501';
 END IF;
 RETURN serve._statistics_bound(jsonb_build_object('observations',observations,'captures',captures));
END $$;
REVOKE ALL ON FUNCTION serve._ask_catalogue_one(jsonb,jsonb),agent_v.ask_catalogue(jsonb,jsonb),agent_v.ask_cells(jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_v.ask_catalogue(jsonb,jsonb),agent_v.ask_cells(jsonb,jsonb) TO rail_stats_reader;
RESET ROLE;
SET ROLE view_owner;
REVOKE CREATE ON SCHEMA agent_v FROM data_owner;
RESET ROLE;
