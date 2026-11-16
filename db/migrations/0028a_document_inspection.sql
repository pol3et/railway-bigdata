-- DV: saved, cited document targets only. The integrator appends this migration.
SET LOCAL ROLE data_owner;
CREATE FUNCTION conv.stream_document_target(c jsonb,target jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE rc conv.run_control; dr serve.derived_result; mf serve.derived_result;
 m serve.evidence_manifest; w jsonb; p doc.passage; d doc.document; ev raw.evidence;
 pg doc.page; ed core.edition; rd core.reading; a raw.artifact; src raw.source;
 lo integer; hi integer; rid uuid; pid uuid; eid uuid; txt text; url text;
 cited boolean; view jsonb; resolved jsonb; artifacts jsonb; locator jsonb; policy text;
BEGIN
 PERFORM serve._keys(target,ARRAY['run_id','evidence_id','passage_id','read_handle','start','end'],
   ARRAY['run_id','evidence_id','passage_id','read_handle','start','end']);
 IF jsonb_typeof(target->'start')<>'number' OR jsonb_typeof(target->'end')<>'number'
   OR target->>'start' !~ '^(0|[1-9][0-9]{0,9})$' OR target->>'end' !~ '^[1-9][0-9]{0,9}$'
   OR target->>'read_handle' !~ '^h_[0-9a-f]{32}$' THEN
  RAISE EXCEPTION 'invalid document target' USING ERRCODE='22023';
 END IF;
 rid:=(target->>'run_id')::uuid;pid:=(target->>'passage_id')::uuid;eid:=(target->>'evidence_id')::uuid;
 lo:=(target->>'start')::integer;hi:=(target->>'end')::integer;
 IF rid::text<>target->>'run_id' OR pid::text<>target->>'passage_id' OR eid::text<>target->>'evidence_id'
  OR lo<0 OR hi<=lo OR hi-lo>1500 THEN RAISE EXCEPTION 'invalid document target' USING ERRCODE='22023'; END IF;
 SELECT * INTO rc FROM conv.run_control WHERE run_id=rid;
 PERFORM conv._stream_scope(c,rc.conversation_id);
 SELECT * INTO dr FROM serve.derived_result WHERE handle=target->>'read_handle'
   AND workspace_id=rc.workspace_id AND conversation_id=rc.conversation_id AND agent_run_id=rid
   AND kind='passage_window' AND status='success' AND row_count=1 AND revoked_at IS NULL;
 SELECT * INTO m FROM serve.evidence_manifest WHERE workspace_id=rc.workspace_id AND conversation_id=rc.conversation_id
   AND agent_run_id=rid AND task_id=(rc.context->>'task_id')::uuid AND sha=dr.evidence_manifest_sha;
 SELECT * INTO mf FROM serve.derived_result WHERE handle=dr.render_tables->>'manifest_handle'
   AND workspace_id=rc.workspace_id AND conversation_id=rc.conversation_id AND agent_run_id=rid
   AND evidence_manifest_sha=m.sha AND render_tables->'manifest'=m.body
   AND kind='search_hits' AND status='success' AND revoked_at IS NULL;
 IF dr.id IS NULL OR m.sha IS NULL OR mf.id IS NULL OR dr.render_tables->>'task_id' IS DISTINCT FROM m.task_id::text
   OR dr.render_tables->>'evidence_manifest_sha' IS DISTINCT FROM m.sha OR jsonb_typeof(dr.output) IS DISTINCT FROM 'array'
   OR jsonb_array_length(dr.output)<>1 THEN
  RAISE EXCEPTION 'document unavailable' USING ERRCODE='42501';
 END IF;
 w:=dr.output->0;
 IF w->>'passage_id'<>pid::text OR w->>'evidence_id'<>eid::text OR lo<(w->>'start')::integer OR hi>(w->>'end')::integer
   OR NOT coalesce(m.body->'representations'->'passages' @> jsonb_build_array(pid),false)
   OR NOT coalesce(m.body->'representations'->'evidence' @> jsonb_build_array(eid),false) THEN
  RAISE EXCEPTION 'document unavailable' USING ERRCODE='42501';
 END IF;
 SELECT * INTO p FROM doc.passage WHERE id=pid AND evidence_id=eid AND document_id=(w->>'document_id')::uuid;
 SELECT * INTO d FROM doc.document WHERE id=p.document_id;
 SELECT * INTO ev FROM raw.evidence WHERE id=eid AND artifact_sha=d.artifact_sha;
 IF p.id IS NULL OR ev.id IS NULL OR p.strength='generated' OR ev.strength='generated' OR w->>'strength'='generated'
   OR p.display='link_only' OR d.display='link_only' OR ev.display='link_only' OR w->>'display'='link_only'
   OR p.retention='metadata_only' OR d.retention='metadata_only' OR ev.retention='metadata_only'
   OR w->>'text' IS DISTINCT FROM substring(p.text FROM (w->>'start')::integer+1 FOR (w->>'end')::integer-(w->>'start')::integer)
   OR char_length(w->>'text')<>(w->>'end')::integer-(w->>'start')::integer
   OR NOT coalesce(m.body->'readings' @> jsonb_build_array(p.reading_id),false)
   OR NOT coalesce(m.body->'representations'->'documents' @> jsonb_build_array(p.document_id),false) THEN
  RAISE EXCEPTION 'document unavailable' USING ERRCODE='42501';
 END IF;
 txt:=substring(p.text FROM lo+1 FOR hi-lo);
 -- The checked persisted display must contain this exact quote, not a search hit
 -- or an arbitrary other passage inside the full task manifest.
 SELECT EXISTS(SELECT FROM conv.stream_event se,
   LATERAL jsonb_array_elements(coalesce(se.event->'data'->'claims','[]')) claim,
   LATERAL jsonb_array_elements(coalesce(claim->'quote_refs','[]')) q,
   LATERAL jsonb_array_elements(coalesce(se.display->'claims','[]')) displayed,
   LATERAL jsonb_array_elements(coalesce(displayed->'segments','[]')) segment
   WHERE se.workspace_id=rc.workspace_id AND se.run_id=rid AND se.event->>'type'='data-answer'
     AND claim->>'relation'='quoted' AND claim->'evidence_ids' @> jsonb_build_array(eid)
     AND q->>'passage_id'=pid::text AND (q->>'start')::integer=lo AND (q->>'end')::integer=hi
     AND displayed->>'claim_id'=claim->>'id' AND segment->>'kind'='quote' AND segment->'ref'=q
     AND segment->>'text'=txt AND segment->'evidence_ids' @> jsonb_build_array(eid)) INTO cited;
 IF NOT cited THEN
  SELECT EXISTS(SELECT FROM conv.stream_event se JOIN serve.widget_version v
     ON v.workspace_id=se.workspace_id AND v.agent_run_id=rid
     AND v.widget_id::text=se.event->'data'->>'widget_id' AND v.version::text=se.event->'data'->>'version',
     LATERAL jsonb_array_elements(coalesce(v.spec->'sources','[]')) source,
     LATERAL jsonb_array_elements(coalesce(se.event->'data'->'render_tables'->'main','[]')) row
   WHERE se.workspace_id=rc.workspace_id AND se.run_id=rid AND se.event->>'type'='data-widget'
     AND source->>'handle'=target->>'read_handle' AND v.spec->'view'->>'preset'='table'
     AND row->>'row_id'=pid::text||':'||lo::text||':'||hi::text AND row->'values'->>'quote'=txt
     AND row->'evidence_ids' @> jsonb_build_array(eid) AND lo=(w->>'start')::integer AND hi=(w->>'end')::integer) INTO cited;
 END IF;
 IF NOT cited THEN RAISE EXCEPTION 'document unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO pg FROM doc.page WHERE reading_id=p.reading_id AND page_no=p.page_no
   AND m.body->'representations'->'pages' @> jsonb_build_array(jsonb_build_object('reading_id',p.reading_id,'page_no',p.page_no));
 SELECT * INTO ed FROM core.edition WHERE id=d.edition_id;
 SELECT * INTO rd FROM core.reading WHERE id=p.reading_id;
 SELECT * INTO a FROM raw.artifact WHERE sha256=d.artifact_sha;
 SELECT * INTO src FROM raw.source WHERE id=a.source_id;
 SELECT requested_uri INTO url FROM raw.fetch WHERE id=ed.first_fetch_id;
 policy:=CASE WHEN d.doc_type IN ('news_article','web_page','web_excerpt') THEN 'excerpt'
   WHEN 'excerpt' IN (p.display,d.display,ev.display,w->>'display') THEN 'excerpt' ELSE 'full' END;
 locator:=w->'locator'||jsonb_build_object('char_offsets',jsonb_build_object('start',lo,'end',hi));
 IF d.doc_type IN ('news_article','web_page','web_excerpt') THEN
  view:=jsonb_build_object('kind','news','text',txt,'xpath',coalesce(ev.selector->>'path',''),'publisher_url',url);
 ELSIF pg.reading_id IS NOT NULL AND policy='full' THEN
  view:=jsonb_build_object('kind','document','locator',locator,'image_sha_thumb',null,'image_sha_view',pg.image_sha_view);
 ELSE view:=jsonb_build_object('kind','unavailable','reason','not_stored','regenerable',false); END IF;
 resolved:=jsonb_build_object('kind','passage','source',jsonb_build_object('source_id',src.id,
   'publisher_label',coalesce(d.issuer_label,src.publisher_label),'title',coalesce(d.title,''),'edition_ref',ed.id),
   'artifact_sha',a.sha256,'selector',ev.selector,'quote_exact',txt,'retention',ev.retention,'display',policy,
   'strength',w->>'strength','known_from',to_char(ed.captured_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
   'stored_at',to_char(a.stored_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
   'processed_at',to_char(rd.published_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
   'publisher_url',url,'viewer_payload',view);
 SELECT coalesce(jsonb_agg(to_jsonb(art)),'[]') INTO artifacts FROM raw.artifact art
   WHERE view->>'kind'='document' AND ev.retention='original_bytes'
     AND art.sha256 IN (a.sha256,pg.image_sha_view);
 RETURN jsonb_build_object('context',rc.context,'manifest_handle',mf.handle,'window',w,'resolution',resolved,'artifacts',artifacts);
END $$;

CREATE FUNCTION conv.stream_document_access(c jsonb,target jsonb,sha text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE resolved jsonb; action_id uuid;
BEGIN
 resolved:=conv.stream_document_target(c,target);
 IF NOT EXISTS(SELECT FROM jsonb_array_elements(resolved->'artifacts') a WHERE a->>'sha256'=sha) THEN
  RAISE EXCEPTION 'artifact unavailable' USING ERRCODE='42501';
 END IF;
 PERFORM raw.storage_lock(sha);
 INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
 VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,'storage.access','artifact',sha,gen_random_uuid(),
   jsonb_build_object('purpose','cited_document','target',target),jsonb_build_object('state','present')) RETURNING id INTO action_id;
 RETURN action_id;
END $$;
REVOKE ALL ON FUNCTION conv.stream_document_target(jsonb,jsonb),conv.stream_document_access(jsonb,jsonb,text) FROM PUBLIC;
GRANT USAGE ON SCHEMA raw TO app_rw;
GRANT EXECUTE ON FUNCTION conv.stream_document_target(jsonb,jsonb),conv.stream_document_access(jsonb,jsonb,text),raw.storage_lock(text) TO app_rw;
RESET ROLE;
