"""Guard refusals use the frozen WidgetError envelope."""


class CalculationError(ValueError):
    def __init__(
        self, code, message, *, field=None, item_id=None, allowed_values=(), ask=None
    ):
        super().__init__(message)
        self.code, self.field, self.item_id = code, field, item_id
        self.allowed_values, self.ask = list(allowed_values), ask

    def as_dict(self):
        return {
            "ok": False,
            "code": self.code,
            "item_id": self.item_id,
            "field": self.field,
            "message": str(self),
            "allowed_values": self.allowed_values,
            "repair": None,
            "ask": self.ask,
            "retryable": self.code == "TIMEOUT",
        }
