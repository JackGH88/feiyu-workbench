"""Assign legacy plugin settings to one explicitly selected workspace.

Run with --account-id; no credential values are accepted, displayed or written to files.
Startup retries an interrupted migration using this saved owner.
"""
from pathlib import Path
import argparse
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--account-id', required=True)
    args = parser.parse_args()
    from app.main import plugin_registry
    try:
        plugin_registry.migrate_legacy(args.account_id)
    except Exception:
        print('插件配置迁移未完成；请检查工作台标识和系统密钥库后重试。', file=sys.stderr)
        return 1
    print('插件旧配置迁移完成。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
