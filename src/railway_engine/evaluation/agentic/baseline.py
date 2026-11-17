"""Read-only historical parse observations. Never invokes runtime understanding."""
from copy import deepcopy
import json
from .bank import ROOT, digest


class BaselineArm:
    name='baseline'

    def __init__(self, path=None):
        self.record=json.loads((path or ROOT/'config/eval/baseline.json').read_text())
        if (self.record.get('schema_version')!='agentic-baseline/1' or
            self.record.get('sha256')!=digest({k:v for k,v in self.record.items() if k!='sha256'})):
            raise ValueError('baseline version or hash mismatch')
        self.rows={r['case_id']:r for r in self.record['records']}
        if len(self.rows)!=len(self.record['records']):raise ValueError('duplicate baseline case')

    def evaluate(self,request):
        from .runner import Observation
        row=self.rows.get(request.case_id)
        identity=digest({k:getattr(request,k) for k in ('question','language','fixture')})
        if row is None or identity!=row['request_sha256']:
            return Observation(error='baseline_input_unavailable')
        return Observation(**deepcopy(row['observation']))
