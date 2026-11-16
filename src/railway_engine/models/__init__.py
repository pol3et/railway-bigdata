"""Shared model gateway; callers supply a pinned, qualified profile per task."""
from importlib import import_module

_EXPORTS = dict(Gateway='gateway', Health='health', PostgresLedger='ledger', qualify='qualification',
    ModelUnavailable='settings', Profile='settings', Settings='settings', load_settings='settings', select_profile='settings')


def __getattr__(name):
    if name not in _EXPORTS:
        raise AttributeError(name)
    value = getattr(import_module('.' + _EXPORTS[name], __name__), name)
    globals()[name] = value
    return value

__all__ = ['Gateway','Health','PostgresLedger','qualify','ModelUnavailable','Profile','Settings','load_settings','select_profile']
