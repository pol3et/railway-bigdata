"""Build terminal observations from host evidence, never from model assertions."""
from copy import deepcopy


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
        self.record['events'].append(deepcopy(event))

    def compiled(self, pipeline):
        self.record.update(ask=deepcopy(pipeline.ask), pipeline=pipeline.to_dict(),
            corrections=deepcopy(list(pipeline.corrections)), assumptions=deepcopy(list(pipeline.assumptions)))
        self.record['pins'].update(snapshot=pipeline.snapshot_sha256, rules=pipeline.rules_sha256)
        self.record['compile_attempts'].append(dict(accepted=True, violations=[]))

    def rejected(self, codes):
        self.record['compile_attempts'].append(dict(accepted=False, violations=list(codes)))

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
