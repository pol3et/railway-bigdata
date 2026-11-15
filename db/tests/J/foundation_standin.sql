-- TEMPORARY TEST-ONLY stand-in for M 3.13 / PD-D; replaced by DA for acceptance.
CREATE SCHEMA IF NOT EXISTS app;
CREATE SCHEMA IF NOT EXISTS ops;
CREATE TABLE app.workspace(id uuid PRIMARY KEY,slug text UNIQUE,name text,kind text);
CREATE TABLE ops.processor(
 processor_key text PRIMARY KEY,owner_role text,lane text,queue_key text,priority_class text,
 max_attempts int,retryable_errors text[],backoff jsonb,timeout_s int,heartbeat_s int,
 idempotency_template text,payload_schema jsonb,result_schema jsonb,cost_class text,
 model_role_label text,concurrency_cap int,network text,event_fields text[],continuations text[],
 handler text,test_ref jsonb,created_at timestamptz DEFAULT now());
CREATE TABLE ops.flow(id uuid PRIMARY KEY DEFAULT uuidv7(),flow_key text UNIQUE,title text,kind text,owner_role text,description text,enabled boolean);
CREATE TABLE ops.job(id uuid PRIMARY KEY DEFAULT uuidv7(),flow_id uuid REFERENCES ops.flow,job_key text,processor_key text REFERENCES ops.processor,params jsonb DEFAULT '{}',schedule text,timezone text,enabled boolean DEFAULT true,UNIQUE(flow_id,job_key));
CREATE TABLE ops.run(
 id uuid PRIMARY KEY,job_id uuid REFERENCES ops.job,processor_key text REFERENCES ops.processor,
 root_run_id uuid REFERENCES ops.run,parent_run_id uuid REFERENCES ops.run,retry_of_run_id uuid REFERENCES ops.run,
 attempt int,final boolean,workspace_id uuid REFERENCES app.workspace,trigger text,requested_by_kind text,
 requested_by_user_id uuid,conversation_id uuid,agent_run_id uuid,turn_id uuid,lane text,queue_key text,
 host_key text,priority int,idempotency_key text,payload jsonb,status text,hold_reason text,cancel_requested boolean DEFAULT false,
 run_after timestamptz DEFAULT now(),lease_owner text,lease_expires_at timestamptz,heartbeat_at timestamptz,
 max_attempts int,checkpoint jsonb DEFAULT '{}',result jsonb,counters jsonb,error_code text,error_detail jsonb,
 cost_estimate_micro_usd bigint,code_ref text,log_artifact_sha text,queued_at timestamptz DEFAULT now(),started_at timestamptz,finished_at timestamptz);
CREATE UNIQUE INDEX run_idempotent ON ops.run(idempotency_key) WHERE status IN ('queued','held','running','succeeded');
CREATE TABLE ops.run_event(seq bigserial PRIMARY KEY,run_id uuid REFERENCES ops.run,root_run_id uuid REFERENCES ops.run,workspace_id uuid,conversation_id uuid,turn_id uuid,kind text,at timestamptz DEFAULT now(),data jsonb);
CREATE TABLE ops.host_budget(host_key text PRIMARY KEY,rate_per_min numeric,burst numeric,max_concurrent int,tokens numeric,refilled_at timestamptz,running int,paused_until timestamptz,pause_reason text,consecutive_failures int);
CREATE TABLE ops.admin_action(id uuid DEFAULT uuidv7(),actor_user_id uuid,action text,target_kind text,target_id text,request_id uuid UNIQUE,params jsonb,reason text,result jsonb,at timestamptz DEFAULT now());
