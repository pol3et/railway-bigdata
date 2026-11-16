"""Added isolation prefix and statistics answer finalizer disabled for evaluation.

Project/document prompt isolation and finalizers are retained when available.
Tool authorization, quote access, mutation admission and budgets are retained.
Edit drafts follow their separate schema-only path; lexical is a separate arm.
The statistics finalizer also formats text and derives coverage, so this switch
is not a pure semantic-check ablation. See the frozen comparison scope.
"""
from railway_engine.runtime.loop.policy import EvaluationPolicy

def make_arm(*, freeze_sha256, model_options=None):
    policy=EvaluationPolicy('bounded',False,False,freeze_sha256)
    async def runtime(*args,**kwargs):
        from railway_engine.runtime.loop.service import run_turn
        async for event in run_turn(*args,**kwargs,model_options=model_options,evaluation_policy=policy):
            yield event
    return runtime
