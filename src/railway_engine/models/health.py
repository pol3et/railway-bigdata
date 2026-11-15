"""Health signals for the host's between-task profile selection."""
from collections import deque
from dataclasses import dataclass, field
import math
import time


@dataclass
class Health:
    baseline_ttft_ms: float | None = None
    failures: int = 0
    retry_at: float = 0
    timeouts: deque = field(default_factory=deque)
    ttfts: deque = field(default_factory=lambda: deque(maxlen=10))

    def record(self, *, ok, timeout=False, ttft=None, now=None):
        now = time.monotonic() if now is None else now
        self.failures = 0 if ok else self.failures+1
        if timeout:
            self.timeouts.append(now)
        while self.timeouts and self.timeouts[0] < now-60:
            self.timeouts.popleft()
        if ttft is not None:
            self.ttfts.append(ttft)
        slow = (len(self.ttfts) == 10 and self.baseline_ttft_ms is not None
                and sorted(self.ttfts)[math.ceil(.95*len(self.ttfts))-1] > 3*self.baseline_ttft_ms)
        if self.failures >= 3 or len(self.timeouts) >= 2 or slow:
            self.retry_at = now+120

    def available(self, now=None):
        return (time.monotonic() if now is None else now) >= self.retry_at
