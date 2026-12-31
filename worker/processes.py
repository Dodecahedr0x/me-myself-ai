"""The running agent CLIs and task commands, stopped together when the app quits."""

import contextlib
import os
import signal
import threading

from .errors import WorkerStopped


# Process groups of running agents and task commands, stopped together when the app quits.
_running = set()
_running_lock = threading.Lock()
stopping = threading.Event()


@contextlib.contextmanager
def _tracked(process):
    with _running_lock:
        if stopping.is_set():
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
        _running.add(process.pid)
    try:
        yield
    except Exception as exc:
        if stopping.is_set():
            raise WorkerStopped("The app quit while this was running.") from exc
        raise
    finally:
        with _running_lock:
            _running.discard(process.pid)
    if stopping.is_set():
        raise WorkerStopped("The app quit while this was running.")


def stop_all():
    """Stop every running agent and task command now. See desktop-runtime.md."""
    with _running_lock:
        stopping.set()
        for pid in list(_running):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pid, signal.SIGKILL)
