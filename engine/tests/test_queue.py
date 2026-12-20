"""Job queue: priorities, deduplication, cancellation, requeueing."""
import threading
import time
import unittest

from manga_lens.server.queue import DuplicateId, JobQueue, QueueFull
from manga_lens.types import Cancelled

T = 10


class Bench:

    def __init__(self):
        self.order = []
        self.started = {}
        self.release_ev = {}
        self.cancel_seen = {}
        self.calls = []

    def event(self, d, name):
        return d.setdefault(name, threading.Event())

    def __call__(self, payload, cancelled):
        self.order.append(payload)
        self.calls.append(payload)
        self.event(self.started, payload).set()
        if payload in self.release_ev or payload.startswith("blocker") or payload.startswith("waiter"):
            ev = self.event(self.release_ev, payload)
            while not ev.wait(0.005):
                if cancelled():
                    self.event(self.cancel_seen, payload).set()
                    raise Cancelled("c")
        if payload.startswith("fail"):
            raise RuntimeError("boom")
        return "r:" + payload


class TestQueue(unittest.TestCase):
    def setUp(self):
        self.b = Bench()
        self.queue = JobQueue(self.b)
        self.addCleanup(self.queue.close)

    def occupy(self):
        s = self.queue.submit("b", "blocker", 0, "blocker")
        self.assertTrue(self.b.event(self.b.started, "blocker").wait(T))
        return s

    def release(self, name="blocker"):
        self.b.event(self.b.release_ev, name).set()

    def test_a_job_returns_its_result(self):
        s = self.queue.submit("1", "a", 0, "a")
        self.assertTrue(s.wait(T))
        self.assertEqual(s.get(), "r:a")
        self.assertEqual(self.queue.active(), 0)

    def test_priority_then_arrival_order(self):
        self.occupy()
        subs = []
        for i, (name, prio) in enumerate([("p1a", 1), ("p1b", 1), ("p0a", 0), ("p1c", 1), ("p0b", 0)]):
            subs.append(self.queue.submit(str(i), name, prio, name))
        self.assertEqual(self.queue.pending(), 5)
        self.release()
        for s in subs:
            self.assertTrue(s.wait(T))
        self.assertEqual(self.b.order, ["blocker", "p0a", "p0b", "p1a", "p1b", "p1c"])

    def test_raising_a_priority_does_not_duplicate_the_job(self):
        self.occupy()
        a = self.queue.submit("1", "x", 1, "x")
        self.queue.submit("2", "y", 1, "y")
        c = self.queue.submit("3", "z", 1, "z")
        self.assertEqual(self.queue.pending(), 3)
        a0 = self.queue.submit("4", "z", 0, "z")
        self.assertEqual(self.queue.pending(), 3)
        self.release()
        for s in (a, c, a0):
            self.assertTrue(s.wait(T))
        self.assertEqual(self.b.order, ["blocker", "z", "x", "y"])
        self.assertEqual(self.b.calls.count("z"), 1)
        self.assertEqual(c.get(), "r:z")
        self.assertEqual(a0.get(), "r:z")

    def test_a_later_less_urgent_request_does_not_delay_the_job(self):
        self.occupy()
        self.queue.submit("1", "x", 1, "x")
        s0 = self.queue.submit("2", "z", 0, "z")
        self.queue.submit("3", "z", 1, "z")
        self.release()
        self.assertTrue(s0.wait(T))
        self.assertEqual(self.b.order[:2], ["blocker", "z"])

    def test_identical_requests_share_one_result(self):
        self.occupy()
        s1 = self.queue.submit("1", "k", 0, "k")
        s2 = self.queue.submit("2", "k", 0, "k")
        self.assertIsNot(s1, s2)
        self.release()
        self.assertTrue(s1.wait(T) and s2.wait(T))
        self.assertEqual((s1.get(), s2.get()), ("r:k", "r:k"))
        self.assertEqual(self.b.calls.count("k"), 1)

    def test_a_request_can_join_a_running_job(self):
        s1 = self.queue.submit("1", "waiter1", 0, "waiter1")
        self.assertTrue(self.b.event(self.b.started, "waiter1").wait(T))
        s2 = self.queue.submit("2", "waiter1", 1, "waiter1")
        self.release("waiter1")
        self.assertTrue(s1.wait(T) and s2.wait(T))
        self.assertEqual(s2.get(), "r:waiter1")
        self.assertEqual(self.b.calls.count("waiter1"), 1)

    def test_cancelling_a_waiting_request_leaves_the_others(self):
        self.occupy()
        s1 = self.queue.submit("1", "k", 0, "k")
        s2 = self.queue.submit("2", "k", 0, "k")
        self.assertTrue(self.queue.cancel("1"))
        self.assertTrue(s1.wait(T))
        with self.assertRaises(Cancelled):
            s1.get()
        self.assertFalse(s2.event.is_set())
        self.release()
        self.assertTrue(s2.wait(T))
        self.assertEqual(s2.get(), "r:k")

    def test_cancelling_the_only_waiting_subscriber_removes_the_job(self):
        self.occupy()
        s = self.queue.submit("1", "k", 0, "k")
        self.assertTrue(self.queue.cancel("1"))
        self.assertEqual(self.queue.pending(), 0)
        self.assertFalse(self.queue.cancel("1"))
        other = self.queue.submit("2", "other", 0, "other")
        self.release()
        self.assertTrue(other.wait(T))
        self.assertNotIn("k", self.b.calls)
        with self.assertRaises(Cancelled):
            s.get()

    def test_cancelling_a_running_job_aborts_it_without_blocking_the_queue(self):
        s = self.queue.submit("1", "waiter1", 0, "waiter1")
        self.assertTrue(self.b.event(self.b.started, "waiter1").wait(T))
        sig = self.queue.submit("2", "next", 0, "next")
        self.assertTrue(self.queue.cancel("1"))
        self.assertTrue(self.b.event(self.b.cancel_seen, "waiter1").wait(T))
        self.assertTrue(sig.wait(T))
        self.assertEqual(sig.get(), "r:next")
        with self.assertRaises(Cancelled):
            s.get()

    def test_cancelling_one_of_two_subscribers_keeps_the_job_running(self):
        self.queue.submit("1", "waiter1", 0, "waiter1")
        self.assertTrue(self.b.event(self.b.started, "waiter1").wait(T))
        s2 = self.queue.submit("2", "waiter1", 0, "waiter1")
        self.queue.cancel("1")
        self.release("waiter1")
        self.assertTrue(s2.wait(T))
        self.assertEqual(s2.get(), "r:waiter1")
        self.assertFalse(self.b.event(self.b.cancel_seen, "waiter1").is_set())

    def test_a_new_subscriber_after_a_cancel_requeues_the_job(self):

        gate, seen = threading.Event(), threading.Event()
        calls = []

        def slow(payload, cancelled):
            calls.append(payload)
            if len(calls) == 1:
                seen.set()
                gate.wait(T)
                raise Cancelled("c")
            return "ok"

        queue = JobQueue(slow)
        self.addCleanup(queue.close)
        queue.submit("1", "k", 0, "k")
        self.assertTrue(seen.wait(T))
        queue.cancel("1")
        s2 = queue.submit("2", "k", 0, "k")
        gate.set()
        self.assertTrue(s2.wait(T))
        self.assertEqual(s2.get(), "ok")
        self.assertEqual(len(calls), 2)

    def test_an_error_reaches_every_subscriber_and_the_queue_continues(self):
        self.occupy()
        s1 = self.queue.submit("1", "fail1", 0, "fail1")
        s2 = self.queue.submit("2", "fail1", 0, "fail1")
        s3 = self.queue.submit("3", "fine", 1, "fine")
        self.release()
        for s in (s1, s2, s3):
            self.assertTrue(s.wait(T))
        for s in (s1, s2):
            with self.assertRaises(RuntimeError):
                s.get()
        self.assertEqual(s3.get(), "r:fine")

    def test_duplicate_ids_and_a_full_queue_are_rejected(self):
        queue = JobQueue(self.b, max_jobs=2)
        self.addCleanup(queue.close)
        queue.submit("1", "blocker", 0, "blocker")
        self.assertTrue(self.b.event(self.b.started, "blocker").wait(T))
        queue.submit("2", "x", 0, "x")
        with self.assertRaises(DuplicateId):
            queue.submit("2", "y", 0, "y")
        with self.assertRaises(QueueFull):
            queue.submit("3", "y", 0, "y")
        queue.submit("4", "x", 0, "x")
        self.release()

    def test_an_id_can_be_reused_after_it_finished(self):
        s = self.queue.submit("1", "a", 0, "a")
        self.assertTrue(s.wait(T))
        s = self.queue.submit("1", "b", 0, "b")
        self.assertTrue(s.wait(T))
        self.assertEqual(s.get(), "r:b")

    def test_close_releases_the_waiting_requests(self):
        queue = JobQueue(self.b)
        s = queue.submit("1", "blocker", 0, "blocker")
        self.assertTrue(self.b.event(self.b.started, "blocker").wait(T))
        s2 = queue.submit("2", "x", 0, "x")
        queue.close()
        self.assertTrue(s.wait(T) and s2.wait(T))
        with self.assertRaises(RuntimeError):
            s2.get()


