"""W can attach complete tool repairs to the shared refusal vocabulary."""

from railway_engine.calculations import CalculationError


class EditError(CalculationError):
    def __init__(self, code, message, *, repair=None, **kwargs):
        super().__init__(code, message, **kwargs)
        self.repair = repair

    def as_dict(self):
        return super().as_dict() | {"repair": self.repair}
