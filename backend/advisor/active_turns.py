"""In-process cancellation for the single-worker deployment."""

from threading import Lock

from backend.core.runtime import Budget

type Key = tuple[int, str, str, str]
_running: dict[Key, Budget] = {}
_lock = Lock()


def start(key: Key, limit: Budget) -> None:
    with _lock:
        _running[key] = limit


def finish(key: Key) -> None:
    with _lock:
        _running.pop(key, None)


def stop(key: Key) -> bool:
    with _lock:
        limit = _running.get(key)
    if limit is None:
        return False
    # Serialize the cancellation acknowledgement with the chat CAS commit.
    with limit.lock:
        limit.cancelled.set()
    return True
