"""Build terminal observations from host evidence, never from model assertions."""
from copy import deepcopy
import json


class ObservationBuilder:
    def __init__(self, run_id, turn, *, heard):
        self.turn = turn
        self.record = dict(schema_version='agentic-observation/1', agent_run_id=run_id,
            pins=dict(code=None, contracts=None, catalogue=None, rules=None, snapshot=None),
            skill_id=None, ask=None, pipeline=None, compile_attempts=[], events=[], entities=[],
            cells=[], checks=[], not_applied=[], model_calls=[], tool_calls=[], wall_ms=0,
            terminal_reason='', complete=False, phases=[],
            heard=[heard] if isinstance(heard, str) else deepcopy(list(heard)), lookups=[],
            corrections=[], assumptions=[])
        self._finished = False

    def event(self, event):
        if self.record['events'] and self.record['events'][-1] == event:
            return
        self.record['events'].append(deepcopy(event))

    def compiled(self, pipeline):
        self.record.update(ask=deepcopy(pipeline.ask), pipeline=json.loads(json.dumps(pipeline.to_dict())),
            corrections=deepcopy(list(pipeline.corrections)), assumptions=deepcopy(list(pipeline.assumptions)))
        self.record['not_applied'] = [item['text'] for item in getattr(pipeline, 'not_applied', ())]
        corrected = {item['id'] for item in pipeline.corrections if 'id' in item}
        self.record['entities'] = [dict(id=geo, use=use,
            correction_part_id='cr:'+self.record['agent_run_id'] if geo in corrected else None)
            for use, geos in (('bound', getattr(pipeline, 'geos', ())), ('highlight', getattr(pipeline, 'highlight', ())))
            for geo in geos]
        self.record['pins'].update(snapshot=pipeline.snapshot_sha256, rules=pipeline.rules_sha256)
        self.record['compile_attempts'].append(dict(accepted=True, violations=[]))

    def executed(self, results):
        cells = []
        for result in results:
            extra = result['render_tables']
            for row in result['data']:
                for column in result['columns']:
                    field = column['name']
                    if field not in row['cells']:
                        continue
                    cell = row['cells'][field]
                    lineage = extra.get('cell_lineage', {}).get(row['row_id'], {}).get(field, [])
                    cells.append(dict(key=f"{result['handle']}:{row['row_id']}:{field}", value=cell['value'],
                        unit=column['unit_code'], period=row['values']['period'],
                        input_refs=list(dict.fromkeys(edge['record_id'] for edge in lineage)),
                        operation=extra.get('pipeline_operation'), empty_reason=cell['missing_reason']))
        self.record['cells'] = deepcopy(cells)

    def rejected(self, codes):
        self.record['compile_attempts'].append(dict(accepted=False, violations=list(codes)))

    def failed_check(self, name, reason, evidence_refs=()):
        self.record['checks'].append(dict(id=name, passed=False, reason=reason[:2000], evidence_refs=list(evidence_refs)))

    def finish(self, reason, *, sink=None, complete=False):
        if self._finished:
            return deepcopy(self.record)
        self._finished = True
        self.record.update(terminal_reason=reason, complete=complete, wall_ms=self.turn.elapsed_ms,
            model_calls=deepcopy(self.turn.models), tool_calls=deepcopy(self.turn.tools))
        result = deepcopy(self.record)
        if sink is not None:
            sink(result)
        return result
