"""Multiview recording. One deadline per take, owned by the local service."""

from __future__ import annotations

import concurrent.futures
import math
import threading
import time

from camlink import camera as cam
from camlink.util import log


class GroupRecording:
    def __init__(self, app) -> None:
        self.app = app
        self._lock = threading.Lock()      # serialize commands, never hold up GETs
        self._timer: threading.Timer | None = None
        self._targets = {}
        self._started = 0.0
        self._status = {"state": "idle"}

    def snapshot(self) -> dict:
        if self._timer is not None and self._lock.acquire(blocking=False):
            try:
                # All cameras were stopped on their bodies before the deadline.
                if self._targets and all(c.last_record_end >= self._started for c in self._targets.values()):
                    self._cancel()
            finally:
                self._lock.release()
        status = self._status.copy()
        if "deadline" in status:
            status["remaining"] = max(0, math.ceil(status.pop("deadline") - time.monotonic()))
        return status

    def _cameras(self) -> dict:
        app = self.app
        cameras = {app.target: app.state} if app.datalink is not None else {}
        cameras.update((t.address, t) for t in list(app.tiles.values()) if t.state == "live" and not t.closing)
        return cameras

    def _send(self, cameras: dict, start: bool) -> dict:
        app = self.app

        def send(item):
            address, camera = item
            name = (app.registry.get(address) or {}).get("name") or address or "Active camera"
            try:
                if camera is app.state and address == app.target == app.state_camera:
                    reply = app.record_video(start)
                elif app.tiles.get(address) is camera and not camera.closing:
                    reply = camera.record(start)
                else:
                    reply = {"ok": False, "error": "camera changed"}
            except Exception as error:   # one failed connection must not hide the other replies
                reply = {"ok": False, "error": str(error)}
            return {"name": name, "ok": bool(reply.get("ok")), "error": reply.get("error")}

        with concurrent.futures.ThreadPoolExecutor(len(cameras)) as pool:
            results = list(pool.map(send, cameras.items()))
        confirmed = sum(r["ok"] for r in results)
        log(f"Record all ({'start' if start else 'stop'}): {confirmed} of {len(results)} confirmed")
        return {"ok": confirmed == len(results), "confirmed": confirmed, "total": len(results), "results": results}

    def _cancel(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._targets = {}
        self._status = {"state": "idle"}

    def one(self, start: bool, address: str | None = None) -> dict:
        """A manual command only releases this camera from the current take."""
        with self._lock:
            app = self.app
            key = address or app.target
            if start and key in self._targets and self._targets[key].last_record_end < self._started:
                return {"ok": False, "error": "该机正在定时录像，请先停录"}
            if address is None:
                reply = app.record(start)
            elif address in app.tiles:
                reply = app.tiles[address].record(start)
            elif address == app.target:
                reply = app.record_video(start)
            else:
                return {"ok": False, "error": "that camera is not in Multiview"}
            if reply["ok"] and key in self._targets:
                self._targets.pop(key)
                if not self._targets:
                    self._cancel()
            return reply

    def all(self, start: bool, seconds: int = 0, expected: list[str] | None = None) -> dict:
        with self._lock:
            if start and self._timer is not None:
                return {"ok": False, "error": "定时录像进行中，请先停止本轮录像"}
            cameras = self._cameras()
            if not start:
                self._cancel()
            if not cameras:
                return {"ok": False, "error": "no camera is connected"}
            if start and (seconds or expected is not None):
                # Bind to the exact group shown at the click. Never take over a recording already in progress.
                if (set(cameras) != set(expected or ()) or len(cameras) != 1 + len(self.app.tiles)
                        or self.app.target != self.app.state_camera or self.app.link != "on"):
                    return {"ok": False, "error": "机位已变化或有相机离线，请核对后重试"}
                for camera in cameras.values():
                    s = camera.snapshot()
                    rec = s.get("record") or {}
                    if (rec.get("state") != "idle" or rec.get("storing") or rec.get("photo_busy")
                            or s.get("playback") or s.get("capture_mode", s.get("mode_code")) != cam.MODE_VIDEO):
                        return {"ok": False, "error": "请先确认各机均在普通录像待机模式"}
            if start and seconds:
                self._targets = cameras.copy()
                self._started = time.monotonic()
                self._status = {"state": "running", "seconds": seconds, "deadline": self._started + seconds}
                self._timer = threading.Timer(seconds, self._expire)
                self._timer.daemon = True
                self._timer.start()
            else:
                self._status = {"state": "idle"}
            return self._send(cameras, start)

    def _expire(self) -> None:
        with self._lock:
            # A cancelled callback may already be waiting here when Stop all or the next take wins the lock.
            if self._timer is not threading.current_thread():
                return
            self._status = {"state": "stopping"}
            cameras = self._cameras()
            targets = {}
            for address, camera in self._targets.items():
                # A physical stop followed by a new recording must also disarm the old deadline.
                if cameras.get(address) is not camera or camera.last_record_end >= self._started:
                    continue
                state = (camera.snapshot().get("record") or {}).get("state")
                if state not in ("idle", "stopping") or camera.last_status < self._started:
                    targets[address] = camera
            if targets:
                self._send(targets, False)

        # Acknowledgements alone do not establish that the cameras have stopped. Allow status pushes
        # to arrive without blocking a manual Stop all or an individual command.
        until = time.monotonic() + 2.5
        while True:
            with self._lock:
                if self._timer is not threading.current_thread():
                    return
                cameras = self._cameras()
                missing = []
                for address, camera in self._targets.items():
                    if camera.last_record_end >= self._started:
                        continue
                    state = (camera.snapshot().get("record") or {}).get("state")
                    if cameras.get(address) is not camera or camera.last_status < self._started or state != "idle":
                        missing.append((self.app.registry.get(address) or {}).get("name") or address)
                if not missing or time.monotonic() >= until:
                    self._cancel()
                    if missing:
                        self._status = {"state": "warning", "missing": missing}
                        log("Auto-stop unconfirmed: " + ", ".join(missing))
                    return
            time.sleep(0.1)
