-- DB: immutable review content and decisions. H owns apply/intake and reference rows.
SET ROLE data_owner;
CREATE TABLE review.item_kind (
    key text PRIMARY KEY,
    label_space text[] NOT NULL CHECK (cardinality(label_space) > 0 AND array_position(label_space,NULL) IS NULL),
    payload_schema jsonb NOT NULL CHECK (jsonb_typeof(payload_schema) = 'object'),
    scope_keys text[] NOT NULL DEFAULT '{}',
    apply_action text NOT NULL,
    allow_auto_accept boolean NOT NULL DEFAULT false,
    allow_auto_reject boolean NOT NULL DEFAULT false,
    two_key boolean NOT NULL DEFAULT false,
    blind_review boolean NOT NULL DEFAULT true,
    minutes_hint numeric CHECK (minutes_hint >= 0 AND minutes_hint < 'Infinity'::numeric),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    CHECK (key NOT IN ('match.funding_funds_project','match.contract_implements_project') OR NOT allow_auto_reject)
);
CREATE TABLE review.proposer_version (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    proposer_key text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    method text NOT NULL CHECK (method IN ('rule','statistical','llm')),
    code_ref text NOT NULL,
    model_profile text,
    prompt_sha256 text CHECK (prompt_sha256 ~ '^[0-9a-f]{64}$'),
    training_run_id uuid, -- Future learning.run.
    status text NOT NULL DEFAULT 'shadow' CHECK (status IN ('shadow','active','retired')),
    UNIQUE (proposer_key,version)
);
CREATE TABLE review.policy_version (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    policy_key text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    scope text NOT NULL REFERENCES review.item_kind(key) ON DELETE RESTRICT,
    proposer_version_id uuid REFERENCES review.proposer_version(id) ON DELETE RESTRICT,
    calibrator_version_id uuid, -- Future review.calibrator_version.
    accept jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(accept) = 'object'),
    reject jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(reject) = 'object'),
    targets jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(targets) = 'object'),
    continuous_audit_share numeric NOT NULL DEFAULT 0.05 CHECK (continuous_audit_share BETWEEN 0 AND 1),
    status text NOT NULL DEFAULT 'off' CHECK (status IN ('off','shadow','on')),
    approved_by uuid REFERENCES app.user_account(id) ON DELETE RESTRICT,
    approved_at timestamptz,
    UNIQUE (policy_key,version),
    CHECK ((approved_by IS NULL) = (approved_at IS NULL)),
    CHECK (status <> 'on' OR approved_by IS NOT NULL)
);
CREATE TABLE review.item (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    kind text NOT NULL REFERENCES review.item_kind(key) ON DELETE RESTRICT,
    subject_record_id uuid REFERENCES core.record(id) ON DELETE RESTRICT,
    subject_refs jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(subject_refs) = 'object'),
    workspace_id uuid REFERENCES app.workspace(id) ON DELETE RESTRICT,
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    payload_sha256 text NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    group_key text,
    origin text NOT NULL CHECK (origin IN ('demand','audit','learning','owner')),
    stratum text,
    inclusion_probability numeric CHECK (inclusion_probability > 0 AND inclusion_probability <= 1),
    priority integer NOT NULL DEFAULT 0,
    supersedes_item_id uuid REFERENCES review.item(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (supersedes_item_id IS DISTINCT FROM id)
);
CREATE INDEX review_item_subject ON review.item(subject_record_id);
CREATE TABLE review.proposal (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    item_id uuid NOT NULL REFERENCES review.item(id) ON DELETE RESTRICT,
    proposer_version_id uuid NOT NULL REFERENCES review.proposer_version(id) ON DELETE RESTRICT,
    label text NOT NULL,
    raw_score numeric CHECK (raw_score > '-Infinity'::numeric AND raw_score < 'Infinity'::numeric),
    probability numeric CHECK (probability BETWEEN 0 AND 1),
    calibrator_version_id uuid, -- Future review.calibrator_version.
    features jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(features) = 'object'),
    reason_code text,
    output_valid boolean NOT NULL,
    input_sha256 text NOT NULL CHECK (input_sha256 ~ '^[0-9a-f]{64}$'),
    model_call_id uuid REFERENCES ops.model_call(id) ON DELETE RESTRICT,
    run_id uuid REFERENCES ops.run(id) ON DELETE RESTRICT,
    trace_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (item_id,id)
);
CREATE TABLE review.bundle (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    sha256 text NOT NULL UNIQUE CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    assignee_role text NOT NULL,
    item_ids uuid[] NOT NULL CHECK (cardinality(item_ids) > 0 AND array_position(item_ids,NULL) IS NULL),
    created_at timestamptz NOT NULL DEFAULT now(),
    exported_at timestamptz,
    returned_at timestamptz,
    CHECK (exported_at IS NULL OR exported_at >= created_at),
    CHECK (returned_at IS NULL OR (exported_at IS NOT NULL AND returned_at >= exported_at))
);
CREATE TABLE review.verdict (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    item_id uuid NOT NULL REFERENCES review.item(id) ON DELETE RESTRICT,
    bundle_id uuid REFERENCES review.bundle(id) ON DELETE RESTRICT,
    reviewer_user_id uuid NOT NULL REFERENCES app.user_account(id) ON DELETE RESTRICT,
    reviewer_role text NOT NULL,
    label text NOT NULL,
    sub_labels jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(sub_labels) = 'object'),
    note text,
    time_spent_ms integer CHECK (time_spent_ms >= 0),
    blind boolean NOT NULL,
    rubric_version text NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (item_id,id),
    UNIQUE (item_id,reviewer_user_id,revision)
);
CREATE TABLE review.decision (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    item_id uuid NOT NULL REFERENCES review.item(id) ON DELETE RESTRICT,
    basis text NOT NULL CHECK (basis IN ('auto_accept','auto_reject','human','adjudicated','reversal')),
    label text NOT NULL,
    policy_version_id uuid REFERENCES review.policy_version(id) ON DELETE RESTRICT,
    decided_by_user_id uuid REFERENCES app.user_account(id) ON DELETE RESTRICT,
    proposal_id uuid,
    verdict_id uuid,
    effect_record_id uuid REFERENCES core.record(id) ON DELETE RESTRICT,
    promotion_id uuid, -- Future learning.promotion.
    reverses_decision_id uuid,
    decided_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (item_id,id),
    FOREIGN KEY (item_id,proposal_id) REFERENCES review.proposal(item_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (item_id,verdict_id) REFERENCES review.verdict(item_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (item_id,reverses_decision_id) REFERENCES review.decision(item_id,id) ON DELETE RESTRICT,
    CONSTRAINT decision_one_actor CHECK (num_nonnulls(policy_version_id,decided_by_user_id) = 1),
    CHECK (basis NOT IN ('auto_accept','auto_reject') OR policy_version_id IS NOT NULL),
    CHECK (basis NOT IN ('human','adjudicated') OR decided_by_user_id IS NOT NULL),
    CHECK ((basis = 'reversal') = (reverses_decision_id IS NOT NULL)),
    CHECK (reverses_decision_id IS DISTINCT FROM id),
    CHECK (basis <> 'auto_accept' OR label = 'accept'),
    CHECK (basis <> 'auto_reject' OR label = 'reject')
);
CREATE INDEX review_decision_time ON review.decision(item_id,decided_at DESC,id DESC);
CREATE FUNCTION review.check_decision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE k review.item_kind%ROWTYPE; p review.policy_version%ROWTYPE;
BEGIN
    SELECT ik.* INTO STRICT k FROM review.item i JOIN review.item_kind ik ON ik.key = i.kind WHERE i.id = NEW.item_id;
    IF NEW.basis = 'auto_reject' AND NOT k.allow_auto_reject THEN
        RAISE EXCEPTION 'automatic rejection forbidden for item kind %', k.key USING ERRCODE = '23514';
    END IF;
    IF NOT NEW.label = ANY(k.label_space) THEN
        RAISE EXCEPTION 'decision label outside item label space' USING ERRCODE = '23514';
    END IF;
    IF NEW.policy_version_id IS NOT NULL THEN
        SELECT * INTO STRICT p FROM review.policy_version WHERE id = NEW.policy_version_id;
        IF p.scope <> k.key OR p.status <> 'on' THEN
            RAISE EXCEPTION 'automatic decision requires an on policy for this item kind' USING ERRCODE = '23514';
        END IF;
        IF NEW.basis = 'auto_accept' AND NOT k.allow_auto_accept THEN
            RAISE EXCEPTION 'automatic acceptance forbidden for item kind %', k.key USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER decision_policy_guard BEFORE INSERT ON review.decision FOR EACH ROW EXECUTE FUNCTION review.check_decision();

CREATE FUNCTION fact.link_status_at(r timestamptz)
RETURNS TABLE (assertion_id uuid,status text,basis text,decision_id uuid,policy_version_id uuid)
LANGUAGE sql STABLE AS $$
    SELECT a.id,
        CASE WHEN d.id IS NULL THEN 'undecided'
             WHEN d.label = 'reject' THEN 'rejected'
             WHEN d.basis = 'auto_accept' THEN 'policy_accepted'
             ELSE 'human_accepted' END,
        d.basis,d.id,d.policy_version_id
    FROM fact.assertion a
    LEFT JOIN LATERAL (
        SELECT dd.* FROM review.item i JOIN review.decision dd ON dd.item_id = i.id
        WHERE i.subject_record_id = a.id AND dd.decided_at <= r
        ORDER BY dd.decided_at DESC,dd.id DESC LIMIT 1
    ) d ON true
$$;
REVOKE ALL ON FUNCTION fact.link_status_at(timestamptz) FROM PUBLIC;
DO $$ DECLARE t text; BEGIN
    FOREACH t IN ARRAY ARRAY['item_kind','proposer_version','policy_version','item','proposal','bundle','verdict','decision'] LOOP
        EXECUTE format('CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON review.%I FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change()',t);
    END LOOP;
END $$;
RESET ROLE;
