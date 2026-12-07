"""pytest 从收集阶段起禁止真实网络，包括本机付费 API。"""
from network_guard import offline_network
from isolated_runtime import install_isolation

# Do this at import, before any test module imports app.main during collection.
install_isolation()


def pytest_configure(config):
    guard = offline_network()
    guard.__enter__()
    config.add_cleanup(lambda: guard.__exit__(None, None, None))


import pytest
from unittest.mock import patch


@pytest.fixture(autouse=True)
def offline_update_feed():
    """Isolate lifespan worker threads; individual feed tests may override this."""
    with patch('app.updates.fetch_feed', return_value={'desktop': None, 'source': None}):
        yield
