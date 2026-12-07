from pathlib import Path
import json
import pytest
from app.runtime import require_core_data_schema


def test_new_data_root_initializes_current_schema(tmp_path):
    require_core_data_schema(tmp_path)
    for name in ('workspace', 'downloads'):
        assert json.loads((tmp_path / name / '.core-data-schema.json').read_text()) == {'version': 2}


def test_old_core_data_is_rejected_before_any_marker_write(tmp_path):
    (tmp_path / 'workspace/scripts').mkdir(parents=True)
    record = tmp_path / 'workspace/scripts/one.json'
    original = b'{"selectedRewriteModel":"old-model", "content":"user text"}'
    record.write_bytes(original)
    with pytest.raises(RuntimeError, match='迁移'):
        require_core_data_schema(tmp_path)
    assert record.read_bytes() == original
    assert not list(tmp_path.rglob('.core-data-schema.json'))


def test_migrated_and_future_data_are_distinguished(tmp_path):
    for name in ('workspace', 'downloads'):
        root = tmp_path / name
        root.mkdir()
        (root / '.core-data-schema.json').write_text('{"version": 2}')
    require_core_data_schema(tmp_path)
    (tmp_path / 'workspace/.core-data-schema.json').write_text('{"version": 3}')
    with pytest.raises(RuntimeError):
        require_core_data_schema(tmp_path)
