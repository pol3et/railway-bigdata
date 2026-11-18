from datetime import UTC, datetime, timedelta
from tests.engine.BT.fixtures import QUESTION as LONG_QUESTION

QUESTION = LONG_QUESTION.replace('2023', '2014')


def expiry():
    return (datetime.now(UTC) + timedelta(seconds=60)).isoformat()


def read_spec(**changes):
    from railway_engine.statistics.types import StatisticsReadSpec
    values=dict(metric_id='rail.passenger_km',geos=('HU','AT'),period_from='2010',period_to='2014',
        frequency='A',publisher_id=None,recipe='difference',assumptions=(),question=QUESTION)
    return StatisticsReadSpec(**(values|changes))


def ask_value(*,geos=('HU','AT'),first='2010',last='2014',metric='rail.passenger_km',frequency='A'):
    from tests.engine.AP.fixtures import ask
    value=ask(2)
    value.update(measures=[{'metric':metric,'from':{'heard':metric}}],
        geos=[{'id':g,'from':{'heard':g}} for g in geos],geo_set=None,highlight=[],
        period={'from':first,'to':last,'origin':{'heard':first}},
        frequency={'value':frequency,'origin':{'default':'frequency.annual'} if frequency=='A' else {'heard':'Q'}},
        steps=[] if first==last else [{'op':'change.diff','from':first,'to':last,'by':'geo'}],
        outputs=[{'show':'series'}] if first==last else [{'show':'series'},{'show':'step','step':0}])
    return value


def trusted(value):
    return {'fixture.interpretation':[m['metric'] for m in value['measures']]+[g['id'] for g in value['geos']]
        +[value['frequency']['value']]+([value['publisher']['id']] if value['publisher'] else [])}


def policy():
    from railway_engine.skills.registry import default_registry
    from railway_engine.runtime.loop.planning import policy_for
    from types import SimpleNamespace
    return policy_for(SimpleNamespace(skill=default_registry().skills['statistics']))


def question_for(value):
    return ' '.join([m['metric'] for m in value['measures']]+[g['id'] for g in value['geos']]
        +[str(value['period'].get('from') or 'over years'),str(value['period'].get('to') or ''),value['frequency']['value']])


def freeze_planned(db,context,value=None,*,expires_at=None,cancel=None,question=None):
    from railway_engine.ask.runtime import planning_context,compile_statistics
    value=value or ask_value()
    options=dict(expires_at=expires_at or expiry(),cancel=cancel)
    catalogue=planning_context(db,context,**options)
    return compile_statistics(db,context,catalogue,value,question=question or question_for(value),
        trusted_context=trusted(value),skill=policy(),**options)
