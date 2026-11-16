"""W can attach complete tool repairs to the shared refusal vocabulary."""

from railway_engine.calculations import CalculationError


def control_result(result, kind):
    """Keep refusal codes/fields while explaining validation in control terms."""
    if result["ok"] or result["code"] not in (
        "INVALID_ARGUMENT", "VIEW_INCOMPATIBLE", "PRESET_NOT_LISTED"
    ):
        return result
    label, field = ("view", "preset") if kind == "view" else ("base period", "base_period")
    return result | {
        "message": f"This {label} is not available for this widget.",
        "field": result["field"] or field,
    }


class EditError(CalculationError):
    def __init__(self, code, message, *, repair=None, **kwargs):
        super().__init__(code, message, **kwargs)
        self.repair = repair

    def as_dict(self):
        return super().as_dict() | {"repair": self.repair}
