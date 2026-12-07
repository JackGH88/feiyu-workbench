#!/bin/sh
# Run from any directory; retain spaces and Chinese characters in paths.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if ! command -v python3 >/dev/null 2>&1; then
  echo '缺少 Python 3：请先安装 Python 3 或 Xcode Command Line Tools。' >&2
  exit 1
fi
export PYTHONDONTWRITEBYTECODE=1
exec python3 "$ROOT/packaging/macos/package.py" "$@"
