"""Trusted read selectors shared by statistics and evidence consumers."""
from dataclasses import dataclass


class ScopeError(ValueError):
    def __init__(self, code, message="Rephrase with one measure, explicit countries and one native period range."):
        self.code = code
        super().__init__(message)


class MissingScope(ScopeError):
    """Missing request slots are questions, not statements about coverage."""

    def __init__(self, field):
        self.field = field
        super().__init__('REQUEST_SCOPE_UNRESOLVED', f'Which {field} should I use?')


@dataclass(frozen=True)
class StatisticsReadSpec:
    metric_id: str
    geos: tuple[str, ...]
    period_from: str | None
    period_to: str | None
    frequency: str | None
    publisher_id: str | None
    recipe: str | None
    assumptions: tuple[str, ...]
    question: str | None
