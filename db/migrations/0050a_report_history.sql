-- Report management and immutable board history. No evidence is deleted.
SET ROLE data_owner;
CREATE TYPE serve.report_change_reason AS ENUM ('layout','remove','restore','assistant_edit','rename');
ALTER TABLE serve.report_version
 ADD COLUMN reason serve.report_change_reason,
 ADD COLUMN report_title text,
 ADD COLUMN default_title text,
 ADD COLUMN undo_versions integer[],
 ADD COLUMN redo_versions integer[];

CREATE FUNCTION serve._report_scope(c jsonb,rid uuid,include_trash boolean DEFAULT false) RETURNS uuid
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE cid uuid;
BEGIN
 PERFORM serve._context(c-'conversation_id'-'agent_run_id'-'tool_call_id'-'task_id'-'turn_id',false);
 SELECT cv.id INTO cid FROM conv.conversation cv JOIN serve.report r ON r.id=cv.report_id
 WHERE r.id=rid AND r.workspace_id=(c->>'workspace_id')::uuid AND cv.workspace_id=r.workspace_id
 AND cv.created_by=(c->>'user_id')::uuid AND r.created_by=(c->>'user_id')::uuid
 AND (include_trash OR cv.status<>'trashed');
 IF cid IS NULL THEN RAISE EXCEPTION 'report unavailable' USING ERRCODE='42501'; END IF;
 RETURN cid;
END $$;

-- Defaults apply only to new rows. Historical rows remain byte-for-byte intact.
CREATE FUNCTION serve._report_version_defaults() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE prior serve.report_version; fallback text;
BEGIN
 SELECT * INTO prior FROM serve.report_version WHERE report_id=NEW.report_id AND version=NEW.parent_version;
 SELECT title INTO fallback FROM serve.report WHERE id=NEW.report_id;
 NEW.report_title:=coalesce(NEW.report_title,prior.report_title,fallback);
 NEW.default_title:=coalesce(NEW.default_title,prior.default_title,fallback);
 NEW.reason:=coalesce(NEW.reason,CASE WHEN NEW.origin IN ('undo','redo','revert') THEN 'restore'
  WHEN NEW.actor='agent' THEN 'assistant_edit' ELSE 'layout' END::serve.report_change_reason);
 NEW.undo_versions:=coalesce(NEW.undo_versions,ARRAY[coalesce(NEW.parent_version,0)] ||
  coalesce(prior.undo_versions,ARRAY(SELECT generate_series(coalesce(NEW.parent_version,0)-1,0,-1))));
 NEW.redo_versions:=coalesce(NEW.redo_versions,'{}'::integer[]);
 NEW.created_at:=clock_timestamp();
 RETURN NEW;
END $$;
CREATE TRIGGER report_version_defaults BEFORE INSERT ON serve.report_version
 FOR EACH ROW EXECUTE FUNCTION serve._report_version_defaults();

