"""Temporal confirmation of live PPE violations (N hits in the last M frames).

Separates the layers the safety workflow needs:

  current-frame detections   what the model saw this frame (always reported)
  confirmed violations       a class seen in >= PPE_CONFIRM_HITS of the last
                             PPE_CONFIRM_WINDOW frames of one camera session
  persistent alerts/events   created only for confirmed violations, then kept
                             until a human resolves them

A confirmed violation is persisted as an event + alert, so a later frame that
misses the person NEVER erases it (alerts are only closed by people). State is
in-memory per process (the API runs a single worker); it resets after
SESSION_TTL_SECONDS of silence and is bounded, so it cannot grow without limit.
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict, deque

from app.core.config import settings

SESSION_TTL_SECONDS = 30.0
MAX_SESSIONS = 500

_lock = threading.Lock()
_sessions: "OrderedDict[str, tuple[float, deque[frozenset[str]]]]" = OrderedDict()


def update(session_key: str, violation_classes: set[str], *, now: float | None = None) -> set[str]:
    """Record this frame's violation classes; return the classes now CONFIRMED."""
    hits_needed = max(1, int(settings.PPE_CONFIRM_HITS))
    window = max(hits_needed, int(settings.PPE_CONFIRM_WINDOW))
    if hits_needed == 1:
        return set(violation_classes)          # confirmation disabled
    t = time.monotonic() if now is None else now
    with _lock:
        last, history = _sessions.get(session_key, (0.0, deque(maxlen=window)))
        if t - last > SESSION_TTL_SECONDS:
            history = deque(maxlen=window)      # stale session: start over
        if history.maxlen != window:
            history = deque(history, maxlen=window)
        history.append(frozenset(violation_classes))
        _sessions[session_key] = (t, history)
        _sessions.move_to_end(session_key)
        while len(_sessions) > MAX_SESSIONS:
            _sessions.popitem(last=False)
        return {c for c in violation_classes if sum(c in frame for frame in history) >= hits_needed}


def reset(session_key: str | None = None) -> None:
    """Forget one session (or all). Used by tests and 'Reset session'."""
    with _lock:
        if session_key is None:
            _sessions.clear()
        else:
            _sessions.pop(session_key, None)
