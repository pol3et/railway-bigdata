-- K: reference identities and proposed catalogue; no observation or acceptance is fabricated.
SET LOCAL ROLE data_owner;
INSERT INTO raw.source (id,source_key,publisher_label,kind,home_url,reuse_class) VALUES ('7bf19d3e-f3f8-5e73-95a3-ae14cba2c5a1','eurostat-statistics','Eurostat','statistical','https://ec.europa.eu/eurostat/','public_statistics') ON CONFLICT DO NOTHING;
INSERT INTO raw.source (id,source_key,publisher_label,kind,home_url,reuse_class) VALUES ('cb562513-b73a-5fab-9938-d6df49ee493a','ksh-statistics','Hungarian Central Statistical Office','statistical','https://www.ksh.hu/','public_statistics') ON CONFLICT DO NOTHING;
INSERT INTO core.dataset (id,source_id,publisher_code,release_lineage,title,domain) VALUES ('c8f1760c-103a-5016-ab94-a87df535037f',(SELECT id FROM raw.source WHERE source_key='eurostat-statistics'),'rail_pa_total','1','rail_pa_total','stats') ON CONFLICT DO NOTHING;
INSERT INTO core.dataset (id,source_id,publisher_code,release_lineage,title,domain) VALUES ('97ee348b-78db-5478-a6b4-71edb9ab012d',(SELECT id FROM raw.source WHERE source_key='eurostat-statistics'),'rail_pa_quartal','1','rail_pa_quartal','stats') ON CONFLICT DO NOTHING;
INSERT INTO core.dataset (id,source_id,publisher_code,release_lineage,title,domain) VALUES ('672967d5-fed0-54ea-85c3-d43553d3bb5f',(SELECT id FROM raw.source WHERE source_key='ksh-statistics'),'sza0016','1','sza0016','stats') ON CONFLICT DO NOTHING;
INSERT INTO catalog.column_semantics (id,version,status,semantics_key,measure_kind,unit_code,unit_dimension,scale_to_base,additive_axes,time_rollup,geo_rollup,flag_rules) VALUES ('697943e5-bbdb-5045-ab84-6ad73a91302c',1,'proposed','flow_passenger_km','flow','MIO_PKM','passenger_distance','1000000',ARRAY['time']::text[],'sum','none','{"preserve_publisher_flags": true, "null_is_not_zero": true}'::jsonb);
INSERT INTO catalog.column_semantics (id,version,status,semantics_key,measure_kind,unit_code,unit_dimension,scale_to_base,additive_axes,time_rollup,geo_rollup,flag_rules) VALUES ('8593386b-6369-549b-9e2d-8abd740aaccb',1,'proposed','flow_passengers','flow','THS_PAS','passenger_count','1000',ARRAY['time']::text[],'sum','none','{"preserve_publisher_flags": true, "null_is_not_zero": true}'::jsonb);
INSERT INTO catalog.metric (id,version,status,metric_key,label,definition,semantics_id) VALUES ('313d9446-3977-57fc-9299-99f4ac5e702c',1,'proposed','rail.passenger_km','Rail passenger-kilometres','Passengers carried by rail multiplied by distance travelled.','697943e5-bbdb-5045-ab84-6ad73a91302c');
INSERT INTO catalog.metric (id,version,status,metric_key,label,definition,semantics_id) VALUES ('89deb11f-8b59-5af6-8c9f-e5370a5cb36b',1,'proposed','rail.passengers','Rail passengers','Number of passengers carried by rail.','8593386b-6369-549b-9e2d-8abd740aaccb');
INSERT INTO catalog.metric_binding (id,version,status,binding_key,metric_id,dataset_id,native_filter,dimension_map,frequency,semantics_id,conversion_scale,conversion_offset,comparability_class,compiled_from_source_ids,default_codes,population_note,definition_note,rationale) VALUES ('331a59e6-b82e-55e1-82dc-4112ee5f296e',1,'proposed','eurostat.rail_pa_total.mio_pkm','313d9446-3977-57fc-9299-99f4ac5e702c',(SELECT d.id FROM core.dataset d JOIN raw.source s ON s.id=d.source_id WHERE s.source_key='eurostat-statistics' AND d.publisher_code='rail_pa_total' AND d.release_lineage='1'),'{"freq": "A", "unit": "MIO_PKM"}'::jsonb,'{"geo": "geo", "time": "TIME_PERIOD", "freq": "freq"}'::jsonb,'A','697943e5-bbdb-5045-ab84-6ad73a91302c','1','0','rail.passenger_km.annual','{}'::uuid[],'{"geo": ["HU", "AT", "EU27_2020"]}'::jsonb,NULL,NULL,'Hand-curated from the checkpoint source contract; acceptance requires published series metadata.');
INSERT INTO catalog.metric_binding (id,version,status,binding_key,metric_id,dataset_id,native_filter,dimension_map,frequency,semantics_id,conversion_scale,conversion_offset,comparability_class,compiled_from_source_ids,default_codes,population_note,definition_note,rationale) VALUES ('75afcdff-b710-5592-b82d-b093abef1330',1,'proposed','eurostat.rail_pa_quartal.mio_pkm','313d9446-3977-57fc-9299-99f4ac5e702c',(SELECT d.id FROM core.dataset d JOIN raw.source s ON s.id=d.source_id WHERE s.source_key='eurostat-statistics' AND d.publisher_code='rail_pa_quartal' AND d.release_lineage='1'),'{"freq": "Q", "unit": "MIO_PKM"}'::jsonb,'{"geo": "geo", "time": "TIME_PERIOD", "freq": "freq"}'::jsonb,'Q','697943e5-bbdb-5045-ab84-6ad73a91302c','1','0','rail.passenger_km.detailed_quarterly','{}'::uuid[],'{"geo": ["HU", "AT", "EU27_2020"]}'::jsonb,'Detailed reporting only','Quarterly reporting population differs from the annual table; no annual roll-up in this release.','Hand-curated from the checkpoint source contract; acceptance requires published series metadata.');
INSERT INTO catalog.metric_binding (id,version,status,binding_key,metric_id,dataset_id,native_filter,dimension_map,frequency,semantics_id,conversion_scale,conversion_offset,comparability_class,compiled_from_source_ids,default_codes,population_note,definition_note,rationale) VALUES ('14a11130-be23-5b7a-bf41-afc8422172cf',1,'proposed','ksh.sza0016.mio_pkm','313d9446-3977-57fc-9299-99f4ac5e702c',(SELECT d.id FROM core.dataset d JOIN raw.source s ON s.id=d.source_id WHERE s.source_key='ksh-statistics' AND d.publisher_code='sza0016' AND d.release_lineage='1'),'{"freq": "A", "unit": "MIO_PKM"}'::jsonb,'{"geo": "geo", "time": "TIME_PERIOD", "freq": "freq"}'::jsonb,'A','697943e5-bbdb-5045-ab84-6ad73a91302c','1','0','rail.passenger_km.interurban','{}'::uuid[],'{"geo": ["HU"]}'::jsonb,'Interurban passenger transport','Train columns only. Interurban definition is not assumed equivalent to Eurostat annual or quarterly reporting.','Hand-curated from the checkpoint source contract; acceptance requires published series metadata.');
INSERT INTO catalog.metric_binding (id,version,status,binding_key,metric_id,dataset_id,native_filter,dimension_map,frequency,semantics_id,conversion_scale,conversion_offset,comparability_class,compiled_from_source_ids,default_codes,population_note,definition_note,rationale) VALUES ('d6f30d21-dec9-572f-bae8-b89d1ca4c3c0',1,'proposed','eurostat.rail_pa_total.ths_pas','89deb11f-8b59-5af6-8c9f-e5370a5cb36b',(SELECT d.id FROM core.dataset d JOIN raw.source s ON s.id=d.source_id WHERE s.source_key='eurostat-statistics' AND d.publisher_code='rail_pa_total' AND d.release_lineage='1'),'{"freq": "A", "unit": "THS_PAS"}'::jsonb,'{"geo": "geo", "time": "TIME_PERIOD", "freq": "freq"}'::jsonb,'A','8593386b-6369-549b-9e2d-8abd740aaccb','1','0','rail.passengers.annual','{}'::uuid[],'{"geo": ["HU", "AT", "EU27_2020"]}'::jsonb,NULL,NULL,'Hand-curated from the checkpoint source contract; acceptance requires published series metadata.');
INSERT INTO catalog.metric_binding (id,version,status,binding_key,metric_id,dataset_id,native_filter,dimension_map,frequency,semantics_id,conversion_scale,conversion_offset,comparability_class,compiled_from_source_ids,default_codes,population_note,definition_note,rationale) VALUES ('8da38878-e04d-5788-9df7-457ba86850d7',1,'proposed','eurostat.rail_pa_quartal.ths_pas','89deb11f-8b59-5af6-8c9f-e5370a5cb36b',(SELECT d.id FROM core.dataset d JOIN raw.source s ON s.id=d.source_id WHERE s.source_key='eurostat-statistics' AND d.publisher_code='rail_pa_quartal' AND d.release_lineage='1'),'{"freq": "Q", "unit": "THS_PAS"}'::jsonb,'{"geo": "geo", "time": "TIME_PERIOD", "freq": "freq"}'::jsonb,'Q','8593386b-6369-549b-9e2d-8abd740aaccb','1','0','rail.passengers.detailed_quarterly','{}'::uuid[],'{"geo": ["HU", "AT", "EU27_2020"]}'::jsonb,'Detailed reporting only','Quarterly reporting population differs from the annual table; no annual roll-up in this release.','Hand-curated from the checkpoint source contract; acceptance requires published series metadata.');
INSERT INTO catalog.metric_binding (id,version,status,binding_key,metric_id,dataset_id,native_filter,dimension_map,frequency,semantics_id,conversion_scale,conversion_offset,comparability_class,compiled_from_source_ids,default_codes,population_note,definition_note,rationale) VALUES ('25286ce8-418c-5f2c-85ec-3197470eab90',1,'proposed','ksh.sza0016.mio_pas','89deb11f-8b59-5af6-8c9f-e5370a5cb36b',(SELECT d.id FROM core.dataset d JOIN raw.source s ON s.id=d.source_id WHERE s.source_key='ksh-statistics' AND d.publisher_code='sza0016' AND d.release_lineage='1'),'{"freq": "A", "unit": "MIO_PAS"}'::jsonb,'{"geo": "geo", "time": "TIME_PERIOD", "freq": "freq"}'::jsonb,'A','8593386b-6369-549b-9e2d-8abd740aaccb','1000','0','rail.passengers.interurban','{}'::uuid[],'{"geo": ["HU"]}'::jsonb,'Interurban passenger transport','Train columns only. Interurban definition is not assumed equivalent to Eurostat annual or quarterly reporting.','Hand-curated from the checkpoint source contract; acceptance requires published series metadata.');
INSERT INTO catalog.preference_policy (id,version,status,policy_key,metric_id,scope,tie_behaviour,agreement_tolerance,rationale) VALUES ('5a6d5199-cfdf-5316-9379-4190a8dd642b',1,'proposed','pkm_default','313d9446-3977-57fc-9299-99f4ac5e702c','{"primary_classes": {"A": "rail.passenger_km.annual", "Q": "rail.passenger_km.detailed_quarterly"}}'::jsonb,'require_choice','0','One comparable binding across requested geographies; native frequency only. No publisher check in this release.');
INSERT INTO catalog.preference_policy (id,version,status,policy_key,metric_id,scope,tie_behaviour,agreement_tolerance,rationale) VALUES ('b8abd9f0-ef45-5ffe-a388-c0f60a7c73d6',1,'proposed','passengers_default','89deb11f-8b59-5af6-8c9f-e5370a5cb36b','{"primary_classes": {"A": "rail.passengers.annual", "Q": "rail.passengers.detailed_quarterly"}}'::jsonb,'require_choice','0','One comparable binding across requested geographies; native frequency only. No publisher check in this release.');
INSERT INTO catalog.preference_rule (policy_id,ordinal,binding_id,use_when,conditions,version,status) VALUES ('5a6d5199-cfdf-5316-9379-4190a8dd642b',0,'331a59e6-b82e-55e1-82dc-4112ee5f296e','always','{"frequency": "A"}'::jsonb,1,'proposed');
INSERT INTO catalog.preference_rule (policy_id,ordinal,binding_id,use_when,conditions,version,status) VALUES ('5a6d5199-cfdf-5316-9379-4190a8dd642b',1,'75afcdff-b710-5592-b82d-b093abef1330','always','{"frequency": "Q"}'::jsonb,1,'proposed');
INSERT INTO catalog.preference_rule (policy_id,ordinal,binding_id,use_when,conditions,version,status) VALUES ('5a6d5199-cfdf-5316-9379-4190a8dd642b',2,'14a11130-be23-5b7a-bf41-afc8422172cf','named_only','{"frequency": "A"}'::jsonb,1,'proposed');
INSERT INTO catalog.preference_rule (policy_id,ordinal,binding_id,use_when,conditions,version,status) VALUES ('b8abd9f0-ef45-5ffe-a388-c0f60a7c73d6',0,'d6f30d21-dec9-572f-bae8-b89d1ca4c3c0','always','{"frequency": "A"}'::jsonb,1,'proposed');
INSERT INTO catalog.preference_rule (policy_id,ordinal,binding_id,use_when,conditions,version,status) VALUES ('b8abd9f0-ef45-5ffe-a388-c0f60a7c73d6',1,'8da38878-e04d-5788-9df7-457ba86850d7','always','{"frequency": "Q"}'::jsonb,1,'proposed');
INSERT INTO catalog.preference_rule (policy_id,ordinal,binding_id,use_when,conditions,version,status) VALUES ('b8abd9f0-ef45-5ffe-a388-c0f60a7c73d6',2,'25286ce8-418c-5f2c-85ec-3197470eab90','named_only','{"frequency": "A"}'::jsonb,1,'proposed');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('4a2364ba-7029-5900-a393-e34044791513',1,'proposed','passenger traffic','en','metric','rail.passenger_km',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('03b7ce33-ffc6-55c3-9051-a504e54b4fca',1,'proposed','rail passenger kilometres','en','metric','rail.passenger_km',false,'1','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('c114c0cc-ee67-517a-8642-b1a665ee8ddb',1,'proposed','Personenkilometer','de','metric','rail.passenger_km',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('dbe17486-2757-584b-b1c9-c8faa2435ea7',1,'proposed','Personenverkehr','de','metric','rail.passenger_km',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('a4d510d9-bb8f-50fd-a0ef-487d3417c3d4',1,'proposed','utaskilométer','hu','metric','rail.passenger_km',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('11c5778d-4261-5556-ab4b-85235b920f44',1,'proposed','személyforgalom','hu','metric','rail.passenger_km',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('5ce0c40b-8331-5b35-bd2d-22d54e92c368',1,'proposed','passengers','en','metric','rail.passengers',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('6e99ced8-3af1-5612-bcf1-eb47ababa3ce',1,'proposed','passenger counts','en','metric','rail.passengers',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('d52c55aa-a5a5-509c-bd54-21a45d7736e8',1,'proposed','Fahrgäste','de','metric','rail.passengers',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('39713892-7318-51b6-b541-b9e2f57475d7',1,'proposed','utasok','hu','metric','rail.passengers',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('c0c080f9-f060-59d7-bda1-60a8d4f9e744',1,'proposed','Hungary','en','code','HU',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('3f01deec-2930-5c36-8126-ffa648bca439',1,'proposed','Ungarn','de','code','HU',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('e9439577-7ae6-50fc-891d-c45253c2ff8e',1,'proposed','Magyarország','hu','code','HU',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('f74be76d-087d-53a2-a31b-51e27e8a5ca9',1,'proposed','Austria','en','code','AT',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('a0995c98-7775-5456-9501-e3977f238796',1,'proposed','Österreich','de','code','AT',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('c16fb827-218c-59c8-9fbc-e8f48be1bae2',1,'proposed','Ausztria','hu','code','AT',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('07c80dd5-3d0c-5219-af59-4cdbc5055bc9',1,'proposed','European Union','en','code','EU27_2020',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('0b815f61-e7ba-5e79-9366-48bafc4ad897',1,'proposed','Europäische Union','de','code','EU27_2020',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('1eb7d42f-d4bd-5f13-9158-913b59d52318',1,'proposed','Európai Unió','hu','code','EU27_2020',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('756c9e90-0575-506d-856c-bd8e8266d6db',1,'proposed','Koralm railway','en','entity_type','project:koralm',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('53b41faf-96fb-5b9c-88fe-bd5112b20215',1,'proposed','Koralm','en','entity_type','project:koralm',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('5b8e7891-f9c1-5aab-992a-35ef2b40597c',1,'proposed','Koralmbahn','de','entity_type','project:koralm',true,'2','curated');
INSERT INTO catalog.term (id,version,status,term,language,target_kind,target_key,is_default,weight,origin) VALUES ('816681ae-7225-57e2-93eb-9f3809be66e1',1,'proposed','Koralm vasút','hu','entity_type','project:koralm',true,'2','curated');
RESET ROLE;

-- K-owned read port supplies the curated graph and native coverage without base
-- table privileges. Latest status wins: retired/proposed versions cannot revive
-- an older accepted binding. Public tools still reject non-null as_of.
SET LOCAL ROLE data_owner;
CREATE FUNCTION catalog.read_reference(system_asof timestamptz, source_asof timestamptz)
RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$
WITH
sem_latest AS (SELECT DISTINCT ON(semantics_key) * FROM catalog.column_semantics
 WHERE recorded_at<=system_asof ORDER BY semantics_key,version DESC),
sem AS (SELECT * FROM sem_latest WHERE status='accepted'),
metric_latest AS (SELECT DISTINCT ON(metric_key) * FROM catalog.metric
 WHERE recorded_at<=system_asof ORDER BY metric_key,version DESC),
metrics AS (SELECT m.* FROM metric_latest m JOIN sem s ON s.id=m.semantics_id WHERE m.status='accepted'),
binding_latest AS (SELECT DISTINCT ON(binding_key) * FROM catalog.metric_binding
 WHERE recorded_at<=system_asof ORDER BY binding_key,version DESC),
bindings AS (SELECT b.* FROM binding_latest b JOIN metrics m ON m.id=b.metric_id
 JOIN sem s ON s.id=b.semantics_id WHERE b.status='accepted'),
policy_latest AS (SELECT DISTINCT ON(policy_key) * FROM catalog.preference_policy
 WHERE recorded_at<=system_asof ORDER BY policy_key,version DESC),
policies AS (SELECT p.* FROM policy_latest p JOIN metrics m ON m.id=p.metric_id WHERE p.status='accepted'),
rules AS (SELECT r.* FROM catalog.preference_rule r JOIN policies p ON p.id=r.policy_id
 JOIN bindings b ON b.id=r.binding_id WHERE r.status='accepted' AND r.recorded_at<=system_asof),
term_latest AS (SELECT DISTINCT ON(term_norm,language,target_kind,target_key) id,term,term_norm,language,target_kind,target_key,is_default,weight,version,status
 FROM catalog.term WHERE recorded_at<=system_asof ORDER BY term_norm,language,target_kind,target_key,version DESC),
terms AS (SELECT * FROM term_latest WHERE status='accepted'),
series AS (SELECT DISTINCT s.* FROM stats.series s JOIN bindings b ON b.dataset_id=s.dataset_id
 AND s.dimensions @> b.native_filter AND s.frequency=b.frequency),
observations AS (SELECT o.series_id,o.period_key,o.value_num IS NOT NULL AS has_value,
 o.missing_reason,o.flags,o.cell_flags,o.record_id,o.evidence_id FROM
 stats.observations_at(ARRAY(SELECT id FROM series),source_asof,system_asof) o
 ORDER BY o.series_id,o.period_key LIMIT 50001),
projects AS (SELECT DISTINCT t.target_key,n.entity_id AS project_id FROM terms t
 JOIN entity.entity_name n ON n.normalised_name=t.term_norm
 JOIN entity.entity e ON e.id=n.entity_id AND e.entity_type='project'
 JOIN core.records_at(source_asof,system_asof) rn ON rn.id=n.id
 JOIN core.records_at(source_asof,system_asof) re ON re.id=e.id
 WHERE t.target_kind='entity_type' AND t.target_key='project:koralm'
 AND rn.state='present' AND re.state='present')
SELECT jsonb_build_object(
 'semantics',COALESCE((SELECT jsonb_agg(to_jsonb(s)||jsonb_build_object('scale_to_base',s.scale_to_base::text)) FROM sem s),'[]'::jsonb),
 'metrics',COALESCE((SELECT jsonb_agg(to_jsonb(m)) FROM metrics m),'[]'::jsonb),
 'bindings',COALESCE((SELECT jsonb_agg(to_jsonb(b)||jsonb_build_object(
   'conversion_scale',b.conversion_scale::text,'conversion_offset',b.conversion_offset::text,
   'publisher_id',src.id,'publisher_label',src.publisher_label,'publisher_code',d.publisher_code,
   'source_key',src.source_key)) FROM bindings b JOIN core.dataset d ON d.id=b.dataset_id
   JOIN raw.source src ON src.id=d.source_id),'[]'::jsonb),
 'policies',COALESCE((SELECT jsonb_agg(to_jsonb(p)||jsonb_build_object('agreement_tolerance',p.agreement_tolerance::text)) FROM policies p),'[]'::jsonb),
 'rules',COALESCE((SELECT jsonb_agg(to_jsonb(r)) FROM rules r),'[]'::jsonb),
 'terms',COALESCE((SELECT jsonb_agg(to_jsonb(t)||jsonb_build_object('weight',t.weight::text)) FROM terms t),'[]'::jsonb),
 'series',COALESCE((SELECT jsonb_agg(to_jsonb(s)||jsonb_build_object('unit_multiplier',s.unit_multiplier::text)) FROM series s),'[]'::jsonb),
 'observations',COALESCE((SELECT jsonb_agg(to_jsonb(o)) FROM observations o),'[]'::jsonb),
 'projects',COALESCE((SELECT jsonb_agg(to_jsonb(p)) FROM projects p),'[]'::jsonb))
$$;
REVOKE ALL ON FUNCTION catalog.read_reference(timestamptz,timestamptz) FROM PUBLIC;
GRANT USAGE ON SCHEMA catalog TO rail_catalog_reader,rail_stats_reader;
GRANT EXECUTE ON FUNCTION catalog.read_reference(timestamptz,timestamptz) TO rail_catalog_reader,rail_stats_reader,admin_ro;
RESET ROLE;