CREATE OR REPLACE FUNCTION serve.save_report_version(c jsonb,rid uuid,base_version integer,p jsonb,items jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE head integer; item jsonb; result jsonb;
BEGIN
 PERFORM serve._context(c,false);
 PERFORM serve._keys(p,ARRAY['actor','origin','name','note','links','reason','report_title','default_title','undo_versions','redo_versions'],ARRAY['actor','origin']);
 IF jsonb_typeof(items) IS DISTINCT FROM 'array' OR base_version IS NULL OR base_version<0
 OR (p ? 'links' AND p->'links'<>'[]'::jsonb) THEN RAISE EXCEPTION 'invalid report snapshot' USING ERRCODE='22023'; END IF;
 PERFORM 1 FROM serve.report WHERE id=rid AND workspace_id=(c->>'workspace_id')::uuid FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'report scope refused' USING ERRCODE='42501'; END IF;
 SELECT coalesce(max(version),0) INTO head FROM serve.report_version WHERE report_id=rid;
 IF head<>base_version THEN
  RAISE EXCEPTION 'stale report head' USING ERRCODE='40001',DETAIL=jsonb_build_object('code','STALE_HEAD','expected_head',base_version,'actual_head',head)::text;
 END IF;
 result:=serve._insert('serve.report_version',p||jsonb_build_object('workspace_id',c->'workspace_id','report_id',rid,
  'version',head+1,'parent_version',nullif(head,0),'actor_id',c->'user_id','layout_hash',serve._digest(items)));
 FOR item IN SELECT value FROM jsonb_array_elements(items) LOOP
  PERFORM serve._keys(item,ARRAY['item_key','kind','widget_id','widget_version','payload','layout','settings'],ARRAY['item_key','kind']);
  PERFORM serve._insert('serve.report_item',item||jsonb_build_object('workspace_id',c->'workspace_id','report_id',rid,'version',head+1));
 END LOOP;
 RETURN result;
END $$;

CREATE FUNCTION serve.report_state(c jsonb,rid uuid,ver integer DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE cid uuid; v serve.report_version; head integer; items jsonb; title text; undos integer[];
BEGIN
 cid:=serve._report_scope(c,rid);
 SELECT coalesce(max(version),0) INTO head FROM serve.report_version WHERE report_id=rid;
 ver:=coalesce(ver,head);
 SELECT * INTO v FROM serve.report_version WHERE report_id=rid AND version=ver;
 IF ver<0 OR (ver>0 AND v.version IS NULL) THEN RAISE EXCEPTION 'version unavailable' USING ERRCODE='42501'; END IF;
 SELECT coalesce(v.report_title,r.title) INTO title FROM serve.report r WHERE id=rid;
 SELECT coalesce(jsonb_agg(to_jsonb(i)-'workspace_id'-'report_id'-'version' ORDER BY item_key),'[]') INTO items
 FROM serve.report_item i WHERE report_id=rid AND version=ver;
 undos:=coalesce(v.undo_versions,ARRAY(SELECT generate_series(ver-1,0,-1)));
 RETURN jsonb_build_object('schema_version',1,'conversation_id',cid,'head',head,'report_version',ver,'title',title,'items',items,
  'undo_versions',undos,'redo_versions',coalesce(v.redo_versions,'{}'::integer[]),'undo_to',undos[1],'redo_to',v.redo_versions[1]);
END $$;

CREATE FUNCTION serve.report_list(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb; n integer; state text;
BEGIN
 PERFORM serve._context(c-'conversation_id',false);
 PERFORM serve._keys(p,ARRAY['limit','status','cursor'],ARRAY['limit','status']);
 n:=(p->>'limit')::integer; state:=p->>'status';
 IF n NOT BETWEEN 1 AND 100 OR state NOT IN ('active','trashed') THEN RAISE EXCEPTION 'invalid list' USING ERRCODE='22023'; END IF;
 SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY t.updated_at DESC,t.report_id DESC),'[]') INTO result FROM (
  SELECT r.id report_id,cv.id conversation_id,coalesce(v.report_title,r.title) title,r.created_at,
   greatest(r.created_at,v.created_at,m.created_at,cv.trashed_at) updated_at,
   CASE WHEN cv.status='trashed' THEN 'trashed' ELSE 'active' END status,
   EXISTS(SELECT FROM conv.run_control rc WHERE rc.conversation_id=cv.id AND rc.active) running,
   coalesce(v.version,0) report_version
  FROM serve.report r JOIN conv.conversation cv ON cv.report_id=r.id AND cv.workspace_id=r.workspace_id
  LEFT JOIN LATERAL (SELECT * FROM serve.report_version WHERE report_id=r.id ORDER BY version DESC LIMIT 1) v ON true
  LEFT JOIN LATERAL (SELECT max(created_at) created_at FROM conv.message WHERE conversation_id=cv.id) m ON true
  WHERE r.workspace_id=(c->>'workspace_id')::uuid AND r.created_by=(c->>'user_id')::uuid AND cv.created_by=r.created_by
   AND (cv.status='trashed')=(state='trashed')
   AND (p->'cursor'='null'::jsonb OR (greatest(r.created_at,v.created_at,m.created_at,cv.trashed_at),r.id)
    < ((p->'cursor'->>'updated_at')::timestamptz,(p->'cursor'->>'report_id')::uuid))
  ORDER BY updated_at DESC,r.id DESC LIMIT n+1
 ) t;
 RETURN jsonb_build_object('schema_version',1,'items',result);
END $$;

CREATE FUNCTION serve.report_history(c jsonb,rid uuid,n integer DEFAULT 100) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE state jsonb; items jsonb;
BEGIN
 state:=serve.report_state(c,rid);
 IF n NOT BETWEEN 1 AND 100 THEN RAISE EXCEPTION 'invalid history limit' USING ERRCODE='22023'; END IF;
 SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY t.version DESC),'[]') INTO items FROM (
  SELECT v.version,v.parent_version,v.origin,CASE WHEN v.actor='user' THEN 'person' ELSE 'assistant' END actor,
   v.actor_id,coalesce(v.reason,CASE WHEN v.origin IN ('undo','redo','revert') THEN 'restore'
    WHEN v.actor='agent' THEN 'assistant_edit' ELSE 'layout' END::serve.report_change_reason) reason,
   coalesce(v.note,'Rearranged') note,v.created_at,(SELECT count(*) FROM serve.report_item i WHERE i.report_id=rid AND i.version=v.version) item_count
  FROM serve.report_version v WHERE v.report_id=rid ORDER BY v.version DESC LIMIT n
 ) t;
 RETURN jsonb_build_object('schema_version',1,'head',state->'head','undo_to',state->'undo_to','redo_to',state->'redo_to','items',items);
