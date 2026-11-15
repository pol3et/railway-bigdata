"""ST consumes the typed engine turn port without admitting another run."""
from collections.abc import AsyncIterator
from typing import Protocol
import asyncio
from railway_engine.contracts import RequestContext, StreamChatRequest, StreamEvent

class Turn(Protocol):
    def __call__(self, workspace_id: str, conversation_id: str, user_message: StreamChatRequest, *,
                 context: RequestContext, cancel: asyncio.Event, deadline: float) -> AsyncIterator[StreamEvent]: ...