if __name__ == "__main__":
    unittest.main()


class TestPreemption(unittest.TestCase):
    def setUp(self):
        self.b = Bench()
        self.queue = JobQueue(self.b)
        self.addCleanup(self.queue.close)

    def test_a_visible_page_does_not_wait_for_a_running_prefetch(self):
        self.queue.submit("p", "waiter-prefetch", 1, "waiter-prefetch")
        self.assertTrue(self.b.event(self.b.started, "waiter-prefetch").wait(T))
        visible = self.queue.submit("v", "visible", 0, "visible")
        self.assertTrue(visible.wait(T), "the visible page waited for the prefetch")
        self.assertEqual(visible.get(), "r:visible")
        self.assertTrue(self.b.event(self.b.cancel_seen, "waiter-prefetch").is_set())

    def test_the_preempted_prefetch_runs_again_afterwards(self):
        prefetch = self.queue.submit("p", "waiter-prefetch", 1, "waiter-prefetch")
        self.assertTrue(self.b.event(self.b.started, "waiter-prefetch").wait(T))
        self.queue.submit("v", "visible", 0, "visible").wait(T)
        self.b.event(self.b.release_ev, "waiter-prefetch").set()
        self.assertTrue(prefetch.wait(T))
        self.assertEqual(prefetch.get(), "r:waiter-prefetch")
        self.assertEqual(self.b.calls.count("waiter-prefetch"), 2)

    def test_a_running_prefetch_is_not_preempted_by_another_prefetch(self):
        self.queue.submit("p", "waiter-a", 1, "waiter-a")
        self.assertTrue(self.b.event(self.b.started, "waiter-a").wait(T))
        self.queue.submit("q", "other", 1, "other")
        time.sleep(0.2)
        self.assertFalse(self.b.event(self.b.cancel_seen, "waiter-a").is_set())
        self.b.event(self.b.release_ev, "waiter-a").set()

    def test_a_prefetch_that_a_visible_request_also_wants_is_not_preempted(self):
        self.queue.submit("p", "waiter-same", 1, "waiter-same")
        self.assertTrue(self.b.event(self.b.started, "waiter-same").wait(T))
        self.queue.submit("v", "waiter-same", 0, "waiter-same")
        self.queue.submit("w", "visible2", 0, "visible2")
        time.sleep(0.2)
        self.assertFalse(self.b.event(self.b.cancel_seen, "waiter-same").is_set())
        self.b.event(self.b.release_ev, "waiter-same").set()


class TestWorkerSurvival(unittest.TestCase):
    def test_the_worker_outlives_a_base_exception_from_the_engine(self):
        class Odd(BaseException):
            pass

        def process(payload, cancelled):
            if payload == "odd":
                raise Odd()
            return "r:" + payload
        queue = JobQueue(process)
        self.addCleanup(queue.close)
        first = queue.submit("1", "odd", 0, "odd")
        self.assertTrue(first.wait(T))
        with self.assertRaises(RuntimeError):
            first.get()
        second = queue.submit("2", "fine", 0, "fine")
        self.assertTrue(second.wait(T))
        self.assertEqual(second.get(), "r:fine")
