"""Host observation sink, delivered once when the planner terminates a turn."""
from copy import deepcopy


class ObservationSink:
    def __init__(self, callback=None):
        self.callback = callback
        self.delivered = False

    def __call__(self, record):
        if self.delivered:
            return
        self.delivered = True
        if self.callback is not None:
            self.callback(deepcopy(record))
