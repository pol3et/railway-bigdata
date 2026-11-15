-- R: provenance stays immutable; lifecycle is an append-only audit projection.
SET ROLE data_owner;
INSERT INTO raw.source(source_key,publisher_label,kind,reuse_class)
VALUES ('system-storage','System storage','document','internal') ON CONFLICT DO NOTHING;
ALTER TABLE raw.artifact ADD COLUMN source_id uuid REFERENCES raw.source(id) ON DELETE RESTRICT;
ALTER TABLE raw.artifact ADD COLUMN retention_class text
    CHECK (retention_class IN ('original','unique_derived','regenerable'));
ALTER TABLE raw.artifact ADD COLUMN source_artifact_sha text REFERENCES raw.artifact(sha256) ON DELETE RESTRICT;
ALTER TABLE raw.artifact ADD CHECK (source_artifact_sha IS DISTINCT FROM sha256);
-- One-time migration of pre-register rows, without weakening the runtime guard.
ALTER TABLE raw.artifact DISABLE TRIGGER reject_change;
UPDATE raw.artifact a SET source_id=coalesce(
    (SELECT f.source_id FROM raw.fetch f WHERE f.artifact_sha=a.sha256 ORDER BY f.captured_at,f.id LIMIT 1),
    (SELECT id FROM raw.source WHERE source_key='system-storage')), retention_class=durability;
ALTER TABLE raw.artifact ENABLE TRIGGER reject_change;
ALTER TABLE raw.artifact ALTER COLUMN source_id SET NOT NULL;
ALTER TABLE raw.artifact ALTER COLUMN retention_class SET NOT NULL;
CREATE INDEX artifact_source_parent ON raw.artifact(source_artifact_sha);
CREATE INDEX storage_action_target ON ops.admin_action(target_id,at DESC,id DESC)
    WHERE target_kind='artifact';

CREATE FUNCTION raw.storage_lock(p_sha text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    IF p_sha IS NULL OR p_sha !~ '^[0-9a-f]{64}$' THEN RAISE EXCEPTION 'Invalid artifact hash'; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('storage:'||p_sha,0));
END $$;

CREATE FUNCTION raw.storage_register(p jsonb) RETURNS raw.artifact
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE a raw.artifact;
BEGIN
    PERFORM raw.storage_lock(p->>'sha256');
    INSERT INTO raw.artifact(sha256,storage_key,byte_count,media_type,artifact_class,durability,
        stored_by_run_id,source_id,retention_class,source_artifact_sha)
    VALUES (p->>'sha256',p->>'storage_key',(p->>'byte_count')::bigint,p->>'media_type',p->>'artifact_class',
        p->>'durability',(p->>'run_id')::uuid,(p->>'source_id')::uuid,p->>'retention_class',p->>'source_artifact_sha')
    ON CONFLICT (sha256) DO NOTHING;
    SELECT * INTO STRICT a FROM raw.artifact WHERE sha256=p->>'sha256';
    IF a.byte_count<>(p->>'byte_count')::bigint OR a.storage_key<>p->>'storage_key' THEN
        RAISE EXCEPTION 'Artifact identity mismatch';
    END IF;
    RETURN a;
END $$;

CREATE FUNCTION raw.storage_audit(p_sha text,p_action text,p_actor jsonb,p_params jsonb,p_result jsonb,p_reason text DEFAULT NULL)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE action_id uuid;
BEGIN
    PERFORM raw.storage_lock(p_sha);
    IF p_action NOT IN ('storage.access','storage.cleanup','storage.orphan','storage.restore') THEN
        RAISE EXCEPTION 'Invalid storage action'; END IF;
    IF coalesce((p_params->>'force')::boolean,false) AND coalesce(btrim(p_reason),'')='' THEN
        RAISE EXCEPTION 'Forced cleanup requires a reason'; END IF;
    IF p_action<>'storage.orphan' AND NOT EXISTS(SELECT FROM raw.artifact WHERE sha256=p_sha) THEN
        RAISE EXCEPTION 'Unregistered artifact'; END IF;
    INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,reason,result)
    VALUES ((p_actor->>'workspace_id')::uuid,(p_actor->>'user_id')::uuid,p_action,'artifact',p_sha,
        uuidv7(),p_params,p_reason,p_result) RETURNING id INTO action_id;
    RETURN action_id;
END $$;

-- Conservative connected provenance: a citation protects both its source and
-- its registered representations. These edges add no business table.
CREATE FUNCTION raw.storage_is_cited(p_sha text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
WITH RECURSIVE edges(a,b) AS (
    SELECT sha256,source_artifact_sha FROM raw.artifact WHERE source_artifact_sha IS NOT NULL
    UNION SELECT artifact_sha,text_artifact_sha FROM raw.evidence WHERE text_artifact_sha IS NOT NULL
    UNION SELECT d.artifact_sha,p.parse_output_sha FROM doc.document d
        JOIN core.reading r ON r.edition_id=d.edition_id JOIN doc.parse_run p ON p.reading_id=r.id
        WHERE p.parse_output_sha IS NOT NULL
    UNION SELECT d.artifact_sha,v.sha FROM doc.document d
        JOIN core.reading r ON r.edition_id=d.edition_id JOIN doc.page p ON p.reading_id=r.id
        CROSS JOIN LATERAL (VALUES (p.image_sha_thumb),(p.image_sha_view),(p.ocr_words_sha)) v(sha)
        WHERE v.sha IS NOT NULL
), family(sha) AS (
    SELECT p_sha UNION
    SELECT CASE WHEN e.a=f.sha THEN e.b ELSE e.a END FROM family f JOIN edges e ON e.a=f.sha OR e.b=f.sha
)
SELECT EXISTS(SELECT FROM raw.evidence e JOIN family f
    ON e.artifact_sha=f.sha OR e.text_artifact_sha=f.sha)
$$;

CREATE FUNCTION raw.storage_cleanup_gate(p_sha text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    -- Freeze graph writers for the filesystem deletion + audit transaction.
    -- Acquire before the hash lock everywhere a cleanup transaction is used.
    LOCK TABLE raw.artifact,raw.evidence,doc.document,doc.page,doc.parse_run IN SHARE MODE;
    PERFORM raw.storage_lock(p_sha);
    RETURN raw.storage_is_cited(p_sha);
END $$;

-- View owner reads only the exact columns needed; runtime grants belong to S.
GRANT USAGE ON SCHEMA raw,ops TO view_owner;
GRANT SELECT ON raw.artifact,raw.source,ops.admin_action TO view_owner;
RESET ROLE;
SET ROLE view_owner;
CREATE VIEW admin.v_storage AS
SELECT a.*,s.source_key,
    coalesce((SELECT max(x.at) FROM ops.admin_action x WHERE x.target_kind='artifact'
        AND x.target_id=a.sha256 AND x.action='storage.access' AND x.result->>'state'='present'),a.stored_at) AS last_use,
    coalesce((SELECT x.result->>'state' FROM ops.admin_action x WHERE x.target_kind='artifact'
        AND x.target_id=a.sha256 AND x.action IN ('storage.cleanup','storage.restore')
        AND x.result->>'state' IN ('removed','present') AND NOT coalesce((x.params->>'dry_run')::boolean,false)
        ORDER BY x.at DESC,x.id DESC LIMIT 1),'present') AS state
FROM raw.artifact a JOIN raw.source s ON s.id=a.source_id;
RESET ROLE;
