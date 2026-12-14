-- Reviewed non-default alias for the national line-length reading.
SET LOCAL ROLE data_owner;
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('9d484852-359f-5e9e-82e4-c91776c00c82',1,'proposed','Railway line length','en','metric','rail.operated_standard_gauge_route_km',false,'1','curated');
RESET ROLE;
