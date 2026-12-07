from pathlib import Path
import importlib.util
import pytest


def test_payload_contains_only_explicit_runtime_files():
    file = Path(__file__).resolve().parents[1] / 'packaging/macos/payload.py'
    spec = importlib.util.spec_from_file_location('payload', file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    files = module.payload_files()
    assert 'app/text_service.py' in files
    assert 'static/app.js' in files
    assert all(not any(segment in name.split('/') for segment in ('previews', 'tests', 'logs', '__pycache__')) for name in files)
    assert all(Path(module.ROOT / name).is_file() for name in files)
