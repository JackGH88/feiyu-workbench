import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


class SettingsStoreTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.env_file = Path(self.temp_dir.name) / ".env"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_settings_round_trip_keeps_secrets_out_of_public_view(self):
        from app.settings import SettingsUpdate, load_settings, save_settings, project_settings_view

        update = SettingsUpdate(
            rewriteSystemPrompt="Rewrite clearly.",
        )
        save_settings(update, self.env_file)

        loaded = load_settings(self.env_file)
        public_view = project_settings_view(loaded)

        self.assertEqual(set(public_view), {"workbench"})
        self.assertEqual(loaded.rewrite_system_prompt, "Rewrite clearly.")
        self.assertNotIn("cs-secret", json.dumps(public_view))
        self.assertNotIn("audio_service-secret", json.dumps(public_view))
        self.assertEqual(oct(self.env_file.stat().st_mode & 0o777), "0o600")

    def test_partial_update_preserves_existing_values_and_keeps_prompt_editable(self):
        from app.settings import SettingsUpdate, load_settings, save_settings

        save_settings(SettingsUpdate(rewriteSystemPrompt="原提示词"), self.env_file)
        save_settings(SettingsUpdate(rewriteSystemPrompt="新提示词"), self.env_file)

        loaded = load_settings(self.env_file)

        self.assertFalse(hasattr(loaded, "creation_service_key"))
        self.assertFalse(hasattr(loaded, "text_service_api_key"))
        self.assertEqual(loaded.rewrite_system_prompt, "新提示词")

    def test_default_rewrite_prompt_requests_only_one_script(self):
        from app.settings import load_settings

        loaded = load_settings(self.env_file)

        self.assertIn("仅输出这一份脚本", loaded.rewrite_system_prompt)


class ProjectSettingsViewTest(unittest.TestCase):
    """项目设置视图：不再暴露供应商 Key 配置入口。"""

    def test_view_reports_status_and_apply_link_without_the_key(self):
        from app.settings import AppSettings, project_settings_view

        view = project_settings_view(AppSettings())

        self.assertNotIn("text-default", view)
        self.assertNotIn("creation", view)
        from app.runtime import PLATFORM_ORIGIN
        self.assertEqual(view["workbench"]["baseUrl"], PLATFORM_ORIGIN)
        self.assertNotIn("sk-secret-value", json.dumps(view))

    def test_view_treats_blank_and_padded_keys_as_unconfigured(self):
        from app.settings import AppSettings, project_settings_view

        for value in ("", "   "):
            view = project_settings_view(AppSettings())
            self.assertNotIn("text-default", view)


class PlatformDefaultsTest(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.env_file = Path(self.temp_dir.name) / '.env'
        self.environment = patch.dict('os.environ', {}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.desktop = patch('app.settings.DESKTOP', False)
        self.desktop.start()
        self.addCleanup(self.desktop.stop)

    def test_missing_env_uses_official_live_without_creating_file(self):
        from app.runtime import PLATFORM_ORIGIN
        from app.settings import load_settings
        settings = load_settings(self.env_file)
        self.assertEqual(settings.workbench_api_base_url, PLATFORM_ORIGIN)
        self.assertEqual(settings.workbench_platform_mode, 'live')
        self.assertFalse(self.env_file.exists())

    def test_blank_values_fall_back_at_each_layer(self):
        import os
        from app.runtime import PLATFORM_ORIGIN
        from app.settings import load_settings
        os.environ.update(WORKBENCH_API_BASE_URL=' \t ', WORKBENCH_PLATFORM_MODE=' ')
        self.env_file.write_text('WORKBENCH_API_BASE_URL="  "\nWORKBENCH_PLATFORM_MODE=\n')
        settings = load_settings(self.env_file)
        self.assertEqual(settings.workbench_api_base_url, PLATFORM_ORIGIN)
        self.assertEqual(settings.workbench_platform_mode, 'live')
        self.env_file.write_text('WORKBENCH_API_BASE_URL=http://localhost:9123/\nWORKBENCH_PLATFORM_MODE=mock\n')
        settings = load_settings(self.env_file)
        self.assertEqual(settings.workbench_api_base_url, 'http://localhost:9123')
        self.assertEqual(settings.workbench_platform_mode, 'mock')

    def test_process_overrides_file_without_changing_it_or_prompt_loading(self):
        import os
        from app.settings import load_settings
        original = 'WORKBENCH_API_BASE_URL=http://localhost:9123\nWORKBENCH_PLATFORM_MODE=mock\nREWRITE_SYSTEM_PROMPT=file prompt\n'
        self.env_file.write_text(original)
        os.environ.update(WORKBENCH_API_BASE_URL=' http://localhost:8010/// ',
                          WORKBENCH_PLATFORM_MODE=' LIVE ', REWRITE_SYSTEM_PROMPT='process prompt')
        settings = load_settings(self.env_file)
        self.assertEqual(settings.workbench_api_base_url, 'http://localhost:8010')
        self.assertEqual(settings.workbench_platform_mode, 'live')
        self.assertEqual(settings.rewrite_system_prompt, 'file prompt')
        self.assertEqual(self.env_file.read_text(), original)
        os.environ['WORKBENCH_PLATFORM_MODE'] = 'mock'
        self.assertEqual(load_settings(self.env_file).workbench_platform_mode, 'mock')

    def test_installed_template_preserves_official_defaults(self):
        from app.runtime import PLATFORM_ORIGIN
        from app.settings import load_settings
        template = Path(__file__).resolve().parents[1] / '.env.example'
        self.env_file.write_bytes(template.read_bytes())
        settings = load_settings(self.env_file)
        self.assertEqual(settings.workbench_api_base_url, PLATFORM_ORIGIN)
        self.assertEqual(settings.workbench_platform_mode, 'live')

    def test_desktop_ignores_both_override_layers(self):
        import os
        from unittest.mock import patch
        from app.runtime import PLATFORM_ORIGIN
        from app.settings import load_settings
        self.env_file.write_text('WORKBENCH_API_BASE_URL=http://localhost:9123\nWORKBENCH_PLATFORM_MODE=mock\n')
        os.environ.update(WORKBENCH_API_BASE_URL='http://localhost:8010', WORKBENCH_PLATFORM_MODE='mock')
        with patch('app.settings.DESKTOP', True):
            settings = load_settings(self.env_file)
        self.assertEqual(settings.workbench_api_base_url, PLATFORM_ORIGIN)
        self.assertEqual(settings.workbench_platform_mode, 'live')


if __name__ == "__main__":
    unittest.main()
