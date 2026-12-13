"""Deployment checks with temporary data, loopback HTTP and simulated cameras only."""
import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

import av

import osmo_client
from camlink.registry import CameraRegistry
from client.app import App
from client.rig import join_extras
from client.server import start_server
from start import health


def mock_camera(address):
    return SimpleNamespace(address=address, name="Test " + address, ssid="test-ap",
                           advert={"model_id": 0x0022, "model": "Osmo Pocket 4P"})


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.app = App(self.folder)
        self.app.link = "select"
        self.registry = self.app.registry
        for a in "ABC":
            self.registry.remember(mock_camera(a))

    def test_hevc_decoder(self):
        self.assertTrue(av.Codec("hevc", "r").is_decoder)

    def test_one_network_and_saved_slot_order(self):
        self.assertEqual(self.registry.rig(), [])
        self.registry.configure(list("CBA"), "Test Wi-Fi", "test-only")
        stored = CameraRegistry(self.registry.path)
        self.assertEqual(stored.rig(), list("CBA"))
        self.assertEqual([c["network"] for c in stored.public()], ["Test Wi-Fi"] * 3)
        stored.configure(list("ABC"), "Test Wi-Fi", None)
        self.assertEqual(stored.network_password("Test Wi-Fi"), "test-only")
        stored.forget("B")
        self.assertEqual(CameraRegistry(stored.path).rig(), [])

    def test_invalid_settings_do_not_overwrite_previous_rig(self):
        self.registry.configure(list("CAB"), "Test Wi-Fi", "test-only")
        before = self.registry.path.read_bytes()
        for ids, ssid, key in [("AAC", "Same", "test-only"), ("AB", "Same", "test-only"),
                               ("ABD", "Same", "test-only"), ("ABC", "New", None),
                               ("ABC", "", "test-only"), ("ABC", "New", "short")]:
            with self.subTest(ids=ids, ssid=ssid):
                with self.assertRaises(ValueError):
                    self.registry.configure(list(ids), ssid, key)
                self.assertEqual(self.registry.path.read_bytes(), before)
        self.assertEqual(self.registry.rig(), list("CAB"))

    def test_two_live_cameras_cannot_start_group(self):
        self.registry.configure(list("ABC"), "Test Wi-Fi", "test-only")
        self.app.target = self.app.state_camera = "A"
        self.app.link = "on"
        self.app.datalink = object()
        self.app.tiles["B"] = SimpleNamespace(address="B", state="live", closing=False)
        self.assertFalse(self.app.record_all(True)["ok"])
        self.assertFalse(self.app.record_all(True, 60, ["A", "B"])["ok"])

    def test_local_page_api_and_delete_protection(self):
        server = start_server(self.app, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.assertEqual(server.server_address[0], "127.0.0.1")
        base = f"http://127.0.0.1:{server.server_port}"
        opener = build_opener(ProxyHandler({}))

        def request(path, payload=None, headers=None):
            data = json.dumps(payload).encode() if payload is not None else None
            with opener.open(Request(base + path, data, headers or {}), timeout=4) as response:
                return response.read().decode()

        self.assertFalse(health(server.server_port)["configured"])
        page = request("/")
        self.assertIn("保存并连接三机", page)
        self.assertIn("拍定位图", page)
        self.assertIn("自动停录", page)
        self.assertIn("Monitor", request("/monitor.js"))
        self.assertFalse(json.loads(request("/api/media"))["can_delete"])
        self.assertFalse(json.loads(request("/api/media/delete", {"items": []}))["ok"])
        self.assertFalse(json.loads(request("/api/multiview/record", {"start": True}))["ok"])
        payload = {"addresses": list("BCA"), "ssid": "Test Wi-Fi", "password": "test-only"}
        with self.assertRaises(HTTPError) as error:
            request("/api/rig", payload, {"Origin": "https://example.org"})
        self.assertEqual(error.exception.code, 403)
        self.assertFalse(self.registry.rig())
        with patch.object(self.app, "connect_rig", return_value={"ok": True}) as connect:
            self.assertTrue(json.loads(request("/api/rig", payload, {"Origin": base}))["ok"])
            connect.assert_called_once_with(list("BCA"))
        self.assertTrue(health(server.server_port)["configured"])
        self.assertNotIn("Test Wi-Fi", request("/api/health"))
        for path in ("/api/cameras", "/api/multiview", "/api/status", "/api/health"):
            self.assertNotIn("test-only", request(path))
        self.assertEqual(json.loads(request("/api/multiview"))["rig"], list("BCA"))

    def test_join_order_and_disconnected_cancellation(self):
        app = self.app
        ids = list("CAB")
        self.registry.configure(ids, "Test Wi-Fi", "test-only")
        app.target = "C"
        app.link = "on"
        app.status = Mock(return_value={"connected": True, "fresh": True,
                                       "record": {"state": "idle"}, "video_age": 0.1})

        def add(address):
            app.tiles[address] = SimpleNamespace(closing=False, state="live", snapshot=lambda: {
                "state": "live", "record": {"state": "idle"}, "video_age": 0.1, "mode_code": 1})
            return {"ok": True}

        app.add_tile = Mock(side_effect=add)
        with patch("client.rig.asyncio.sleep", new=AsyncMock()):
            asyncio.run(join_extras(app, ids))
            self.assertEqual(list(app.tiles), ["A", "B"])
            app.tiles.clear()
            app.want_link.clear()
            asyncio.run(join_extras(app, ids))
            self.assertFalse(app.tiles)
        self.assertEqual(app.add_tile.call_count, 2)

    def test_first_pair_does_not_change_wifi(self):
        app = App(self.folder / "fresh")
        app.registry.path.parent.mkdir()
        camera = mock_camera("X")
        camera.connect = AsyncMock()
        camera.close = AsyncMock()
        camera.disconnected = asyncio.Event()
        options = SimpleNamespace(port=0, downloads=None, no_browser=True, off=False,
                                  interface=None, approve_timeout=1)

        async def discover(until):
            if app.registry.get("X"):
                self.assertFalse(app.want_link.is_set())
                self.assertIsNone(app.target)
                raise asyncio.CancelledError
            app.nearby["X"] = camera.advert
            self.assertTrue(app.select("X")["ok"])
            self.assertTrue(until())

        app.discover = discover
        with (patch.object(osmo_client, "App", return_value=app),
              patch.object(osmo_client, "start_server"), patch.object(osmo_client, "VideoDecoder"),
              patch.object(osmo_client.wifi, "current_network", return_value="Test Wi-Fi"),
              patch.object(osmo_client.wifi, "join") as join, patch.object(osmo_client.wifi, "restore") as restore,
              patch.object(osmo_client.ble, "BleLink", return_value=camera),
              patch.object(osmo_client, "reach", new=AsyncMock()) as reach):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(asyncio.wait_for(osmo_client.run(options), timeout=4))
        camera.connect.assert_awaited_once()
        self.assertEqual(app.registry.rig(), [])
        join.assert_not_called()
        restore.assert_not_called()
        reach.assert_not_awaited()
