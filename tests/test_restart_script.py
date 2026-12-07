import unittest
from pathlib import Path


class RestartScriptTest(unittest.TestCase):
    def test_restart_uses_shared_manager_without_killing_port_owner(self):
        root = Path(__file__).resolve().parents[1]
        script = (root / 'restart.sh').read_text(encoding='utf-8')
        self.assertIn('"$project_dir/service.sh" restart', script)
        self.assertNotIn('kill ', script)
        self.assertNotIn('uvicorn', script)
        self.assertIn("'scripts\\service.py'", (root / 'service.ps1').read_text())


if __name__ == '__main__':
    unittest.main()
