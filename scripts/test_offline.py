"""安全 unittest 入口：在导入测试和后台线程启动前禁止真实网络。"""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from network_guard import offline_network
from isolated_runtime import install_isolation


if __name__ == "__main__":
    install_isolation()
    with offline_network():
        unittest.main(module=None, argv=[sys.argv[0], "discover", "-s", str(ROOT / "tests"), *sys.argv[1:]])
