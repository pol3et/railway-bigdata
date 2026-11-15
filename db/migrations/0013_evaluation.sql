-- DB: held-out case store and prompt-builder view. H owns intake/exposure guards.
SET ROLE data_owner;
CREATE TABLE eval.case_pool (
    case_id text NOT NULL,
    case_version integer NOT NULL CHECK (case_version > 0),
    pool text NOT NULL CHECK (pool IN ('golden_core','golden_ext','dev','judge_calibration','judge_validation','canary')),
    frozen_version text,
    intent text NOT NULL,
    answer_type text NOT NULL,
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    payload_sha256 text NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (case_id,case_version)
);
CREATE TABLE eval.case_exposure (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    case_id text NOT NULL,
    case_version integer NOT NULL,
    exposed_to_kind text NOT NULL CHECK (exposed_to_kind IN ('prompt_manifest','proposer_version','few_shot','evaluation_run')),
    exposed_to_ref text NOT NULL,
    at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (case_id,case_version) REFERENCES eval.case_pool(case_id,case_version) ON DELETE RESTRICT
);
CREATE INDEX case_exposure_lookup ON eval.case_exposure(case_id,case_version);
CREATE VIEW eval.dev_cases WITH (security_barrier=true) AS SELECT * FROM eval.case_pool WHERE pool = 'dev';
REVOKE ALL ON eval.case_pool,eval.case_exposure,eval.dev_cases FROM PUBLIC;
REVOKE ALL ON eval.case_pool,eval.case_exposure FROM rail_prompt_builder;
GRANT USAGE ON SCHEMA eval TO rail_eval_runner,rail_prompt_builder;
GRANT SELECT ON eval.case_pool,eval.case_exposure TO rail_eval_runner;
GRANT INSERT ON eval.case_exposure TO rail_eval_runner;
GRANT USAGE,CREATE ON SCHEMA eval TO view_owner;
GRANT SELECT ON eval.case_pool TO view_owner;
GRANT SELECT ON eval.dev_cases TO rail_prompt_builder;
CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON eval.case_pool FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change();
CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON eval.case_exposure FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change();
RESET ROLE;
ALTER VIEW eval.dev_cases OWNER TO view_owner;
SET ROLE data_owner;
REVOKE CREATE ON SCHEMA eval FROM view_owner;
RESET ROLE;
