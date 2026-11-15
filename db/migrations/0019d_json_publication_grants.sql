-- S: the JSON transport has the same canonical publication authority as JSONB.
GRANT EXECUTE ON FUNCTION core.publish_reading_json(uuid,json) TO acq_writer,doc_writer;
