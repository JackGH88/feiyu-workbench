"""Entry script inventory regressions, without building or touching user data."""
import tempfile
import unittest
from pathlib import Path
from payload import payload_files, validate_entry_scripts


class EntryScriptsTests(unittest.TestCase):
    def test_repository_inventory(self):
        self.assertIn('static/material-state-sync.js', payload_files())

    def test_missing_manifest_and_missing_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'static').mkdir()
            (root/'static/index.html').write_text('<script src="/static/sync.js?v=1" defer></script>')
            (root/'static/sync.js').write_text('window.ready=true;')
            with self.assertRaisesRegex(ValueError, 'manifest: static/sync.js'):
                validate_entry_scripts(root, ['static/index.html'])
            validate_entry_scripts(root, ['static/sync.js'])
            (root/'static/sync.js').unlink()
            with self.assertRaisesRegex(ValueError, 'payload: static/sync.js'):
                validate_entry_scripts(root)

    def test_external_scripts_ignored_relative_and_queries_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'static').mkdir()
            (root/'static/index.html').write_text('''<script src="https://example.test/a.js"></script>
<script src="//example.test/b.js"></script><script>void 0</script>
<script src="static/a.js?v=2#test"></script>''')
            (root/'static/a.js').write_text('')
            validate_entry_scripts(root, ['static/a.js'])


if __name__ == '__main__':
    unittest.main()
