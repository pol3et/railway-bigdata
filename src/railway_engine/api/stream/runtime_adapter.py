"""The only import boundary between ST and the live runtime."""
import importlib

class RuntimeUnavailable(RuntimeError):
    pass

def select_runtime(mode):
    if mode == 'scripted':
        from .scripted import run_turn
        return run_turn
    if mode != 'engine':
        raise ValueError('Unknown RAIL_RUNTIME')
    try:
        return importlib.import_module('railway_engine.runtime.loop').run_turn
    except ModuleNotFoundError as exc:
        if exc.name in ('railway_engine.runtime', 'railway_engine.runtime.loop'):
            raise RuntimeUnavailable('RUNTIME_NOT_INSTALLED') from exc
        raise
