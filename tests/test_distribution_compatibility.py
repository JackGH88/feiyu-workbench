"""Retained release archives preserve pre-package upgrade behaviour offline."""
import json
from pathlib import Path

from app.plugins.packages import WorkspacePackageManager
from app.plugins.registry import PluginRegistry
from app.plugins.state import PluginStateStore
from app.plugins.credentials import InMemoryCredentialStore

ROOT = Path(__file__).resolve().parents[1]


def make_manager(tmp_path):
    registry = PluginRegistry(
        PluginStateStore(tmp_path / 'plugins.json'), InMemoryCredentialStore(),
        media_root=tmp_path / 'media',
    )
    return WorkspacePackageManager(tmp_path / 'packages', registry), registry


def test_distribution_does_not_install_plugins_on_fresh_host(tmp_path):
    manager, registry = make_manager(tmp_path)
    manager.migrate_existing(ROOT / 'plugin_dist')
    assert manager.state.read_all() == {}
    assert registry._state.read_all() == {}
    assert not registry._failures


def test_retained_baselines_preserve_legacy_selection_and_existing_state(tmp_path):
    manager, registry = make_manager(tmp_path)
    expected = {'ai-edit': '0.1.10', 'heygen': '0.1.0'}
    for pid in expected:
        registry._state.update(json.dumps(['a', pid]), {'installed': True, 'enabled': True})
    media = tmp_path / 'media' / 'history.txt'
    media.parent.mkdir(parents=True, exist_ok=True)
    media.write_text('keep existing user media')
    manager.migrate_existing(ROOT / 'plugin_dist')
    assert not registry._failures
    assert {pid: record['active']['manifest']['version']
            for pid, record in manager.state.read_all().items()} == expected
    for pid, version in expected.items():
        assert (manager.root / 'versions' / pid / version / 'package.zip').read_bytes() == (
            ROOT / 'plugin_dist' / f'{pid}-{version}.zip').read_bytes()
    records = manager.state.read_all()
    manager.migrate_existing(ROOT / 'plugin_dist')
    assert manager.state.read_all() == records
    assert media.read_text() == 'keep existing user media'
