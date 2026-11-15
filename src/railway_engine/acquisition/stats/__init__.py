"""Checkpoint statistics: native series, exact decimals and immutable publication."""

from .adapter import StatisticsAdapter, register_sources
from .parser import (
    SchemaDrift,
    decode_window,
    map_value,
    parse_bytes,
    read_toc,
    reconcile,
    structure_codes,
)
from .service import (
    parse_capture,
    prepare_sources,
    publish_batch,
    register_processor,
    source_specs,
)

__all__ = [
    "SchemaDrift",
    "StatisticsAdapter",
    "decode_window",
    "map_value",
    "parse_bytes",
    "parse_capture",
    "prepare_sources",
    "publish_batch",
    "read_toc",
    "reconcile",
    "register_processor",
    "register_sources",
    "source_specs",
    "structure_codes",
]
