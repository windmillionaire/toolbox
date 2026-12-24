from __future__ import annotations

import asyncio
from typing import Any


class TripEventHub:
    """In-process pub/sub fan-out for live multi-user trip SSE sync."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[tuple[str, dict[str, Any]]]]] = {}

    def subscribe(self, trip_id: str) -> asyncio.Queue[tuple[str, dict[str, Any]]]:
        q: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue(maxsize=128)
        self._subscribers.setdefault(trip_id, set()).add(q)
        return q

    def unsubscribe(self, trip_id: str, queue: asyncio.Queue[tuple[str, dict[str, Any]]]) -> None:
        subs = self._subscribers.get(trip_id)
        if not subs:
            return
        subs.discard(queue)
        if not subs:
            self._subscribers.pop(trip_id, None)

    def publish(self, trip_id: str, event_type: str, payload: dict[str, Any]) -> None:
        subs = self._subscribers.get(trip_id)
        if not subs:
            return
        for q in list(subs):
            try:
                q.put_nowait((event_type, payload))
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    q.put_nowait((event_type, payload))
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass
