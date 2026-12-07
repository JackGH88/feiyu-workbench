#!/usr/bin/env python3
"""创建工作台正式版本；只有 --push 才发布到远程。"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone, timedelta
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.versioning import Repository, VersionError, version_key


def release(root, target=None, push=False, notes=None, dry_run=False):
    root = Path(root)
    repo = Repository(root, verify_origin=False)
    if repo.git('branch', '--show-current') != 'main':
        raise VersionError('只能从 main 发布，请先完成合并。')
    if repo.git('status', '--porcelain', '--untracked-files=all'):
        raise VersionError('工作区必须干净，请先提交代码及说明文件。')
    current = (root / 'VERSION').read_text(encoding='utf-8').strip()
    current_key = version_key('v' + current)
    if current_key is None:
        raise VersionError('VERSION 格式错误。')
    remote = repo.remote_tags()
    local = {t for t in repo.git('tag', '--list').splitlines() if version_key(t)}
    existing = local | set(remote)
    highest = max([current_key] + [version_key(t) for t in existing])
    target = target or ('v' + current if 'v' + current not in existing and current_key == highest
                        else 'v%d.%d.%d' % (highest[0], highest[1], highest[2] + 1))
    key = version_key(target)
    if key is None or key < highest or target in existing:
        raise VersionError('版本必须为 vX.Y.Z，不能降级或覆盖已有 Tag。')
    previous = max(existing, key=version_key) if existing else None
    if notes is None:
        if previous and previous not in local:
            repo.git('fetch', '--no-tags', 'origin', f'refs/tags/{previous}:refs/workbench/releases/{previous}')
        prior_ref = previous if previous in local else f'refs/workbench/releases/{previous}'
        notes = repo.git('log', '--format=- %s', prior_ref + '..HEAD' if previous else 'HEAD')
    notes = notes.strip()
    if not notes:
        notes = '- 发布当前版本。'
    print(f'版本：{target}\n更新说明：\n{notes}')
    if dry_run:
        print('预览结束，未修改版本文件、提交、Tag 或远程仓库。')
        return target
    log = root / 'CHANGELOG.md'
    old = log.read_text(encoding='utf-8') if log.exists() else '# 发布记录\n'
    heading = '# 发布记录\n'
    body = old[len(heading):].lstrip() if old.startswith(heading) else old
    day = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    (root / 'VERSION').write_text(target[1:] + '\n', encoding='utf-8')
    log.write_text(f'{heading}\n## {target[1:]} — {day}\n\n{notes}\n\n{body}', encoding='utf-8')
    repo.git('add', '--', 'VERSION', 'CHANGELOG.md')
    repo.git('commit', '-m', '发布 ' + target)
    repo.git('tag', '-a', target, '-m', f'发布 {target}\n\n{notes}')
    if push:
        try:
            repo.push_release(target)
        except VersionError as exc:
            raise VersionError(f'本地版本 {target} 已创建，但推送失败。重试：python scripts/release_version.py {target} --retry-push') from exc
    print('已推送 main 和本次 Tag。' if push else '已创建本地版本，未推送。')
    return target


def retry_push(root, tag):
    repo = Repository(root, verify_origin=False)
    if not version_key(tag) or repo.git('branch', '--show-current') != 'main':
        raise VersionError('请在 main 上指定已有的正式版本。')
    if repo.git('status', '--porcelain', '--untracked-files=all'):
        raise VersionError('工作区必须干净。')
    if repo.git('rev-parse', f'refs/tags/{tag}^{{commit}}') != repo.git('rev-parse', 'HEAD'):
        raise VersionError('只能重试当前 HEAD 对应的发布版本。')
    remote = repo.remote_tags().get(tag)
    if remote and remote['object'] != repo.git('rev-parse', f'refs/tags/{tag}'):
        raise VersionError('远程已有不同的同名 Tag，不能覆盖。')
    repo.push_release(tag)
    print(f'{tag} 已推送。')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('version', nargs='?')
    parser.add_argument('--push', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--retry-push', action='store_true')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--notes')
    group.add_argument('--notes-file', type=Path)
    args = parser.parse_args()
    try:
        if args.retry_push:
            if not args.version or args.push or args.dry_run or args.notes is not None or args.notes_file:
                raise VersionError('--retry-push 只接受已有版本号。')
            retry_push(Path(__file__).resolve().parents[1], args.version)
        else:
            notes = args.notes_file.read_text(encoding='utf-8') if args.notes_file else args.notes
            release(Path(__file__).resolve().parents[1], args.version, args.push, notes, args.dry_run)
    except (VersionError, OSError) as exc:
        parser.exit(1, str(exc) + '\n')
