"""Only empty conversations and explicitly versioned statistics seeds can reset."""
from jsonschema import ValidationError
from railway_engine.calculations.contracts import validator
from .contracts import load_json

class ResetUnsupported(ValueError):
    pass


def seed_recipe(state):
    try:
        if state.get('reset_recipe')!='fresh-conversation' or state['history'] or len(state['widgets'])>1:
            raise ValueError()
        if not state['widgets']:return None
        widget=state['widgets'][0]
        if widget['version']!=1 or not widget['alias']:raise ValueError()
        seed=load_json(widget['state_json'])
        if set(seed)!={'schema_version','query','render'} or seed['schema_version']!='railway-widget-seed-v1':raise ValueError()
        validator('tools/stats_query.model.schema.json').validate(seed['query'])
        if 'handle' in seed['render']:raise ValueError()
        validator('tools/render_widget.model.schema.json').validate(seed['render'] | {'handle':'validated-at-setup'})
        return seed
    except (KeyError,TypeError,ValueError,ValidationError):
        raise ResetUnsupported('RESET_UNSUPPORTED: expected empty history and at most one version-1 statistics seed') from None


async def reset_state(store,state,*,corpus):
    seed=seed_recipe(state)
    if seed is None:return await store.empty_conversation(),[],{}
    context,selection,ident=await store.seed_widget(seed,corpus)
    return context,[selection],{ident:state['widgets'][0]['alias']}