END $$;

ALTER TABLE serve.report_action DROP CONSTRAINT report_action_operation_check;
ALTER TABLE serve.report_action ADD CONSTRAINT report_action_operation_check
 CHECK(operation IN ('layout','feedback','rename','trash','restore_from_trash','restore','remove'));
CREATE OR REPLACE FUNCTION serve.report_action_begin(c jsonb,rid uuid,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE cid uuid; old serve.report_action; head integer; expected integer;
BEGIN
 cid:=serve._report_scope(c,rid,p->>'operation' IN ('trash','restore_from_trash'));
 IF p->>'operation' NOT IN ('layout','feedback','rename','trash','restore_from_trash','restore','remove') OR p->>'operation' IS NULL THEN
  RAISE EXCEPTION 'invalid operation' USING ERRCODE='22023'; END IF;
 -- Admission locks the conversation. Keep the same order to fence an active run.
 PERFORM 1 FROM conv.conversation WHERE id=cid FOR UPDATE;
 PERFORM 1 FROM serve.report WHERE id=rid AND workspace_id=(c->>'workspace_id')::uuid FOR UPDATE;
 -- Recheck lifecycle after waiting for a concurrent trash.
 PERFORM serve._report_scope(c,rid,p->>'operation' IN ('trash','restore_from_trash'));
 SELECT * INTO old FROM serve.report_action WHERE workspace_id=(c->>'workspace_id')::uuid
 AND user_id=(c->>'user_id')::uuid AND report_id=rid AND client_request_id=(p->>'client_request_id')::uuid;
 IF old.client_request_id IS NOT NULL AND (old.request_hash<>serve._digest(p) OR old.operation<>p->>'operation') THEN
  RAISE EXCEPTION 'request identity reused' USING ERRCODE='40001'; END IF;
 IF old.client_request_id IS NULL AND p->>'operation'<>'feedback' THEN
  SELECT coalesce(max(version),0) INTO head FROM serve.report_version WHERE report_id=rid;
  expected:=coalesce((p->>'expected_head')::integer,(p->>'base_version')::integer);
  IF expected IS NULL OR expected<0 THEN RAISE EXCEPTION 'expected head required' USING ERRCODE='22023'; END IF;
  IF head<>expected THEN RAISE EXCEPTION 'stale report head' USING ERRCODE='40001',
   DETAIL=jsonb_build_object('code','STALE_HEAD','expected_head',expected,'actual_head',head)::text; END IF;
  IF p->>'operation' IN ('restore','remove','trash') AND EXISTS(SELECT FROM conv.run_control WHERE conversation_id=cid AND active) THEN
   RAISE EXCEPTION 'active run' USING ERRCODE='40001',DETAIL='{"code":"RUN_ACTIVE"}'; END IF;
 END IF;
 RETURN jsonb_build_object('replayed',old.client_request_id IS NOT NULL,'reply',old.reply,'conversation_id',cid);
END $$;

-- Restore only changes the conversation lifecycle columns, preserving evidence.
CREATE OR REPLACE FUNCTION serve.report_action_finish(c jsonb,rid uuid,p jsonb,reply jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old serve.report_action;
BEGIN
 PERFORM serve._report_scope(c,rid,p->>'operation' IN ('trash','restore_from_trash'));
 PERFORM 1 FROM serve.report WHERE id=rid FOR UPDATE;
 SELECT * INTO old FROM serve.report_action WHERE workspace_id=(c->>'workspace_id')::uuid
 AND user_id=(c->>'user_id')::uuid AND report_id=rid AND client_request_id=(p->>'client_request_id')::uuid;
 IF FOUND THEN
  IF old.request_hash<>serve._digest(p) OR old.operation<>p->>'operation' OR old.reply<>reply THEN
   RAISE EXCEPTION 'receipt differs' USING ERRCODE='40001'; END IF;
  RETURN old.reply;
 END IF;
 INSERT INTO serve.report_action(workspace_id,user_id,report_id,client_request_id,operation,request_hash,reply)
 VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,rid,(p->>'client_request_id')::uuid,p->>'operation',serve._digest(p),reply);
 RETURN reply;
END $$;

CREATE FUNCTION serve._conversation_lifecycle_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF current_user<>'data_owner' OR TG_OP<>'UPDATE' THEN RAISE EXCEPTION 'immutable conversation' USING ERRCODE='55000'; END IF;
 IF TG_LEVEL='STATEMENT' THEN RETURN NULL; END IF;
 IF (to_jsonb(OLD)-ARRAY['status','trashed_by','trashed_at']) IS DISTINCT FROM (to_jsonb(NEW)-ARRAY['status','trashed_by','trashed_at'])
 OR NOT ((OLD.status<>'trashed' AND NEW.status='trashed' AND NEW.trashed_by IS NOT NULL AND NEW.trashed_at IS NOT NULL)
  OR (OLD.status='trashed' AND NEW.status='active' AND NEW.trashed_by IS NULL AND NEW.trashed_at IS NULL)) THEN
  RAISE EXCEPTION 'invalid lifecycle transition' USING ERRCODE='55000'; END IF;
 RETURN NEW;
END $$;
DROP TRIGGER reject_change ON conv.conversation;
DROP TRIGGER admin_transition ON conv.conversation;
CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON conv.conversation
 FOR EACH STATEMENT EXECUTE FUNCTION serve._conversation_lifecycle_guard();
CREATE TRIGGER admin_transition BEFORE UPDATE ON conv.conversation
 FOR EACH ROW EXECUTE FUNCTION serve._conversation_lifecycle_guard();

CREATE FUNCTION serve.report_manage(c jsonb,rid uuid,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE begun jsonb; state jsonb; target jsonb; items jsonb; saved jsonb; reply jsonb; title text; mode text; cid uuid; meta jsonb;
BEGIN
 begun:=serve.report_action_begin(c,rid,p);
 IF (begun->>'replayed')::boolean THEN RETURN begun->'reply'; END IF;
 cid:=(begun->>'conversation_id')::uuid;
 IF p->>'operation' IN ('trash','restore_from_trash') THEN
  IF p->>'operation'='trash' THEN
   UPDATE conv.conversation SET status='trashed',trashed_at=clock_timestamp(),trashed_by=(c->>'user_id')::uuid WHERE id=cid AND status<>'trashed';
  ELSE
   UPDATE conv.conversation SET status='active',trashed_at=NULL,trashed_by=NULL WHERE id=cid AND status='trashed';
  END IF;
  SELECT jsonb_build_object('schema_version',1,'report_id',rid,'conversation_id',cid,'status',CASE WHEN status='trashed' THEN 'trashed' ELSE 'active' END)
   INTO reply FROM conv.conversation WHERE id=cid;
 ELSE
  state:=serve.report_state(c,rid); items:=state->'items'; title:=state->>'title';
  meta:=jsonb_build_object('actor','user','origin','control','reason',p->>'operation','links','[]'::jsonb);
  IF p->>'operation'='rename' THEN
   title:=btrim(p->>'title');
   IF title IS NULL OR length(title)>120 THEN RAISE EXCEPTION 'invalid title' USING ERRCODE='22023'; END IF;
   IF title='' THEN
    SELECT coalesce((SELECT default_title FROM serve.report_version WHERE report_id=rid ORDER BY version DESC LIMIT 1),r.title)
    INTO title FROM serve.report r WHERE id=rid;
   END IF;
   meta:=meta||jsonb_build_object('report_title',title,'note','Renamed');
  ELSIF p->>'operation'='remove' THEN
   IF NOT EXISTS(SELECT FROM jsonb_array_elements(items) i WHERE i->>'widget_id'=p->>'widget_id') THEN
    RAISE EXCEPTION 'widget unavailable' USING ERRCODE='42501'; END IF;
   SELECT coalesce(jsonb_agg(i),'[]') INTO items FROM jsonb_array_elements(items) i WHERE i->>'widget_id' IS DISTINCT FROM p->>'widget_id';
   SELECT w.title INTO title FROM serve.widget w WHERE id=(p->>'widget_id')::uuid;
   meta:=meta||jsonb_build_object('note','Removed '||title);
  ELSIF p->>'operation'='restore' THEN
   target:=serve.report_state(c,rid,(p->>'to_version')::integer); mode:=p->>'mode';
   IF mode NOT IN ('undo','redo','revert') OR mode IS NULL THEN RAISE EXCEPTION 'invalid restore mode' USING ERRCODE='22023'; END IF;
   IF (mode='undo' AND state->'undo_to' IS DISTINCT FROM p->'to_version') OR (mode='redo' AND state->'redo_to' IS DISTINCT FROM p->'to_version') THEN
    RAISE EXCEPTION 'history target differs' USING ERRCODE='40001'; END IF;
   items:=target->'items';
   meta:=meta||jsonb_build_object('origin',mode,'note','Restored version '||(p->>'to_version'),'report_title',target->'title');
   IF mode='undo' THEN
    meta:=meta||jsonb_build_object('undo_versions',(state->'undo_versions')-0,'redo_versions',jsonb_build_array(state->'head')||(state->'redo_versions'));
   ELSIF mode='redo' THEN
    meta:=meta||jsonb_build_object('redo_versions',(state->'redo_versions')-0,'undo_versions',jsonb_build_array(state->'head')||(state->'undo_versions'));
   END IF;
  ELSE RAISE EXCEPTION 'unsupported report operation' USING ERRCODE='22023'; END IF;
  saved:=serve.save_report_version(c,rid,(state->>'head')::integer,meta,items);
  IF p->>'operation'='rename' THEN
   reply:=jsonb_build_object('schema_version',1,'report_id',rid,'title',title,'report_version',saved->'version');
  ELSE reply:=serve.report_snapshot(c,rid); END IF;
 END IF;
 RETURN serve.report_action_finish(c,rid,p,reply);
END $$;

-- Successful publication is the content-history boundary; drafts are not history.
CREATE FUNCTION serve._report_publish_widget(c jsonb,rid uuid,w jsonb,actor text) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE state jsonb; items jsonb; old jsonb; item jsonb; y integer; title text; meta jsonb;
BEGIN
 IF rid IS NULL OR w->>'state' NOT IN ('ready','empty') THEN RETURN; END IF;
 PERFORM 1 FROM serve.report WHERE id=rid FOR UPDATE;
 state:=serve.report_state(c,rid);
 SELECT i INTO old FROM jsonb_array_elements(state->'items') i WHERE i->>'widget_id'=w->>'widget_id';
 IF old->'widget_version'=w->'version' THEN RETURN; END IF;
 -- A removed item stays removed when a background/direct edit arrives.
 IF old IS NULL AND EXISTS(SELECT FROM serve.report_item WHERE report_id=rid AND widget_id=(w->>'widget_id')::uuid) THEN RETURN; END IF;
 SELECT coalesce(max((i->'layout'->>'y')::integer+(i->'layout'->>'h')::integer),0) INTO y FROM jsonb_array_elements(state->'items') i WHERE i->>'kind'='widget';
 item:=coalesce(old,jsonb_build_object('item_key',w->>'widget_id','kind','widget','widget_id',w->'widget_id','payload','{}'::jsonb,'settings','{}'::jsonb,
  'layout',jsonb_build_object('x',0,'y',y,'w',12,'h',5)))||jsonb_build_object('widget_version',w->'version');
 SELECT coalesce(jsonb_agg(i),'[]') INTO items FROM jsonb_array_elements(state->'items') i WHERE i->>'widget_id' IS DISTINCT FROM w->>'widget_id';
 SELECT widget.title INTO title FROM serve.widget widget WHERE id=(w->>'widget_id')::uuid;
 meta:=jsonb_build_object('actor',actor,'origin',CASE WHEN actor='agent' THEN 'chat' ELSE 'control' END,
  'reason',CASE WHEN actor='agent' THEN 'assistant_edit' ELSE 'layout' END,'note',CASE WHEN old IS NULL THEN 'Added ' ELSE 'Updated ' END||title,'links','[]'::jsonb);
 -- First compiled reading is server metadata, never the raw user message.
 IF actor='agent' AND NOT EXISTS(SELECT FROM serve.report_version WHERE report_id=rid AND reason='assistant_edit') THEN
  SELECT left(event->'data'->>'text',120) INTO title FROM conv.stream_event
   WHERE run_id=(c->>'agent_run_id')::uuid AND event->>'type'='data-understood' ORDER BY seq DESC LIMIT 1;
  IF nullif(btrim(title),'') IS NOT NULL THEN
   meta:=meta||jsonb_build_object('default_title',title);
   IF NOT EXISTS(SELECT FROM serve.report_version WHERE report_id=rid AND reason='rename') THEN
    meta:=meta||jsonb_build_object('report_title',title);
   END IF;
  END IF;
 END IF;
 PERFORM serve.save_report_version(c,rid,(state->>'head')::integer,meta,items||jsonb_build_array(item));
END $$;
CREATE FUNCTION serve._report_stream_publication() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE c jsonb; rid uuid;
BEGIN
 IF NEW.event->>'type'='data-widget' THEN
  SELECT rc.context,cv.report_id INTO c,rid FROM conv.run_control rc JOIN conv.conversation cv ON cv.id=rc.conversation_id WHERE rc.run_id=NEW.run_id;
  PERFORM serve._report_publish_widget(c,rid,NEW.event->'data','agent');
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER report_stream_publication AFTER INSERT ON conv.stream_event FOR EACH ROW EXECUTE FUNCTION serve._report_stream_publication();
CREATE FUNCTION serve._report_control_publication() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF OLD.reply IS NULL AND NEW.reply->>'ok'='true' THEN
  PERFORM serve._report_publish_widget(NEW.context,NEW.report_id,NEW.reply->'widget','user');
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER report_control_publication AFTER UPDATE ON serve.widget_action FOR EACH ROW EXECUTE FUNCTION serve._report_control_publication();

CREATE FUNCTION serve.report_widgets(c jsonb,rid uuid,ver integer DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE state jsonb; widgets jsonb;
BEGIN
 state:=serve.report_state(c,rid,ver);
 -- Reports created before history publication may have action receipts but no
 -- report versions at all. Preserve their original latest-receipt read path.
 -- An explicit preview/restore of version zero is always the empty board.
 IF ver IS NULL AND (state->>'head')::integer=0 THEN
  SELECT coalesce(jsonb_agg(t.widget ORDER BY t.widget->>'widget_id'),'[]') INTO widgets FROM (
   SELECT DISTINCT ON (a.widget_id) a.reply->'widget' widget FROM serve.widget_action a
   WHERE a.report_id=rid AND a.reply->>'ok'='true'
   ORDER BY a.widget_id,(a.reply->'widget'->>'version')::integer DESC
  ) t;
  RETURN widgets;
 END IF;
 SELECT coalesce(jsonb_agg(t.widget ORDER BY t.item_key),'[]') INTO widgets FROM (
  SELECT DISTINCT ON (i.item_key) i.item_key,p.widget
  FROM serve.report_item i JOIN LATERAL (
   SELECT e.event->'data' widget,0 priority,e.seq ordering FROM conv.stream_event e
    JOIN conv.agent_run r ON r.id=e.run_id
    WHERE r.conversation_id=(state->>'conversation_id')::uuid AND e.event->>'type'='data-widget'
    AND e.event->'data'->>'widget_id'=i.widget_id::text AND (e.event->'data'->>'version')::integer=i.widget_version
    AND e.event->'data'->>'state' IN ('ready','empty')
   UNION ALL
   SELECT a.reply->'widget',1,0 FROM serve.widget_action a WHERE a.report_id=rid AND a.reply->>'ok'='true'
    AND a.widget_id=i.widget_id AND (a.reply->'widget'->>'version')::integer=i.widget_version
  ) p ON true
  WHERE i.report_id=rid AND i.version=(state->>'report_version')::integer AND i.kind='widget'
  ORDER BY i.item_key,p.priority DESC,p.ordering DESC
 ) t;
 RETURN widgets;
END $$;

CREATE FUNCTION serve.report_snapshot(c jsonb,rid uuid,ver integer DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE state jsonb;
BEGIN
 state:=serve.report_state(c,rid,ver);
 RETURN state||jsonb_build_object('conversation',conv.stream_snapshot(c,rid),
  'feedback',serve.report_workspace(c,rid)->'feedback',
  'widgets',serve.report_widgets(c,rid,(state->>'report_version')::integer));
END $$;

REVOKE ALL ON FUNCTION serve._report_scope(jsonb,uuid,boolean),serve._report_version_defaults(),serve._conversation_lifecycle_guard(),
 serve._report_publish_widget(jsonb,uuid,jsonb,text),serve._report_stream_publication(),serve._report_control_publication(),
 serve.report_state(jsonb,uuid,integer),serve.report_list(jsonb,jsonb),serve.report_history(jsonb,uuid,integer),serve.report_manage(jsonb,uuid,jsonb),serve.report_widgets(jsonb,uuid,integer),serve.report_snapshot(jsonb,uuid,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION serve.report_state(jsonb,uuid,integer),serve.report_list(jsonb,jsonb),serve.report_history(jsonb,uuid,integer),serve.report_manage(jsonb,uuid,jsonb),serve.report_widgets(jsonb,uuid,integer),serve.report_snapshot(jsonb,uuid,integer) TO app_rw;
RESET ROLE;
