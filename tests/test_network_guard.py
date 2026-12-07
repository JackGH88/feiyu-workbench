import socket
import unittest

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from network_guard import offline_network


class NetworkGuardTest(unittest.IsolatedAsyncioTestCase):
    def test_local_paid_api_and_external_connections_are_blocked(self):
        with offline_network():
            for family, address in ((socket.AF_INET, ("127.0.0.1", 8010)),
                                    (socket.AF_INET, ("192.0.2.1", 443)),
                                    (socket.AF_INET6, ("::1", 8010))):
                with socket.socket(family) as sock:
                    for connect in (sock.connect, sock.connect_ex):
                        with self.assertRaisesRegex(AssertionError, "测试禁止真实网络"):
                            connect(address)

    async def test_mock_http_remains_available(self):
        with offline_network():
            transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))
            async with httpx.AsyncClient(transport=transport) as client:
                response = await client.post("http://127.0.0.1:8010/workbench/v1/data/query")
            self.assertTrue(response.json()["ok"])

    def test_in_process_app_remains_available(self):
        app = FastAPI()

        @app.get("/health")
        def health():
            return {"ok": True}

        with offline_network(), TestClient(app) as client:
            self.assertTrue(client.get("/health").json()["ok"])
