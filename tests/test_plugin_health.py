"""插件加载状态进入 /api/health，并让更新验证覆盖插件。"""
from __future__ import annotations

import importlib.util
import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import app.main as main
from app.main import app
from app.plugins.credentials import InMemoryCredentialStore
from app.plugins.registry import PluginRegistry
from app.plugins.state import PluginStateStore


def load_update_worker():
    root = Path(__file__).resolve().parents[1]
    path = root / "scripts" / "update_workbench.py"
    spec = importlib.util.spec_from_file_location("update_workbench_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeResponse:
    def __init__(self, payload):
        self._payload = json.dumps(payload).encode()

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def healthy_module():
    module = types.SimpleNamespace()
    module.PLUGIN = {
        "id": "demo",
        "name": "示例插件",
        "version": "1.2.3",
        "hostApiVersion": "1",
        "needsCredential": True,
    }

    def register(context):
        return None

    module.register = register
    return module


class RegistryHealthTest(unittest.TestCase):
    def _registry(self, root: Path):
        return PluginRegistry(
            PluginStateStore(root / "plugins.json"),
            InMemoryCredentialStore(),
            media_root=root / "media",
        )

    def test_healthy_snapshot_lists_loaded_plugins(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = self._registry(Path(temp_dir))
            registry.register_module(healthy_module())
            snapshot = registry.health_snapshot()
            self.assertTrue(snapshot["ok"])
            self.assertEqual(snapshot["failures"], [])
            self.assertEqual(snapshot["loaded"], [{
                "id": "demo",
                "version": "1.2.3",
                "hostApiVersion": "1",
                "compatible": True,
                "loadError": None,
            }])

    def test_load_failure_marks_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = self._registry(Path(temp_dir))
            registry.record_failure("broken", "import", "ImportError")
            snapshot = registry.health_snapshot()
            self.assertFalse(snapshot["ok"])
            self.assertEqual(snapshot["failures"][0]["source"], "broken")

    def test_register_error_marks_plugin_unhealthy(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = self._registry(Path(temp_dir))
            module = healthy_module()

            def boom(context):
                raise RuntimeError("注册失败")

            module.register = boom
            registry.register_module(module)
            snapshot = registry.health_snapshot()
            self.assertFalse(snapshot["ok"])
            self.assertEqual(snapshot["loaded"][0]["loadError"], "register_failed")


class HealthEndpointTest(unittest.TestCase):
    def test_health_reports_real_registry(self) -> None:
        with TestClient(app) as client:
            payload = client.get("/api/health").json()
        self.assertEqual(payload["status"], "ok")
        self.assertIn("plugins", payload)
        self.assertIn("ok", payload["plugins"])
        ids = [item["id"] for item in payload["plugins"]["loaded"]]
        self.assertEqual(ids, [item["id"] for item in main.plugin_registry.health_snapshot()["loaded"]])

    def test_health_surfaces_plugin_failure(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = PluginRegistry(
                PluginStateStore(Path(temp_dir) / "plugins.json"),
                InMemoryCredentialStore(),
                media_root=Path(temp_dir) / "media",
            )
            registry.record_failure("heygen", "manifest", "hostApiVersion 不兼容")
            with patch.object(main, "plugin_registry", registry):
                with TestClient(app) as client:
                    payload = client.get("/api/health").json()
        self.assertFalse(payload["plugins"]["ok"])
        self.assertEqual(payload["plugins"]["failures"][0]["source"], "heygen")


class UpdateVerifyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.worker = load_update_worker()
        self.commit = "deadbeef"

    def _payload(self, plugins_marker=...):
        payload = {
            "status": "ok",
            "runningVersion": {"commit": self.commit, "version": "0.2.0"},
        }
        if plugins_marker is not ...:
            payload["plugins"] = plugins_marker
        return payload

    def _verify(self, payload):
        with patch.object(self.worker, "urlopen", lambda *a, **k: FakeResponse(payload)):
            return self.worker.verify_health(Path("."), self.commit, "0.2.0")

    def test_success_with_healthy_plugins(self) -> None:
        self.assertIsNone(self._verify(self._payload({"ok": True, "loaded": [], "failures": []})))

    def test_success_without_plugins_field_is_backward_compatible(self) -> None:
        self.assertIsNone(self._verify(self._payload()))

    def test_plugin_failure_blocks_success(self) -> None:
        payload = self._payload({"ok": False, "loaded": [], "failures": [{"source": "heygen"}]})
        with self.assertRaises(self.worker.VersionError) as caught:
            self._verify(payload)
        self.assertIn("heygen", str(caught.exception))

    def test_broken_loaded_plugin_blocks_success(self) -> None:
        payload = self._payload({"ok": False, "loaded": [{"id": "heygen", "loadError": "register_failed"}], "failures": []})
        with self.assertRaises(self.worker.VersionError):
            self._verify(payload)


if __name__ == "__main__":
    unittest.main()
