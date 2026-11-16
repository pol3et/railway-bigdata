-- EP / K11: project numeric eligibility on the pinned base identities, including superseded saved IDs.
SET ROLE view_owner;
CREATE OR REPLACE FUNCTION agent_v.manifest_rows(c jsonb,sha text,family text,ids uuid[]) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE b jsonb; reps jsonb; result jsonb;
BEGIN
 IF family NOT IN ('records','passages','chunks','tables','cells','evidence') THEN
  RAISE EXCEPTION 'unknown manifest row family' USING ERRCODE='22023';
 END IF;
 IF family='records' THEN PERFORM serve._capability('rail_record_reader');
 ELSIF family='evidence' THEN
  IF NOT pg_has_role(core._actor(),'rail_record_reader','USAGE') THEN PERFORM serve._capability('rail_document_reader'); END IF;
 ELSE PERFORM serve._capability('rail_document_reader'); END IF;
 b:=serve._manifest(c,sha); reps:=b->'representations';
 IF ids IS NULL OR cardinality(ids)>256 OR array_position(ids,NULL) IS NOT NULL THEN
  RAISE EXCEPTION 'manifest read limit exceeded' USING ERRCODE='22023';
 END IF;
 IF family='records' THEN
  SELECT coalesce(jsonb_agg(to_jsonb(r)||jsonb_build_object('data',
   CASE r.kind WHEN 'money_flow' THEN to_jsonb(m)||jsonb_build_object('amount',m.amount::text,'label',
    CASE WHEN m.kind='contribution_reported' THEN 'EU contribution as reported; finality unknown' ELSE m.kind END)
   WHEN 'statement' THEN to_jsonb(s) WHEN 'claim' THEN to_jsonb(cl) WHEN 'assertion' THEN to_jsonb(a)
   WHEN 'project' THEN to_jsonb(p) WHEN 'entity' THEN to_jsonb(en) WHEN 'funding_record' THEN to_jsonb(fr)
   WHEN 'contract' THEN to_jsonb(ct) WHEN 'organisation' THEN to_jsonb(org)
   WHEN 'entity_name' THEN to_jsonb(n) WHEN 'entity_identifier' THEN to_jsonb(i) WHEN 'party_role' THEN to_jsonb(pr)
   WHEN 'observation' THEN to_jsonb(o)||jsonb_build_object('value_num',o.value_num::text) ELSE NULL END) ORDER BY r.id),'[]') INTO result
  FROM core.record r LEFT JOIN fact.money_flow m ON m.id=r.id LEFT JOIN fact.statement s ON s.id=r.id
   LEFT JOIN fact.claim cl ON cl.id=r.id LEFT JOIN fact.assertion a ON a.id=r.id LEFT JOIN entity.project p ON p.id=r.id
   LEFT JOIN entity.entity en ON en.id=r.id LEFT JOIN entity.funding_record fr ON fr.id=r.id
   LEFT JOIN entity.contract ct ON ct.id=r.id LEFT JOIN entity.organisation org ON org.id=r.id
   LEFT JOIN entity.entity_name n ON n.id=r.id LEFT JOIN entity.entity_identifier i ON i.id=r.id
   LEFT JOIN entity.party_role pr ON pr.id=r.id LEFT JOIN stats.observation o ON o.id=r.id
  WHERE r.id=ANY(ids) AND reps->'records' @> jsonb_build_array(r.id);
 ELSIF family='passages' THEN
  SELECT coalesce(jsonb_agg(to_jsonb(p)||jsonb_build_object('width_pt',pg.width_pt,'height_pt',pg.height_pt,
    'page_status',pg.status,'title',d.title,'issuer_label',d.issuer_label,'issued_date',lower(d.issued_period),
    'selector',e.selector,'document_display',d.display,'document_retention',d.retention,'source_state',s.state) ORDER BY p.id),'[]') INTO result
  FROM doc.passage p JOIN doc.document d ON d.id=p.document_id AND reps->'documents' @> jsonb_build_array(d.id)
   JOIN raw.evidence e ON e.id=p.evidence_id AND reps->'evidence' @> jsonb_build_array(e.id)
   JOIN admin.v_storage s ON s.sha256=d.artifact_sha
   LEFT JOIN doc.page pg ON pg.reading_id=p.reading_id AND pg.page_no=p.page_no
    AND reps->'pages' @> jsonb_build_array(jsonb_build_object('reading_id',pg.reading_id,'page_no',pg.page_no))
  WHERE p.id=ANY(ids) AND reps->'passages' @> jsonb_build_array(p.id)
   AND p.display<>'link_only' AND p.retention<>'metadata_only' AND p.strength<>'generated'
   AND d.display<>'link_only' AND d.retention<>'metadata_only' AND s.state='present';
 ELSIF family='chunks' THEN
  SELECT coalesce(jsonb_agg((to_jsonb(ch)-'lex')||jsonb_build_object('passages',(
   SELECT coalesce(jsonb_agg(to_jsonb(cp) ORDER BY cp.ordinal),'[]') FROM doc.chunk_passage cp
   WHERE cp.chunk_id=ch.id AND reps->'chunk_passages' @> jsonb_build_array(jsonb_build_object('chunk_id',cp.chunk_id,'passage_id',cp.passage_id))
   AND reps->'passages' @> jsonb_build_array(cp.passage_id))) ORDER BY ch.id),'[]') INTO result
  FROM doc.chunk ch JOIN doc.document d ON d.id=ch.document_id
  WHERE ch.id=ANY(ids) AND reps->'chunks' @> jsonb_build_array(ch.id) AND reps->'documents' @> jsonb_build_array(d.id)
   AND d.display<>'link_only' AND d.retention<>'metadata_only';
 ELSIF family='tables' THEN
  SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY t.id),'[]') INTO result FROM doc.doc_table t
  WHERE t.id=ANY(ids) AND reps->'tables' @> jsonb_build_array(t.id)
  AND EXISTS(SELECT FROM doc.passage p JOIN doc.document d ON d.id=p.document_id JOIN admin.v_storage s ON s.sha256=d.artifact_sha WHERE p.id=t.passage_id AND p.display<>'link_only' AND p.retention<>'metadata_only' AND p.strength<>'generated' AND d.display<>'link_only' AND d.retention<>'metadata_only' AND s.state='present');
 ELSIF family='cells' THEN
  -- ids are table IDs; each returned composite cell key must also be pinned.
  SELECT coalesce(jsonb_agg(to_jsonb(cell)||jsonb_build_object('value_num',cell.value_num::text,'strength',
    CASE WHEN cell.strength IN ('native_verified','text_layer_verified') AND NOT doc.numeric_eligible(
      cell.value_num,cell.strength,np.status,cell.flags,nt.checks @> '{"items":[{"code":"numeric_quality_v1","status":"pass"}]}')
    THEN 'text_layer_unchecked' ELSE cell.strength END) ORDER BY cell.table_id,cell.r,cell.c),'[]') INTO result
  FROM doc.table_cell cell JOIN doc.doc_table nt ON nt.id=cell.table_id
   LEFT JOIN doc.page np ON np.reading_id=nt.reading_id AND np.page_no=cell.page_no
  WHERE cell.table_id=ANY(ids)
   AND reps->'cells' @> jsonb_build_array(jsonb_build_object('table_id',cell.table_id,'r',cell.r,'c',cell.c))
   AND EXISTS(SELECT FROM jsonb_array_elements(agent_v.manifest_rows(manifest_rows.c,sha,'tables',ARRAY[cell.table_id])));
 ELSE
  SELECT coalesce(jsonb_agg(to_jsonb(e)||jsonb_build_object('strength',
   CASE WHEN e.selector_type='table_cell' AND e.strength IN ('native_verified','text_layer_verified')
    AND NOT EXISTS(
     SELECT FROM doc.table_cell ec JOIN doc.doc_table et ON et.id=ec.table_id
      JOIN doc.document ed ON ed.id=et.document_id JOIN doc.passage anchor ON anchor.id=et.passage_id
      JOIN admin.v_storage es ON es.sha256=ed.artifact_sha
      LEFT JOIN doc.page ep ON ep.reading_id=et.reading_id AND ep.page_no=ec.page_no
     WHERE ec.evidence_id=e.id AND reps->'tables' @> jsonb_build_array(ec.table_id)
      AND reps->'cells' @> jsonb_build_array(jsonb_build_object('table_id',ec.table_id,'r',ec.r,'c',ec.c))
      AND anchor.display<>'link_only' AND anchor.retention<>'metadata_only' AND anchor.strength<>'generated'
      AND ed.display<>'link_only' AND ed.retention<>'metadata_only' AND es.state='present'
      AND doc.numeric_eligible(ec.value_num,ec.strength,ep.status,ec.flags,
       et.checks @> '{"items":[{"code":"numeric_quality_v1","status":"pass"}]}'))
   THEN 'text_layer_unchecked' ELSE e.strength END) ORDER BY e.id),'[]') INTO result FROM raw.evidence e
  WHERE e.id=ANY(ids) AND reps->'evidence' @> jsonb_build_array(e.id)
   AND e.display<>'link_only' AND e.retention<>'metadata_only';
 END IF;
 RETURN result;
END $$;
RESET ROLE;
