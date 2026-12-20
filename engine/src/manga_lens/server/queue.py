"""Priority queue with one worker (the GPU runs one page at a time).

Priority 0 is a page the user is looking at, 1 is a prefetch. Identical pages (same cache key) share one job; every
request has an id and can be cancelled. A running prefetch yields to a waiting visible page: its ``cancelled()``
turns True, the engine stops at the next check, and the prefetch goes back to the queue.
"""
from __future__ import annotations

import heapq
import itertools
import threading

from ..types import Cancelled

MAX_REQUEUES = 3


class QueueFull(Exception):
    pass


class DuplicateId(Exception):
    pass


class Subscription:

    def __init__(self, id_: str):
        self.id = id_
        self.event = threading.Event()
        self.result = None
        self.error: BaseException | None = None

    def wait(self, timeout: float | None = None) -> bool:
        return self.event.wait(timeout)

    def get(self):
        if self.error is not None:
            raise self.error
        return self.result

    def _resolve(self, result=None, error=None):
        self.result, self.error = result, error
        self.event.set()


class _Job:
    def __init__(self, key, priority, payload):
        self.key = key
        self.priority = priority
        self.payload = payload
        self.subs: dict[str, Subscription] = {}
        self.status = "waiting"
        self.entry = None
        self.requeues = 0
        self.yielded = False


class JobQueue:
    def __init__(self, process, max_jobs: int = 256):
        self._process = process
        self.max_jobs = max_jobs
        self._cv = threading.Condition()
        self._heap: list = []
        self._seq = itertools.count()
        self._jobs: dict[str, _Job] = {}
        self._ids: dict[str, tuple[_Job, Subscription]] = {}
        self._closed = False
        self._thread = threading.Thread(target=self._loop, name="engine-queue", daemon=True)
        self._thread.start()


    def submit(self, id_: str, key: str, priority: int, payload) -> Subscription:
        with self._cv:
            if self._closed:
                raise RuntimeError("queue closed")
            if id_ in self._ids:
                raise DuplicateId(id_)
            t = self._jobs.get(key)
            if t is None:
                if len(self._jobs) >= self.max_jobs:
                    raise QueueFull()
                t = _Job(key, priority, payload)
                self._jobs[key] = t
                self._enqueue(t)
            elif priority < t.priority:
                t.priority = priority
                if t.status == "waiting":
                    self._enqueue(t)
            sub = Subscription(id_)
            t.subs[id_] = sub
            self._ids[id_] = (t, sub)
            self._cv.notify()
            return sub

    def cancel(self, id_: str) -> bool:
        with self._cv:
            pair = self._ids.pop(id_, None)
            if pair is None:
                return False
            t, sub = pair
            t.subs.pop(id_, None)
            sub._resolve(error=Cancelled("request cancelled"))
            if not t.subs and t.status == "waiting":
                t.status = "dead"
                t.payload = None
                if self._jobs.get(t.key) is t:
                    del self._jobs[t.key]
            return True

    def pending(self) -> int:
        with self._cv:
            return sum(1 for t in self._jobs.values() if t.status == "waiting")

    def active(self) -> int:
        with self._cv:
            return len(self._ids)

    def close(self, timeout: float = 5.0) -> None:
        with self._cv:
            self._closed = True
            for _job, sub in list(self._ids.values()):
                sub._resolve(error=RuntimeError("queue closed"))
            self._ids.clear()
            self._cv.notify_all()
        self._thread.join(timeout)


    def _should_stop(self, t: _Job) -> bool:
        """True when the running job has no subscriber left, the queue closed, or a visible page is waiting for it."""
        with self._cv:
            if not t.subs or self._closed:
                return True
            if t.priority > 0 and any(j.status == "waiting" and j.priority == 0 for j in self._jobs.values()):
                t.yielded = True
                return True
            return False

    def _enqueue(self, t: _Job) -> None:
        t.entry = (t.priority, next(self._seq))
        heapq.heappush(self._heap, (t.entry[0], t.entry[1], t))

    def _next_job(self):
        while True:
            if self._closed:
                return None
            while self._heap:
                prio, seq, t = heapq.heappop(self._heap)
                if t.status == "waiting" and t.entry == (prio, seq):
                    return t
            self._cv.wait()

    def _loop(self) -> None:
        while True:
            with self._cv:
                t = self._next_job()
                if t is None:
                    return
                t.status = "running"
            result, error = None, None
            try:
                result = self._process(t.payload, lambda t=t: self._should_stop(t))
            except Exception as e:
                error = e
            except BaseException as e:      # the worker must outlive anything but a request to exit
                error = RuntimeError(f"the engine raised {type(e).__name__}")
                if isinstance(e, SystemExit):
                    self._finish(t, result, error)
                    return
            with self._cv:
                if isinstance(error, Cancelled) and t.subs and not self._closed and (
                        t.yielded or t.requeues < MAX_REQUEUES):
                    if not t.yielded:
                        t.requeues += 1
                    t.yielded = False
                    t.status = "waiting"
                    self._enqueue(t)
                    continue
                self._finish_locked(t, result, error)

    def _finish(self, t: _Job, result, error) -> None:
        with self._cv:
            self._finish_locked(t, result, error)

    def _finish_locked(self, t: _Job, result, error) -> None:
        for sub in list(t.subs.values()):
            self._ids.pop(sub.id, None)
            sub._resolve(result=result, error=error)
        t.subs.clear()
        t.status = "done"
        t.payload = None
        if self._jobs.get(t.key) is t:
            del self._jobs[t.key]
