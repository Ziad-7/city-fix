"""Per-user sliding-window rate limits.

Single-process only: counters live in this worker's memory, so several workers each allow the limit.
Documented as such in docs/agent-status.md; replace with a shared store before multi-worker use.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException

_LOCK = threading.Lock()
_HITS: dict[tuple[str, str], deque] = defaultdict(deque)
LIMITS = {
    "run": (10, 60.0),
    "explain": (6, 60.0),
    "assistant": (12, 60.0),
    "scenario": (6, 60.0),
    "report": (4, 60.0),
    "ask": (10, 60.0),
    "update": (8, 60.0),
}


def check(user_id: str, bucket: str) -> None:
    limit, window = LIMITS[bucket]
    now = time.monotonic()
    with _LOCK:
        hits = _HITS[(user_id, bucket)]
        while hits and now - hits[0] > window:
            hits.popleft()
        if len(hits) >= limit:
            raise HTTPException(429, "rate limit reached; try again shortly")
        hits.append(now)


def reset() -> None:
    with _LOCK:
        _HITS.clear()
