-- R integration: preserve cleanup/publication lock ordering without table DML grants.
SET LOCAL ROLE data_owner;
CREATE FUNCTION raw.storage_write_lock(p_sha text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    LOCK TABLE raw.artifact IN ROW EXCLUSIVE MODE;
    PERFORM raw.storage_lock(p_sha);
END $$;
RESET ROLE;
