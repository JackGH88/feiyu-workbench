"""通用插件宿主：清单校验、生命周期三态、凭据与解耦契约。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.plugins.credentials import InMemoryCredentialStore
from app.plugins.manifest import ManifestError, build_manifest
from app.plugins.registry import PluginError, PluginRegistry, PluginContext
from app.plugins.state import PluginStateStore


def _manifest(**overrides):
    data = {
        "id": "demo",
        "name": "示例插件",
        "version": "1.0.0",
        "hostApiVersion": "1",
        "needsCredential": True,
    }
    data.update(overrides)
    return data


class FakePlugin:
    PLUGIN = _manifest()

    @staticmethod
    def register(context: PluginContext) -> None:
        @context.router.get("/ping")
        def ping():
            return {"ok": True}

    @staticmethod
    async def verify(context: PluginContext):
        if context.credential() == "good":
            return {"ok": True, "identity": {"name": "甲"}}
        return {"ok": False, "code": "unauthorized", "message": "凭据无效"}

    ACTIVE = {"value": False}

    @classmethod
    def has_active_tasks(cls, context: PluginContext) -> bool:
        return cls.ACTIVE["value"]


class RegistryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.credentials = InMemoryCredentialStore()
        self.registry = PluginRegistry(
            PluginStateStore(root / "plugins.json"),
            self.credentials,
            script_snapshot=lambda sid: {"content": "正文", "accountId": "acc"} if sid == "s1" else None,
            media_root=root / "media",
        )
        self.registry.register_module(FakePlugin)
        scope = self.registry.account_scope("acc")
        scope.__enter__()
        self.addCleanup(scope.__exit__, None, None, None)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_manifest_rejects_bad_id_and_version(self) -> None:
        with self.assertRaises(ManifestError):
            build_manifest(_manifest(id="Bad Id"))
        with self.assertRaises(ManifestError):
            build_manifest(_manifest(hostApiVersion="2"))

    def test_default_state_installed_disabled(self) -> None:
        view = self.registry.get_view("demo")
        self.assertFalse(view["installed"])
        self.assertFalse(view["enabled"])
        self.assertEqual(view["configStatus"], "unconfigured")

    def test_install_enable_disable_are_independent_states(self) -> None:
        installed = self.registry.install("demo")
        self.assertTrue(installed["installed"])
        self.assertFalse(installed["enabled"], "安装后应默认停用")
        self.assertTrue(self.registry.enable("demo")["enabled"])
        self.assertFalse(self.registry.disable("demo")["enabled"])
        self.assertTrue(self.registry.get_view("demo")["installed"])

    def test_enable_before_install_is_rejected(self) -> None:
        with self.assertRaises(PluginError) as caught:
            self.registry.enable("demo")
        self.assertEqual(caught.exception.code, "not_installed")

    def test_credential_never_reads_back_value(self) -> None:
        self.registry.set_credential("demo", "super-secret")
        status = self.registry.credential_status("demo")
        self.assertTrue(status["configured"])
        self.assertNotIn("super-secret", str(status))
        self.assertNotIn("value", status)

    def test_verify_success_and_failure(self) -> None:
        self.registry.set_credential("demo", "bad")
        failed = self._run(self.registry.verify_credential("demo"))
        self.assertFalse(failed["ok"])
        self.assertEqual(self.registry.get_view("demo")["lastErrorCode"], "unauthorized")
        self.registry.set_credential("demo", "good")
        passed = self._run(self.registry.verify_credential("demo"))
        self.assertTrue(passed["ok"])
        self.assertIsNotNone(self.registry.get_view("demo")["lastVerifiedAt"])

    def test_verify_requires_credential(self) -> None:
        with self.assertRaises(PluginError) as caught:
            self._run(self.registry.verify_credential("demo"))
        self.assertEqual(caught.exception.code, "credential_missing")

    def test_uninstall_clears_credential_and_blocks_when_busy(self) -> None:
        self.registry.set_credential("demo", "secret")
        FakePlugin.ACTIVE["value"] = True
        with self.assertRaises(PluginError) as caught:
            self.registry.uninstall("demo")
        self.assertEqual(caught.exception.code, "active_tasks")
        FakePlugin.ACTIVE["value"] = False
        self.registry.uninstall("demo")
        self.assertIsNone(self.registry.credential_value("demo"))
        self.assertFalse(self.registry.get_view("demo")["installed"])

    def test_unknown_plugin_is_404(self) -> None:
        with self.assertRaises(PluginError) as caught:
            self.registry.get_view("ghost")
        self.assertEqual(caught.exception.status_code, 404)

    def test_script_snapshot_delegates_to_host(self) -> None:
        self.assertEqual(self.registry.script_snapshot("s1")["accountId"], "acc")
        self.assertIsNone(self.registry.script_snapshot("missing"))

    def test_fresh_host_does_not_discover_heygen(self) -> None:
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(self.registry.discover(root / "app" / "plugins"), [])

    @staticmethod
    def _run(coro):
        import asyncio

        return asyncio.run(coro)


if __name__ == "__main__":
    unittest.main()
