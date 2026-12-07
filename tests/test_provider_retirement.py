import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.settings import SettingsUpdate, load_settings, project_settings_view


def test_legacy_env_keys_are_ignored_while_platform_and_prompts_survive():
    with TemporaryDirectory() as directory:
        path = Path(directory) / '.env'
        path.write_text('media_service_API_KEY=old\ntext_service_API_KEY=old\nimage_API_KEY=old\n'
                        'audio_service_ASR_API_KEY=old\nTOS_ACCESS_KEY_ID=old\nTOS_SECRET_ACCESS_KEY=old\n'
                        'data_service_API_KEY=old\nCREATION_SERVICE_KEY=legacy\nCREATION_SERVICE_BASE_URL=http://old.invalid\n'
                        'WORKBENCH_API_BASE_URL=http://localhost:9123\n'
                        'WORKBENCH_PLATFORM_MODE=live\nREWRITE_SYSTEM_PROMPT=keep\n')
        settings = load_settings(path)
    for field in ('media_service_api_key', 'text_service_api_key', 'image_api_key', 'audio_service_asr_api_key',
                  'tos_access_key_id', 'tos_secret_access_key', 'data_service_api_key'):
        assert not hasattr(settings, field)
    assert settings.workbench_api_base_url == 'http://localhost:9123'
    assert settings.workbench_platform_mode == 'live'
    assert settings.rewrite_system_prompt == 'keep'
    assert not hasattr(settings, 'creation_service_key')
    assert 'creation' not in project_settings_view(settings)
    assert 'text-default' not in project_settings_view(settings)


@pytest.mark.parametrize('field', ['media_serviceApiKey', 'audio_serviceAsrApiKey', 'text_serviceApiKey',
                                  'tosAccessKeyId', 'tosSecretAccessKey'])
def test_supplier_keys_cannot_be_saved(field):
    with pytest.raises(ValidationError):
        SettingsUpdate(**{field: 'old'})


def test_old_download_and_model_endpoints_are_retired_without_provider_calls():
    from fastapi.testclient import TestClient
    from app import main
    with TestClient(main.app) as client:
        assert client.post('/api/downloads', json={'shareText': 'https://v.douyin.com/example/'}).status_code == 410
        assert client.post('/api/project-settings/model/test', json={'apiKey': 'old'}).status_code == 404
        assert client.get('/api/project-settings/model/key').status_code == 404


@pytest.mark.parametrize('field', ['creationServiceKey', 'creationServiceBaseUrl'])
def test_old_platform_key_configuration_is_rejected(field):
    with pytest.raises(ValidationError):
        SettingsUpdate(**{field: 'legacy'})


def test_old_platform_key_endpoints_do_not_read_or_probe_credentials():
    from fastapi.testclient import TestClient
    from app import main
    with TestClient(main.app) as client:
        for path in ('key', 'status'):
            assert client.get('/api/project-settings/creation/' + path).status_code == 410
        assert client.post('/api/project-settings/creation/test', json={'apiKey': 'old'}).status_code == 410
