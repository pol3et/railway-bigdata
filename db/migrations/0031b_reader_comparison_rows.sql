-- ED: comparison rows belong only to the publishing run's shadow reading.
CREATE FUNCTION doc.record_reader_cells(p_run uuid,p_reading uuid,p_rows jsonb) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE v record; existing doc.reader_cell; added integer := 0;
BEGIN
 IF jsonb_typeof(p_rows) IS DISTINCT FROM 'array' OR jsonb_array_length(p_rows)>10000 THEN
  RAISE EXCEPTION 'invalid reader rows' USING ERRCODE='22023';
 END IF;
 PERFORM 1 FROM ops.run WHERE id=p_run AND processor_key='doc.compare@1' AND status='running'
   AND NOT cancel_requested AND lease_expires_at>clock_timestamp() FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'run is not live' USING ERRCODE='23514'; END IF;
 IF NOT EXISTS(SELECT FROM core.reading WHERE id=p_reading AND run_id=p_run AND role='shadow' AND status='published') THEN
  RAISE EXCEPTION 'published shadow reading must belong to run' USING ERRCODE='23514';
 END IF;
 FOR v IN SELECT * FROM jsonb_to_recordset(p_rows) AS x(table_id uuid,r integer,c integer,page_no integer,
 reader text,text text,value_norm numeric,unit text,bbox numeric[],bbox_norm numeric[]) LOOP
  IF NOT EXISTS(SELECT FROM doc.doc_table t JOIN doc.page p ON p.reading_id=t.reading_id
     WHERE t.id=v.table_id AND t.reading_id=p_reading AND p.page_no=v.page_no AND v.page_no=ANY(t.pages)) THEN
   RAISE EXCEPTION 'reader table/page differs from reading' USING ERRCODE='23514';
  END IF;
  SELECT * INTO existing FROM doc.reader_cell WHERE reading_id=p_reading AND table_id=v.table_id AND r=v.r AND c=v.c;
  IF FOUND THEN
   IF (existing.page_no,existing.reader,existing.text,existing.value_norm,existing.unit,existing.bbox,existing.bbox_norm,existing.comparison_run_id)
      IS DISTINCT FROM (v.page_no,v.reader,v.text,v.value_norm,v.unit,v.bbox,v.bbox_norm,p_run) THEN
    RAISE EXCEPTION 'changed duplicate reader cell' USING ERRCODE='23514';
   END IF;
  ELSE
   INSERT INTO doc.reader_cell(reading_id,table_id,r,c,page_no,reader,text,value_norm,unit,bbox,bbox_norm,comparison_run_id)
    VALUES(p_reading,v.table_id,v.r,v.c,v.page_no,v.reader,v.text,v.value_norm,v.unit,v.bbox,v.bbox_norm,p_run);
   added := added+1;
  END IF;
 END LOOP;
 RETURN added;
END $$;
ALTER FUNCTION doc.record_reader_cells(uuid,uuid,jsonb) OWNER TO data_owner;
REVOKE ALL ON FUNCTION doc.record_reader_cells(uuid,uuid,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION doc.record_reader_cells(uuid,uuid,jsonb) TO doc_writer;
