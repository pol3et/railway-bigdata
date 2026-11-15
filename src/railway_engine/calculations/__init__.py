"""Exact calculations over resolved immutable result handles; no canonical writes."""

from .core import Executor, Source, result_hashes
from .errors import CalculationError

__all__ = ["CalculationError", "Executor", "Source", "result_hashes"]
