"""Five deterministic server presets and read-side widget materialization."""

from .compiler import (
    REGISTRY,
    choose_view,
    compile_view,
    materialize_snapshot,
    validate_spec,
)
from .markers import MARKERS

__all__ = [
    "MARKERS",
    "REGISTRY",
    "choose_view",
    "compile_view",
    "materialize_snapshot",
    "validate_spec",
]
