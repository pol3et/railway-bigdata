"""Register the already integrated refresh table in the shared storage inventory.

0041a_refresh_schedule.sql created this table before E1. No storage or runtime
change is made here; this repairs the inventory used by C/G/S storage audits.
"""
from copy import deepcopy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TABLE = 'ops.refresh_schedule'


def main():
    path = ROOT/'contracts/schema/writers.schema.json'
    schema = json.loads(path.read_text())
    uri = schema['$id']+'#/$defs/'+TABLE
    uuid = dict(type='string',format='uuid')
    instant = dict(type='string',format='date-time',pattern='Z$')
    nullable_time = dict(anyOf=[instant,dict(type='null')])
    def closed(properties):
        return dict(type='object',properties=properties,required=list(properties),additionalProperties=False)
    definition=closed(dict(schema_version=dict(const='rail-refresh/1'),workspace_id=uuid,source_id=uuid,
        flow_key=dict(const='stats_refresh'),job_key=dict(type='string'),config_revision=dict(type='string',pattern='^[1-9][0-9]{0,5}$'),
        timezone=dict(const='Europe/Brussels'),local_times=dict(type='array',items=dict(type='string'),minItems=2,maxItems=2),
        catch_up=dict(const='latest'),freshness_s=dict(const=86400)))
    sha=dict(type='string',pattern='^[0-9a-f]{64}$')
    recipe=closed(dict(group_spec_digest=sha,parser_version=dict(type='string'),
        datasets=dict(type='object',additionalProperties=sha,**{'x-map':True})))
    properties = dict(job_id=uuid,workspace_id=uuid,definition=definition,recipe=recipe,
                      created_at=instant,resumed_at=nullable_time,heartbeat_at=nullable_time,
                      paused_reason=dict(anyOf=[dict(type='string'),dict(type='null')]))
    row = dict(type='object',properties=properties,required=list(properties),additionalProperties=False,**{'x-key':['job_id']})
    old = schema['$defs'].get(TABLE)
    if old is not None and old != row: raise ValueError('Refresh contract differs')
    if old is None:
        schema['$defs'][TABLE] = row
        envelope = deepcopy(next(item for item in schema['oneOf'] if item['properties']['table']['const']=='ops.job'))
        envelope['properties']['table']['const'] = TABLE
        envelope['properties']['row']['$ref'] = uri
        schema['oneOf'].append(envelope)
    path.write_text(json.dumps(schema,indent=2)+'\n')
    path = ROOT/'contracts/table-keys.json'
    value = json.loads(path.read_text())
    entry = dict(table=TABLE,key=['job_id'],record_kind=None,schema=uri)
    old = next((item for item in value['tables'] if item['table']==TABLE),None)
    if old is not None and old != entry: raise ValueError('Refresh key differs')
    if old is None: value['tables'].append(entry)
    path.write_text(json.dumps(value,indent=2)+'\n')
    path = ROOT/'contracts/migrations.json'
    manifest = json.loads(path.read_text())
    manifest['business_table_count'] = len(value['tables'])
    manifest['schema_table_counts'] = {name:sum(item['table'].split('.')[0]==name for item in value['tables'])
                                      for name in manifest['schema_table_counts']}
    path.write_text(json.dumps(manifest,indent=2)+'\n')


if __name__ == '__main__': main()
