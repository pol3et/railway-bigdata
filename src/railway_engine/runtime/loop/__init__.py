"""Cancellable turn port. The caller owns run admission and event durability."""
from importlib import import_module


def __getattr__(name):
    if name not in __all__:
        raise AttributeError(name)
    value = getattr(import_module('.service' if name == 'run_turn' else '.ports', __name__), name)
    globals()[name] = value
    return value

__all__ = ["run_turn", "TurnFailure"]
