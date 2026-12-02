"""Open-ended requests from the UI, waiting for an agent (`common-ground poll`).

waiting -> working (an agent took it) -> answered (the agent replied).
In memory: requests last as long as the server.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import asdict, dataclass, field
from typing import Awaitable, Callable


@dataclass
class Request:
    id: str
    text: str
    node_id: str | None
    status: str = "waiting"
    replies: list[str] = field(default_factory=list)
    created: float = field(default_factory=time.time)

    def json(self) -> dict:
        return asdict(self)


class UnknownRequest(KeyError):
    pass


class RequestBoard:
    def __init__(self) -> None:
        self._requests: list[Request] = []
        self._changed = asyncio.Event()
        self.listening = 0

    def _notify(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()

    def all(self) -> list[Request]:
        return list(self._requests)

    def add(self, text: str, node_id: str | None) -> Request:
        req = Request(f"r{len(self._requests) + 1}", text, node_id)
        self._requests.append(req)
        self._notify()
        return req

    def reply(self, request_id: str, text: str) -> Request:
        req = next((r for r in self._requests if r.id == request_id), None)
        if req is None:
            raise UnknownRequest(request_id)
        req.replies.append(text)
        req.status = "answered"
        return req

    async def take(self, timeout: float, gone: Callable[[], Awaitable[bool]]) -> Request | None:
        """Oldest waiting request, or None after `timeout`. Stops early if the poller is `gone`."""
        deadline = time.monotonic() + timeout
        self.listening += 1
        try:
            while True:
                if await gone():
                    return None
                waiting = next((r for r in self._requests if r.status == "waiting"), None)
                if waiting:
                    waiting.status = "working"
                    return waiting
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                try:  # wake on a new request, or every 0.5 s to notice a poller that left
                    await asyncio.wait_for(self._changed.wait(), timeout=min(left, 0.5))
                except TimeoutError:
                    pass
        finally:
            self.listening -= 1
