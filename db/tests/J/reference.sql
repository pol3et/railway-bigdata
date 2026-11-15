\set ON_ERROR_STOP on
BEGIN;
DO $$
BEGIN
  IF (SELECT count(*) FROM ops.flow WHERE flow_key IN
     ('stats_refresh','cef_trail','documents','on_request','matching','evaluation')) <> 6 THEN
    RAISE EXCEPTION 'missing static flow definitions';
  END IF;
  IF EXISTS (
    SELECT 1 FROM pg_proc p, LATERAL aclexplode(p.proacl) a
    WHERE p.oid='ops.register_processor(jsonb)'::regprocedure AND a.grantee=0
  ) THEN
    RAISE EXCEPTION 'registry loader executable by PUBLIC';
  END IF;
END $$;
ROLLBACK;
