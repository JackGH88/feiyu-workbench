"""本机共享服务配置。普通文件只保存非敏感字段，密钥使用独立系统密钥库。"""
from __future__ import annotations

import copy
import json
import os
import threading
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from app.plugins.credentials import (
    CredentialStore, CredentialStoreUnavailable, KeyringCredentialStore,
    MacKeychainCredentialStore,
)

from app.runtime import DATA_ROOT
KEYCHAIN_SERVICE = 'feiyu.standalone.providers'
CAPABILITIES = {
    'text': ('推理模型', ('deepseek', 'openai-compatible')),
    'image': ('图片生成', ('volcengine',)),
    'data': ('数据采集', ('tikhub',)),
    'parse': ('视频链接解析', ('snapany',)),
    'speech': ('语音转文字', ('qwen',)),
    'digital': ('数字人', ('chanjing', 'heygen', 'digital-human-platform')),
    'voice': ('配音', ('minimax', 'chanjing', 'heygen')),
}
DEFAULTS = {
    'deepseek': {'baseUrl': 'https://api.deepseek.com', 'model': 'deepseek-flash'},
    'openai-compatible': {'baseUrl': '', 'model': ''},
    'volcengine': {'model': 'Seedream-5.5'},
    'tikhub': {}, 'snapany': {},
    'qwen': {'model': 'qwen3-asr-flash'},
    'digital-human-platform': {'baseUrl': 'http://127.0.0.1:18327'},
    'chanjing': {'appId': ''}, 'heygen': {}, 'minimax': {},
}
ERRORS = {'credential', 'quota', 'rate', 'network', 'unsupported', 'upstream'}


class ConfigError(ValueError):
    """只携带可展示错误，不携带凭据或上游响应。"""


def secure_store() -> CredentialStore:
    for factory in (KeyringCredentialStore, MacKeychainCredentialStore):
        store = factory(service=KEYCHAIN_SERVICE)
        if store.available():
            return store
    raise CredentialStoreUnavailable('系统密钥库不可用，无法保存服务凭据。')


def validate_fields(provider: str, fields: dict) -> dict:
    if provider not in DEFAULTS or not isinstance(fields, dict):
        raise ConfigError('不支持的服务平台。')
    if set(fields) - set(DEFAULTS[provider]):
        raise ConfigError('配置中包含不支持的字段。')
    values = {**DEFAULTS[provider], **fields}
    if any(not isinstance(v, str) or len(v) > 2048 or any(ord(c) < 32 for c in v) for v in values.values()):
        raise ConfigError('配置格式不正确。')
    values = {k: v.strip() for k, v in values.items()}
    if any(not v for v in values.values()):
        raise ConfigError('请补全必要配置。')
    if 'baseUrl' in values:
        try:
            url = urlsplit(values['baseUrl'])
            host = (url.hostname or '').lower().rstrip('.')
            url.port  # Validate an explicitly supplied port.
        except ValueError:
            raise ConfigError('请检查服务地址格式和端口。') from None
        local_http = provider == 'digital-human-platform' and url.scheme == 'http' and host in ('127.0.0.1', 'localhost', '::1')
        if (url.scheme != 'https' and not local_http) or not host or url.username is not None or url.password is not None or url.query or url.fragment:
            raise ConfigError('请填写完整 HTTPS 地址，本机数字人平台也可使用 HTTP。地址不能含凭据、查询参数或片段。')
        if host == 'qqtoken.cc' or host.endswith('.qqtoken.cc'):
            raise ConfigError('独立版不能使用创作服务平台地址。')
        values['baseUrl'] = values['baseUrl'].rstrip('/')
    if provider == 'qwen' and values['model'] != 'qwen3-asr-flash':
        raise ConfigError('当前转写仅支持 Qwen3-ASR-Flash。')
    return values


