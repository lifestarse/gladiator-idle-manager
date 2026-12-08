# Build: 2
"""Single-thread "latest snapshot wins" background worker.

Shared by the local async save (GameEngine.save_async) and the cloud upload
(CloudSaveManager.upload_save). Both persist a snapshot of the whole game
state, so when a new snapshot arrives while an older one is still queued,
the older one is already stale and is dropped instead of written.

Guarantees:
  * at most one job runs at a time — writes never overlap or finish out of
    order (overlapping cloud uploads used to create duplicate Drive files
    and could leave an older snapshot as the final one);
  * every submitted callback fires exactly once, with the result of the
    job run that covered its snapshot (its own or a newer one that
    replaced it);
  * the thread exits when idle and is re-spawned by the next submit().

The job reports failure through its return value. If it raises anyway
(an exception type it did not anticipate), the worker logs it and hands
`failure_result` to the callbacks instead, so the guarantees above still
hold. Callbacks run on the worker thread.
"""
import logging
import threading

_log = logging.getLogger(__name__)


class LatestOnlyWorker:
    def __init__(self, job, name, failure_result=None):
        self._job = job
        self._name = name
        self._failure_result = failure_result
        self._lock = threading.Lock()
        self._pending = None   # (payload, [callbacks]) | None
        self._thread = None

    def submit(self, payload, on_done=None):
        """Queue `payload` for the job; replaces a not-yet-started one."""
        with self._lock:
            callbacks = self._pending[1] if self._pending is not None else []
            if on_done is not None:
                callbacks.append(on_done)
            self._pending = (payload, callbacks)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name=self._name, daemon=True)
                self._thread.start()

    def _run(self):
        while True:
            with self._lock:
                pending = self._pending
                self._pending = None
                if pending is None:
                    self._thread = None
                    return
            payload, callbacks = pending
            try:
                result = self._job(payload)
            except Exception:
                # Thread boundary: an escaped exception would kill the
                # worker, skip every callback and strand a snapshot queued
                # meanwhile in _pending until the next submit().
                _log.exception("[%s] job failed", self._name)
                result = self._failure_result
            for cb in callbacks:
                try:
                    cb(result)
                except Exception as exc:
                    # Thread boundary: callbacks are caller code of any kind;
                    # one failing must not starve the rest or kill the worker
                    # while a newer snapshot is still queued.
                    _log.warning("[%s] on_done callback failed: %s", self._name, exc)
