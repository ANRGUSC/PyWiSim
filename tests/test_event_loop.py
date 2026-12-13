"""Cutoff and resumption semantics of EventLoop.run."""
import unittest

from pywisim import EventLoop


class TestRunUntil(unittest.TestCase):
    def setUp(self):
        self.loop = EventLoop()
        self.log = []

    def record(self, label):
        self.log.append((self.loop.time, label))

    def test_future_event_waits_for_resume(self):
        self.loop.schedule(2, self.record, "later")
        self.loop.run(until=1)
        self.assertEqual(self.log, [])
        self.assertEqual(self.loop.time, 0)
        self.loop.run(until=2)
        self.assertEqual(self.log, [(2, "later")])

    def test_inclusive_cutoff_keeps_insertion_order(self):
        def first():
            self.record("first")
            self.loop.schedule(0, self.record, "nested")
            self.loop.schedule(1, self.record, "future")

        self.loop.schedule(1, first)
        self.loop.schedule(1, self.record, "second")
        self.loop.run(until=1)
        self.assertEqual(self.log, [(1, "first"), (1, "second"), (1, "nested")])
        self.loop.run(until=1)
        self.assertEqual(len(self.log), 3)
        self.loop.run(until=2)
        self.assertEqual(self.log[-1], (2, "future"))

    def test_pause_between_events(self):
        self.loop.schedule(1, self.record, "a")
        self.loop.schedule(3, self.record, "b")
        self.loop.run(until=2)
        self.assertEqual(self.log, [(1, "a")])
        self.assertEqual(self.loop.time, 1)
        self.loop.run(until=0)
        self.assertEqual(self.loop.time, 1)
        self.loop.run(until=float("inf"))
        self.assertEqual(self.log, [(1, "a"), (3, "b")])

    def test_empty_queue_and_default_cutoff(self):
        self.loop.run()
        self.assertEqual(self.loop.time, 0)
        self.loop.schedule(101, self.record, "later")
        self.loop.run()
        self.assertEqual(self.log, [])
        self.loop.run(until=101)
        self.assertEqual(self.log, [(101, "later")])
