"""Added isolation prefix disabled; planner statistics host checks retained.

Project/document prompt isolation and finalizers are retained when available.
Tool authorization, quote access, mutation admission and budgets are retained.
Edit drafts follow their separate schema-only path; lexical is a separate arm.
Planner statistics uses the shared typed compiler and host claim projection.
The historical optional-finalizer treatment is offline-only. See comparison scope.
"""
from railway_engine.runtime.loop.policy import EvaluationPolicy

def make_arm(*, freeze_sha256, model_options=None):
    policy=EvaluationPolicy('bounded',False,False,freeze_sha256)
    async def runtime(*args,**kwargs):
        from railway_engine.runtime.loop.service import run_turn
        async for event in run_turn(*args,**kwargs,model_options=model_options,evaluation_policy=policy):
            yield event
    return runtime
