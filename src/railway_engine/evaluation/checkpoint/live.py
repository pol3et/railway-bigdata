"""Opt-in composition of qualified, capped runtime arms. No credential arguments."""
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from importlib.util import find_spec
import os
from psycopg.conninfo import conninfo_to_dict
from .contracts import load_json
from .runner import validate_suite
from .types import TrialIdentity

LANE_CAP_MICRO_USD=200000
DATABASE_NAMES=('RAIL_EVAL_API_DATABASE_URL','RAIL_EVAL_DATABASE_URL','RAIL_EVAL_EVIDENCE_DATABASE_URL',
                'RAIL_API_DATABASE_URL','RAIL_EVIDENCE_DATABASE_URL','RAIL_WORKSPACE_DATABASE_URL')

@dataclass(frozen=True)
class LiveConfiguration:
    profile: str
    qualification: Path
    budget: int
    run_budget: int
    experiment_id: str

    def options_for(self,identity):
        from railway_engine.runtime.loop.ports import ModelOptions
        return ModelOptions(self.profile,self.qualification,dict(budget_scope='b-eval-close:'+self.experiment_id,
            scope_cap_micro_usd=self.budget,run_cap_micro_usd=self.run_budget),TrialIdentity(**identity).digest)

    @asynccontextmanager
    async def arm_factory(self,arm,identity,context):
        from railway_engine.runtime.loop.service import run_turn
        options=self.options_for(identity)
        if arm=='engine':
            async def runtime(*args,**kwargs):
                async for event in run_turn(*args,**kwargs,model_options=options):yield event
            yield runtime
        else:
            raise ValueError('unavailable evaluation arm')


def preflight(suite,*,profile,budget,run_budget,qualification,environ=None):
    validate_suite(suite)
    if type(budget) is not int or type(run_budget) is not int or not 1<=run_budget<=budget<=LANE_CAP_MICRO_USD:
        raise ValueError('explicit budget requires 1 <= run budget <= total budget <= 200000')
    if profile not in ('hosted','course'):raise ValueError('explicit hosted or course profile required')
    env=dict(os.environ if environ is None else environ)
    required=DATABASE_NAMES+('RAIL_MODEL_SOURCE_ID','RAIL_RAW_ROOT','RAIL_EVIDENCE_URL','RAIL_WORKSPACE_URL')
    if profile=='hosted':required+=('RAIL_HOSTED_ENV_FILE','RAIL_HOSTED_MODEL','RAIL_HOSTED_REASONING_EFFORT')
    elif not env.get('RAIL_COURSE_ENV_FILE'):required+=('RAIL_COURSE_BASE_URL','RAIL_COURSE_MODEL','RAIL_COURSE_API_KEY','RAIL_COURSE_INPUT_TOKEN_UPPER_BOUND')
    missing=[name for name in required if not env.get(name)]
    if missing:raise RuntimeError('missing '+', '.join(missing))
    identities=[]
    for name in DATABASE_NAMES:
        d=conninfo_to_dict(env[name]);dbname=d.get('dbname','')
        if not dbname.startswith(('rail_test_','rail_eval_')):raise ValueError('live requires a dedicated evaluation database')
        identities.append((d.get('host',''),d.get('port','5432'),dbname))
    if len(set(identities))!=1:raise ValueError('live database endpoints differ')
    if qualification is None or not Path(qualification).is_file():raise RuntimeError('public model qualification required')
    record=load_json(Path(qualification))
    from railway_engine.models.composition import resolve_profile
    if profile=='hosted':
        for key in ('RAIL_HOSTED_API_KEY','OPENAI_KEY','OPENAI_API_KEY'):env.pop(key,None)
    try:selected=resolve_profile(env,profile_name=profile,record=record)
    except Exception as exc:raise RuntimeError('model qualification does not match explicit profile') from exc
    model=selected.model_id;effort=selected.reasoning_effort
    if profile=='hosted' and (model!='gpt-6-luna' or effort!='low'):raise ValueError('hosted evaluation requires gpt-6-luna low')
    if record.get('outcomes',{}).get('tool_calling') is not True:raise RuntimeError('model qualification lacks tool calling')
    for arm in suite['arms']:
        declared=arm.get('model')
        if isinstance(declared,dict):
            if declared.get('profile',profile)!=profile or declared.get('reasoning_effort',effort)!=effort:raise ValueError('suite model profile differs')
            declared=declared.get('model_id')
        if declared!=model:raise ValueError('suite model differs from qualified profile')
    if any(a['id'] not in ('engine','lexical') for a in suite['arms']):raise ValueError('unsupported live arm')
    if any(not c['human_confirmed'] for c in suite['cases']):raise ValueError('live cases require independent confirmation')
    return LiveConfiguration(profile,Path(qualification),budget,run_budget,suite['experiment_id'])


def require_dependencies(suite):
    modules=['railway_engine.models.composition']
    if any(arm['id']=='lexical' for arm in suite['arms']):modules.append('railway_engine.evaluation.arms.lexical')
    for module in modules:
        try:available=find_spec(module) is not None
        except ModuleNotFoundError:available=False
        if not available:raise RuntimeError('missing approved live dependency: '+module)
