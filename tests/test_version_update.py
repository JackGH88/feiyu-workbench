import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.versioning import VersionError, Repository, version_key

spec = importlib.util.spec_from_file_location('release_version', Path(__file__).parents[1] / 'scripts/release_version.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True, stderr=subprocess.DEVNULL).strip()


class VersionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.remote = base / 'remote.git'
        self.root = base / 'source'
        subprocess.run(['git', 'init', '--bare', str(self.remote)], check=True, capture_output=True)
        subprocess.run(['git', 'init', '-b', 'main', str(self.root)], check=True, capture_output=True)
        git(self.root, 'config', 'user.name', 'Test')
        git(self.root, 'config', 'user.email', 'test@example.invalid')
        (self.root / 'VERSION').write_text('0.1.0\n')
        (self.root / '.gitignore').write_text('workspace/\n.venv/\n')
        git(self.root, 'add', '.')
        git(self.root, 'commit', '-m', 'initial')
        git(self.root, 'remote', 'add', 'origin', str(self.remote))
        git(self.root, 'push', '-u', 'origin', 'main')
        self.repo = Repository(self.root, verify_origin=False)

    def test_origin_validation_accepts_public_repo_and_rejects_old_history(self):
        self.repo.verify_origin = True
        git(self.root, 'remote', 'set-url', 'origin', 'https://github.com/JackGH88/feiyu-workbench.git')
        self.repo.check_origin()
        git(self.root, 'remote', 'set-url', 'origin', 'https://github.com/JackGH88/feiyu-workbench.git')
        with self.assertRaises(VersionError):
            self.repo.check_origin()

    def test_version_numeric_and_prerelease(self):
        self.assertGreater(version_key('v1.10.0'), version_key('v1.9.0'))
        self.assertIsNone(version_key('v1.0.0-beta'))
        self.assertIsNone(version_key('v01.0.0'))

    def test_no_tag_no_update(self):
        self.assertIsNone(self.repo.latest())

    def test_release_preview_notes_and_no_mutation(self):
        before = git(self.root, 'rev-parse', 'HEAD')
        release.release(self.root, notes='修复问题', dry_run=True)
        self.assertEqual(before, git(self.root, 'rev-parse', 'HEAD'))
        self.assertFalse((self.root / 'CHANGELOG.md').exists())
        self.assertEqual(git(self.root, 'status', '--porcelain'), '')

    def test_release_push_notes_and_duplicate(self):
        release.release(self.root, notes='新增更新入口', push=True)
        latest = self.repo.latest()
        self.assertEqual(latest['tag'], 'v0.1.0')
        self.assertIn('新增更新入口', latest['notes'])
        self.assertEqual(latest['commit'], git(self.root, 'rev-parse', 'HEAD'))
        self.assertFalse(self.repo.running()['development'])
        with self.assertRaises(VersionError):
            release.release(self.root, 'v0.1.0')

    def test_default_increment_and_dirty_block(self):
        release.release(self.root, push=True)
        release.release(self.root, push=True)
        self.assertEqual((self.root / 'VERSION').read_text().strip(), '0.1.1')
        (self.root / 'local.py').write_text('# local')
        with self.assertRaises(VersionError):
            self.repo.preflight(git(self.root, 'rev-parse', 'HEAD'))
        with self.assertRaises(VersionError):
            release.release(self.root)

    def test_install_exact_tag_ignores_newer_main(self):
        old = git(self.root, 'rev-parse', 'HEAD')
        release.release(self.root, push=True)
        tagged = git(self.root, 'rev-parse', 'HEAD')
        (self.root / 'unreleased').write_text('not released')
        git(self.root, 'add', '.')
        git(self.root, 'commit', '-m', 'unreleased')
        git(self.root, 'push', 'origin', 'main')
        git(self.root, 'reset', '--hard', old)
        target = self.repo.latest()
        self.repo.install(target['commit'])
        self.assertEqual(git(self.root, 'rev-parse', 'HEAD'), tagged)
        self.assertFalse((self.root / 'unreleased').exists())

    def test_divergence_and_safe_rollback(self):
        old = git(self.root, 'rev-parse', 'HEAD')
        release.release(self.root, push=True)
        target = git(self.root, 'rev-parse', 'HEAD')
        self.repo.rollback(target, old)
        self.assertEqual(git(self.root, 'rev-parse', 'HEAD'), old)
        (self.root / 'local').write_text('mine')
        git(self.root, 'add', '.')
        git(self.root, 'commit', '-m', 'local work')
        with self.assertRaises(VersionError):
            self.repo.preflight(target)
        with self.assertRaises(VersionError):
            self.repo.rollback(target, old)

    def test_push_failure_preserves_release_and_retry(self):
        real = release.Repository.push_release
        with patch.object(release.Repository, 'push_release', side_effect=VersionError('offline')):
            with self.assertRaisesRegex(VersionError, 'retry-push'):
                release.release(self.root, push=True)
        self.assertEqual(git(self.root, 'tag', '--list'), 'v0.1.0')
        release.retry_push(self.root, 'v0.1.0')
        self.assertEqual(self.repo.latest()['tag'], 'v0.1.0')

    def test_remote_only_duplicate_and_prerelease_ignored(self):
        release.release(self.root, push=True)
        git(self.root, 'tag', '-d', 'v0.1.0')
        with self.assertRaises(VersionError):
            release.release(self.root, 'v0.1.0')
        git(self.root, 'tag', 'v9.0.0-beta')
        git(self.root, 'push', 'origin', 'v9.0.0-beta')
        self.assertEqual(self.repo.latest()['tag'], 'v0.1.0')

    def test_remote_tag_version_mismatch_rejected(self):
        git(self.root, 'tag', 'v1.0.0')
        git(self.root, 'push', 'origin', 'v1.0.0')
        with self.assertRaisesRegex(VersionError, '不一致'):
            self.repo.latest()

    def test_install_preserves_ignored_local_data(self):
        old = git(self.root, 'rev-parse', 'HEAD')
        release.release(self.root, push=True)
        target = self.repo.latest()['commit']
        git(self.root, 'reset', '--hard', old)
        local = self.root / 'workspace/local-data.json'
        local.parent.mkdir()
        local.write_text('keep me')
        self.repo.install(target)
        self.assertEqual(local.read_text(), 'keep me')

    def test_target_cannot_overwrite_ignored_user_data(self):
        old = git(self.root, 'rev-parse', 'HEAD')
        local = self.root / 'workspace/local-data.json'
        local.parent.mkdir()
        local.write_text('wrong release data')
        git(self.root, 'add', '-f', 'workspace/local-data.json')
        git(self.root, 'commit', '-m', 'accidentally committed runtime data')
        target = git(self.root, 'rev-parse', 'HEAD')
        git(self.root, 'reset', '--hard', old)
        local.parent.mkdir(exist_ok=True)
        local.write_text('my data')
        with self.assertRaisesRegex(VersionError, '资料'):
            self.repo.install(target)
        self.assertEqual(local.read_text(), 'my data')
