"""Trusted deployment gate; no model/user payload can enable native routing."""
import os


def enabled():
    return os.environ.get("RAIL_NATIVE_FORMATS_ENABLED") == "1"


def media_types():
    from .admission import FORMATS
    return {f.media_type for f in FORMATS}