class ProviderConfigStore:
    """单进程本机服务使用；同一 root 只创建一个实例。

    每次写入新凭据引用后原子提交元数据，文件提交失败时旧配置保持可用。
    验证结果绑定 revision，过期网络响应不能覆盖用户新配置。
    """
    def __init__(self, root: Path = DATA_ROOT, credentials: CredentialStore | None = None):
        self.path = Path(root) / 'providers.json'
        self._credentials = credentials
        self._lock = threading.RLock()
        self._state = self._load()

    @property
    def credentials(self):
        if self._credentials is None:
            self._credentials = secure_store()
        return self._credentials

    @staticmethod
    def _empty():
        return {'schemaVersion': 1, 'selections': {k: v[1][0] for k, v in CAPABILITIES.items()}, 'providers': {}}

    def _load(self):
        if not self.path.exists():
            return self._empty()
        try:
            value = json.loads(self.path.read_text())
            if value['schemaVersion'] != 1 or set(value['selections']) != set(CAPABILITIES):
                raise ValueError()
            if not isinstance(value['providers'], dict) or set(value['providers']) - set(DEFAULTS):
                raise ValueError()
            for capability, provider in value['selections'].items():
                if provider not in CAPABILITIES[capability][1]:
                    raise ValueError()
            for provider, entry in value['providers'].items():
                validate_fields(provider, entry['fields'])
                if entry['status'] not in ('saved', 'ok', 'error'):
                    raise ValueError()
                if not isinstance(entry['secretRef'], str) or not entry['secretRef'].startswith('standalone/'):
                    raise ValueError()
                uuid.UUID(entry['revision'])
                if entry.get('error') not in (None, *ERRORS):
                    raise ValueError()
            return value
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            raise ConfigError('服务配置文件损坏或版本不兼容，已保留原文件。') from None

    def _commit(self, value):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.path.with_name('.providers-' + uuid.uuid4().hex + '.tmp')
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w') as out:
                json.dump(value, out, ensure_ascii=False)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, self.path)
            self._state = value
        finally:
            tmp.unlink(missing_ok=True)

    def view(self):
        with self._lock:
            providers = {}
            for provider, defaults in DEFAULTS.items():
                entry = self._state['providers'].get(provider)
                providers[provider] = {
                    'fields': copy.deepcopy(entry['fields'] if entry else defaults),
                    'configured': bool(entry),
                    'status': entry['status'] if entry else 'empty',
                    'revision': entry['revision'] if entry else None,
                    'error': entry.get('error') if entry else None,
                    'verifications': copy.deepcopy(entry.get('verifications', {})) if entry else {},
                }
            return {'selections': dict(self._state['selections']), 'providers': providers}

    def plugin_credentials(self):
        """宿主内部读取共享凭据；不作为 HTTP 响应返回。"""
        with self._lock:
            result = {}
            for name in ('chanjing', 'heygen', 'minimax'):
                entry = self._state['providers'].get(name)
                if not entry:
                    continue
                secret = self.credentials.get(entry['secretRef'])
                if secret:
                    result[name] = {'appId': entry['fields']['appId'], 'secretKey': secret} if name == 'chanjing' else {'apiKey': secret}
            return json.dumps({'version': 1, 'providers': result}) if result else None

    def pin_capability(self, capability):
        with self._lock:
            values = self.resolve(capability)
            ref = 'standalone-task-' + uuid.uuid4().hex
            self.credentials.set(ref, json.dumps({'capability': capability, 'values': values}))
            return ref

    def pinned_capability(self, capability, ref):
        if not isinstance(ref, str) or not ref.startswith('standalone-task-'):
            raise ConfigError('任务凭据引用无效。')
        try:
            value = json.loads(self.credentials.get(ref) or '')
            if value['capability'] != capability or len(value['values']) != 4:
                raise ValueError()
            return tuple(value['values'])
        except (ValueError, KeyError, TypeError):
            raise ConfigError('原任务凭据不可用，不能改用新凭据重发。') from None

    def pin_plugin_credentials(self):
        with self._lock:
            value = self.plugin_credentials()
            if not value:
                raise ConfigError('请先配置数字人或配音渠道。')
            ref = 'standalone-video-task-' + uuid.uuid4().hex
            payload = json.loads(value)
            payload['revisions'] = {p: self._state['providers'][p]['revision'] for p in payload['providers']}
            self.credentials.set(ref, json.dumps(payload))
            return ref

    def record_plugin_generation(self, ref, provider, capability):
        payload = json.loads(self.pinned_plugin_credentials(ref))
        revision = payload.get('revisions', {}).get(provider)
        if revision:
            return self.record_verification(provider, revision, capability=capability, level='generation')
        return False

    def pinned_plugin_credentials(self, ref):
        if not isinstance(ref, str) or not ref.startswith('standalone-video-task-'):
            raise ConfigError('任务凭据引用无效。')
        value = self.credentials.get(ref)
        if not value:
            raise ConfigError('原任务凭据已不可用，不能改用新凭据查询。')
        return value

    def select(self, capability: str, provider: str):
        if capability not in CAPABILITIES or provider not in CAPABILITIES[capability][1]:
            raise ConfigError('服务用途与平台不匹配。')
        with self._lock:
            state = copy.deepcopy(self._state)
            state['selections'][capability] = provider
            self._commit(state)
        return self.view()

    def _delete_secret(self, ref):
        # 配置提交后清理旧值；清理失败不把已成功的提交报告成失败。
        # 孤立引用不再可从业务配置读取，也不会回退到旧密钥。
        try:
            self.credentials.delete(ref)
        except CredentialStoreUnavailable:
            pass

    def save(self, provider: str, fields: dict, secret: str | None = None):
        fields = validate_fields(provider, fields)
        if secret is not None and (not isinstance(secret, str) or not secret.strip() or len(secret) > 8192 or any(ord(c) < 32 for c in secret)):
            raise ConfigError('密钥格式不正确；清除请使用清除配置操作。')
        with self._lock:
            old = self._state['providers'].get(provider)
            if secret is None and not old:
                raise ConfigError('请填写 API Key 或 Secret Key。')
            revision = str(uuid.uuid4())
            ref = 'standalone/' + provider + '/' + revision if secret is not None else old['secretRef']
            if secret is not None:
                self.credentials.set(ref, secret.strip())
            state = copy.deepcopy(self._state)
            state['providers'][provider] = {'fields': fields, 'secretRef': ref, 'revision': revision, 'status': 'saved', 'error': None}
            try:
                self._commit(state)
            except Exception:
                if secret is not None:
                    self._delete_secret(ref)
                raise
            if old and old['secretRef'] != ref:
                self._delete_secret(old['secretRef'])
        return self.view()

    def clear(self, provider: str):
        if provider not in DEFAULTS:
            raise ConfigError('不支持的服务平台。')
        with self._lock:
            state = copy.deepcopy(self._state)
            old = state['providers'].pop(provider, None)
            self._commit(state)
            if old:
                self._delete_secret(old['secretRef'])
        return self.view()

    def reveal_secret(self, provider: str):
        """仅供用户主动点击显示；普通配置查询始终不返回密钥。"""
        with self._lock:
            if provider not in DEFAULTS:
                raise ConfigError('不支持的服务平台。')
            entry = self._state['providers'].get(provider)
            secret = self.credentials.get(entry['secretRef']) if entry else None
            if not secret:
                raise ConfigError('尚未保存密钥或系统密钥库中的凭据不可用。')
            return secret

    def balance_credentials(self, provider, overrides, secret):
        if provider not in DEFAULTS or set(overrides) - set(DEFAULTS[provider]):
            raise ConfigError('不支持的服务平台或配置字段。')
        with self._lock:
            entry = self._state['providers'].get(provider)
            fields = {**(entry['fields'] if entry else DEFAULTS[provider]), **overrides}
            if provider == 'chanjing' and not fields['appId'].strip():
                raise ConfigError('请填写蝉镜 App ID。')
            key = self.reveal_secret(provider) if secret is None else secret.strip()
            if not key or len(key) > 8192 or not key.isascii() or not key.isprintable():
                raise ConfigError('请检查密钥格式。')
            return fields, key

    def resolve(self, capability: str):
        """仅供后端适配器调用；返回值禁止发给前端或写入日志。"""
        if capability not in CAPABILITIES:
            raise ConfigError('不支持的服务用途。')
        with self._lock:
            provider = self._state['selections'][capability]
            entry = self._state['providers'].get(provider)
            if not entry:
                raise ConfigError('请先配置' + CAPABILITIES[capability][0] + '。')
            secret = self.credentials.get(entry['secretRef'])
            if not secret:
                raise ConfigError('凭据已不可用，请重新配置' + CAPABILITIES[capability][0] + '。')
            return provider, copy.deepcopy(entry['fields']), secret, entry['revision']

    def record_verification(self, provider: str, revision: str, error: str | None = None, *, capability=None, level="generation"):
        """仅由真实适配器测试结果调用，不开放给前端直接设置成功。"""
        if error is not None and error not in ERRORS:
            raise ConfigError('不支持的验证结果。')
        with self._lock:
            entry = self._state['providers'].get(provider)
            if not entry or entry['revision'] != revision:
                return False
            state = copy.deepcopy(self._state)
            state['providers'][provider].update(status='error' if error else 'ok', error=error)
            if capability:
                state['providers'][provider].setdefault('verifications', {})[capability] = {'status': 'error' if error else 'ok', 'level': level, 'error': error}
            self._commit(state)
            return True
