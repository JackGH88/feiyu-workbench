"""测试禁止真实网络连接；TestClient、MockTransport 和 Unix socket 仍可使用。"""
from contextlib import contextmanager
import socket
from unittest.mock import patch


@contextmanager
def offline_network():
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def guarded(original):
        def connect(sock, address):
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                raise AssertionError("测试禁止真实网络连接：请使用 TestClient 或 MockTransport")
            return original(sock, address)
        return connect

    with patch.object(socket.socket, "connect", guarded(original_connect)), \
         patch.object(socket.socket, "connect_ex", guarded(original_connect_ex)):
        yield
