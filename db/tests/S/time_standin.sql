-- Test-only frozen M T3 port until lane T is merged. Never production migration.
CREATE FUNCTION core.readings_at(r timestamptz) RETURNS SETOF core.reading
LANGUAGE sql STABLE AS $$
SELECT rd.* FROM core.reading rd
WHERE role='primary' AND status='published' AND published_at<=r
AND NOT EXISTS (SELECT FROM core.reading n WHERE n.edition_id=rd.edition_id
  AND n.processor_key=rd.processor_key AND n.role='primary' AND n.status='published'
  AND (n.published_at,n.id)>(rd.published_at,rd.id) AND n.published_at<=r)
$$;
ALTER FUNCTION core.readings_at(timestamptz) OWNER TO data_owner;
