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
    period_from: str
    period_to: str
    frequency: str
    publisher_id: str | None
    recipe: str | None
    assumptions: tuple[str, ...]
    question: str | None


def candidate_projection(catalogue):
    fields = {
        "metrics": ("id", "metric_key", "label", "status"),
        "terms": ("term", "language", "target_kind", "target_key", "is_default", "status"),
        "bindings": ("id", "binding_key", "metric_id", "publisher_id", "publisher_label", "frequency", "status"),
    }
    return {kind: [{key: row[key] for key in keys if key in row}
                   for row in catalogue.get(kind, ()) if row.get("status") == "accepted"]
            for kind, keys in fields.items()}
