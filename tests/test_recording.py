"""Run with python -m unittest discover -s tests. No camera or network required."""
import time
import unittest
from types import SimpleNamespace

from client.recording import GroupRecording


class Camera:
    def __init__(self, address):
        self.address = address
        self.state = "live"
        self.closing = False
        self.last_record_end = 0
        self.last_status = time.monotonic()
        self.calls = []
        self.recording = False
        self.lose_reply = False
        self.ignore_stop = False

    def snapshot(self):
        return {"mode_code": 1, "record": {"state": "recording" if self.recording else "idle"}}

    def record(self, start):
        self.calls.append(start)
        if not start and not self.ignore_stop:
            self.last_record_end = time.monotonic()
        self.recording = start or self.ignore_stop
        self.last_status = time.monotonic()
        return {"ok": not self.lose_reply}


class GroupTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b, self.c = map(Camera, "ABC")
        self.app = SimpleNamespace(state=self.a, target="A", state_camera="A", link="on",
                                   datalink=object(), tiles={"B": self.b, "C": self.c},
                                   registry={}, record_video=self.a.record, record=self.a.record)
        self.group = GroupRecording(self.app)
        self.addCleanup(self.group._cancel)

    def timed(self, seconds=1):
        return self.group.all(True, seconds, ["A", "B", "C"])

    def wait_for_stop(self, timeout=2):
        timer = self.group._timer
        timer.join(timeout)
        self.assertFalse(timer.is_alive())

    def test_deadline_and_lost_start_ack(self):
        self.c.lose_reply = True
        start = time.monotonic()
        self.assertEqual(self.timed()["confirmed"], 2)
        self.assertEqual(self.group.snapshot(), {"state": "running", "seconds": 1, "remaining": 1})
        self.assertFalse(self.timed()["ok"])
        self.wait_for_stop()
        self.assertGreaterEqual(time.monotonic() - start, 0.99)
        self.assertEqual(self.group.snapshot()["state"], "idle")
        for camera in (self.a, self.b, self.c):
            self.assertEqual(camera.calls, [True, False])

    def test_manual_stop_then_untimed_restart(self):
        self.timed()
        self.group.all(False)
        self.group.all(True)
        time.sleep(1.1)
        self.assertEqual(self.group.snapshot()["state"], "idle")
        for camera in (self.a, self.b, self.c):
            self.assertEqual(camera.calls, [True, False, True])

    def test_individual_and_physical_restarts_are_untouched(self):
        self.timed()
        self.group.one(False)
        self.group.one(True)
        self.b.record(False)
        self.b.record(True)
        self.app.tiles["D"] = Camera("D")
        self.wait_for_stop()
        self.assertTrue(self.a.recording and self.b.recording)
        self.assertFalse(self.c.recording)
        self.assertFalse(self.app.tiles["D"].calls)

    def test_wrong_group_or_busy_rejected_before_start(self):
        self.assertFalse(self.group.all(True, 1, ["A", "B"])["ok"])
        self.b.recording = True
        self.assertFalse(self.timed()["ok"])
        self.assertEqual(self.group.snapshot()["state"], "idle")
        self.assertFalse(self.a.calls or self.b.calls or self.c.calls)

    def test_all_stopped_on_bodies_releases_timer(self):
        self.timed(120)
        for camera in (self.a, self.b, self.c):
            camera.record(False)
        self.assertEqual(self.group.snapshot()["state"], "idle")
        self.assertTrue(self.timed(60)["ok"])

    def test_camera_replaced_and_stop_ack_without_idle(self):
        self.timed()
        self.b.ignore_stop = True
        self.app.tiles["C"] = Camera("C")
        self.wait_for_stop(5)
        self.assertFalse(self.a.recording)
        self.assertFalse(self.app.tiles["C"].calls)
        self.assertEqual(self.group.snapshot(), {"state": "warning", "missing": ["B", "C"]})
