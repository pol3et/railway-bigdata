"""Scorer-only observations; never exposed as an executable evaluation arm."""
from copy import deepcopy
from railway_engine.evaluation.agentic.runner import Observation


class ScorerArm:
    name='synthetic-scorer-test'
    def __init__(self,responses=None):
        self.responses=responses or {'default':{'error':'synthetic unmeasured scorer fixture'}}
    def evaluate(self,request):
        return Observation(**deepcopy(self.responses.get(request.case_id,self.responses['default'])))
