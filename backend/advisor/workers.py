from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import BoundedSemaphore

from backend.core.runtime import budget

# Bound outstanding work even when a database driver ignores cancellation.
workers = ThreadPoolExecutor(max_workers=12)
slots_available = BoundedSemaphore(12)


def submit_read(fn, *args):
    if not budget().remaining() or not slots_available.acquire(False):
        return None
    try:
        task = workers.submit(copy_context().run, fn, *args)
    except RuntimeError:
        slots_available.release()
        raise
    task.add_done_callback(lambda _: slots_available.release())
    return task
