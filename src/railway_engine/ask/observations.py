"""Host observation sink, delivered once when the planner terminates a turn."""
from copy import deepcopy
from collections.abc import Callable
from railway_engine.contracts.generated import TurnObservation

ObservationCallback = Callable[[TurnObservation], None]


class ObservationSink:
    def __init__(self, callback: ObservationCallback | None = None):
        self.callback = callback
        self.delivered = False

    def __call__(self, record: TurnObservation) -> None:
        if self.delivered:
            return
        self.delivered = True
        if self.callback is not None:
            self.callback(deepcopy(record))
