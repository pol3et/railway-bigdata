"""Same runtime/tools/budgets; source isolation and factual answer checks ablated."""
from railway_engine.runtime.loop.policy import EvaluationPolicy

def make_arm(*, freeze_sha256, model_options=None):
    policy=EvaluationPolicy('bounded',False,False,freeze_sha256)
    async def runtime(*args,**kwargs):
        from railway_engine.runtime.loop.service import run_turn
        async for event in run_turn(*args,**kwargs,model_options=model_options,evaluation_policy=policy):
            yield event
    return runtime
