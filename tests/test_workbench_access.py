"""工作台访问契约：本地工作不需要登录，付费能力才要求登录。

这条边界是有意为之——工作台是单机单人使用，登录只用来计费与接入平台账号，
不承担本地数据的访问控制。这里固定住该行为，避免又被改回「未登录不能进」。
"""
from __future__ import annotations

import asyncio
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from app.main import app
from app.settings import AppSettings
from app.subscription import MOCK_CODE, SubscriptionStore
from app.workspace import WorkspaceStore


class WorkbenchAccessTest(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = TemporaryDirectory()
        root = Path(self._directory.name)
        self.workspace = WorkspaceStore(root / "workspace", root / "downloads")
        self.account = self.workspace.create_account("账号", "both")
        self.store = SubscriptionStore(root / "workspace")
        self.store.clear()
        self._settings = patch("app.main.load_settings", lambda *a, **k: AppSettings(workbench_platform_mode="mock"))
        self._store = patch("app.main.subscription_store", self.store)
        self._workspace = patch("app.main.workspace_store", self.workspace)
        self._settings.start()
        self._store.start()
        self._workspace.start()

    def tearDown(self) -> None:
        self._workspace.stop()
        self._store.stop()
        self._settings.stop()
        self._directory.cleanup()

    def request(self, method: str, path: str, **kwargs: object):
        async def go():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                return await client.request(method, path, **kwargs)
        return asyncio.run(go())

    def test_local_workbench_data_needs_no_login(self):
        """账号、脚本、选题这些都是本地数据，未登录照常读写。"""
        for path in ("/api/accounts", "/api/title-settings", f"/api/accounts/{self.account['id']}/scripts"):
            response = self.request("GET", path)
            self.assertEqual(response.status_code, 200, path)

    def test_session_endpoint_only_reports_local_state(self):
        """登录态接口只读本地，不再顺带向平台核验凭证（那会白吃平台配额）。"""
        self.assertFalse(self.request("GET", "/api/subscription/session").json()["loggedIn"])
        self.request("POST", "/api/subscription/login", json={"phone": "13800008000", "code": MOCK_CODE})
        self.assertTrue(self.request("GET", "/api/subscription/session").json()["loggedIn"])

    def test_paid_capability_asks_for_login(self):
        """真正需要平台接口的能力才要求登录，并给出可执行的中文提示。"""
        response = self.request("POST", "/api/radar/keywords",
                                json={"accountId": self.account["id"], "text": "自动剪辑"})
        self.assertEqual(response.status_code, 401)
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "unauthorized")
        self.assertIn("登录", detail["message"])

    def test_there_is_no_login_wall_page(self):
        """不再有独立的登录墙页面，也就没有「未登录被踢出工作台」这条路径。"""
        self.assertEqual(self.request("GET", "/login").status_code, 404)
        page = Path("static/index.html").read_text(encoding="utf-8")
        self.assertNotIn("authGate", page)
        self.assertNotIn('type="text/auth-gated"', page)
        # 工作台模块必须是正常脚本，不能被降级成惰性数据块。
        self.assertIn('<script src="/static/app.js?v=', page)


if __name__ == "__main__":
    unittest.main()
