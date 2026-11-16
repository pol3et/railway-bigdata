"""Inspect real live-loop requests at the scripted model boundary."""
import asyncio
from copy import deepcopy

from railway_engine.runtime.loop.policy import ISOLATION
from tests.engine.RL.support import Scripted, exercise


def test_live_statistics_isolates_sources_on_every_model_request(db, ctx, monkeypatch):
    captures = []
    complete = Scripted.complete

    def capture(self, role, messages, *args, **kwargs):
        captures.append(deepcopy(messages))
        return complete(self, role, messages, *args, **kwargs)

    monkeypatch.setattr(Scripted, "complete", capture)
    events = asyncio.run(exercise(db, ctx))

    assert events[-1]["data"]["status"] == "completed"
    assert len(captures) > 1
    assert any(message["role"] == "tool" for message in captures[-1])
    for messages in captures:
        assert messages[0] == {"role": "system", "content": ISOLATION}
        assert sum(message.get("content") == ISOLATION for message in messages) == 1
