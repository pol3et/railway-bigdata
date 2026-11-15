-- S: A needs immutable series identity/semantics and a publication row count.
-- All canonical mutations remain behind T's writer functions.
GRANT SELECT (id,dataset_id,series_key,dimensions,unit_code,unit_multiplier,population_note)
 ON stats.series TO acq_writer;
GRANT SELECT (reading_id) ON stats.edition_observation TO acq_writer;
