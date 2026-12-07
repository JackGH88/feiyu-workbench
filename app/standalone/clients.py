"""独立渠道直连；无平台回退，不记录密钥、完整响应或带签名媒体链接。"""
from __future__ import annotations

import asyncio
import base64
from decimal import Decimal, InvalidOperation
import ipaddress
import json
import socket
from pathlib import Path
from urllib.parse import urlsplit, urljoin

import httpx

from app.creation_service import CreationServiceError
from .config import ConfigError

MESSAGES = {'credential': '凭据无效或服务未开通，请检查模型配置。', 'quota': '供应商额度不足，请前往服务商控制台充值。', 'rate': '供应商请求限流，请稍后重试。', 'network': '无法连接供应商，请检查网络。', 'unsupported': '供应商不支持该模型或输入，请检查模型配置。', 'upstream': '供应商返回异常，未自动重试付费请求。'}


class ProviderError(CreationServiceError):
    def __init__(self, kind, message=''):
        self.kind = kind
        super().__init__('provider_' + kind, message or MESSAGES[kind], status_code=400 if kind == 'unsupported' else 502)


def safe_url(url):
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or '').lower().rstrip('.')
        if parsed.scheme != 'https' or not host or parsed.username or parsed.password:
            raise ValueError()
        if host == 'qqtoken.cc' or host.endswith('.qqtoken.cc'):
            raise ValueError()
    except ValueError:
        raise ProviderError('unsupported', '链接必须为可访问的 HTTPS 地址，且不能使用创作服务平台。') from None
    return parsed


class DirectProviders:
    def __init__(self, store, transport=None):
        self.store, self.transport = store, transport

    async def resolve(self, capability):
        try:
            return await asyncio.to_thread(self.store.resolve, capability)
        except ConfigError as exc:
            raise ProviderError('credential', str(exc)) from None

    async def task_credentials(self, capability, directory):
        from .transcription import atomic_json
        path = Path(directory) / (capability + '-credentials.json')
        try:
            if path.exists():
                ref = json.loads(path.read_text())['ref']
            else:
                ref = await asyncio.to_thread(self.store.pin_capability, capability)
                atomic_json(path, {'ref': ref})
            return await asyncio.to_thread(self.store.pinned_capability, capability, ref)
        except (ConfigError, KeyError, ValueError):
            raise ProviderError('credential', '请检查模型配置；原任务凭据不可用时不会改用新 Key。') from None

    async def request(self, method, url, key, body=None):
        safe_url(url)
        try:
            async with httpx.AsyncClient(timeout=180, follow_redirects=False, transport=self.transport) as client:
                response = await client.request(method, url, headers={'Authorization': 'Bearer ' + key}, json=body)
        except httpx.HTTPError:
            raise ProviderError('network') from None
        if not response.is_success:
            kind = {401: 'credential', 403: 'credential', 402: 'quota', 429: 'rate', 400: 'unsupported', 404: 'unsupported'}.get(response.status_code, 'upstream')
            # 上游错误 code 可分类；原始 message 可能含凭据，绝不透传。
            try:
                error = response.json().get('error', {})
                code = str(error.get('code', '') if isinstance(error, dict) else '')
                if code.lower() in ('insufficient_quota', 'insufficient_balance', 'arrearage'):
                    kind = 'quota'
            except (ValueError, AttributeError):
                pass
            raise ProviderError(kind)
        try:
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError()
            return payload
        except ValueError:
            raise ProviderError('upstream') from None

    async def balance(self, provider, fields, key):
        missing = {'message': '当前账户未返回可用余额。'}
        unsupported = {'message': '当前平台暂不支持使用此 Key 查询余额。'}
        if provider == 'deepseek':
            if fields['baseUrl'].strip().rstrip('/') not in ('https://api.deepseek.com', 'https://api.deepseek.com/v1'):
                return unsupported
            data = await self.request('GET', 'https://api.deepseek.com/user/balance', key)
            rows = data.get('balance_infos')
            if not isinstance(rows, list):
                return missing
            amounts = [(r.get('total_balance'), r['currency']) for r in rows
                       if isinstance(r, dict) and r.get('currency') in ('CNY', 'USD')]
        elif provider == 'snapany':
            data = await self.request('GET', 'https://api.snapany.com/openapi/v1/credits/balance', key)
            amounts = [(data.get('balance'), '积分')]
        elif provider == 'tikhub':
            data = await self.request('GET', 'https://api.tikhub.io/api/v1/tikhub/user/get_user_info', key)
            if data.get('code') != 200:
                raise ProviderError('credential' if data.get('code') in (401, 403) else 'upstream')
            account = data.get('user_data')
            amounts = [(account.get('balance'), 'USD')] if isinstance(account, dict) else []
        elif provider in ('chanjing', 'heygen'):
            from .provider_accounts import provider as factory, ProviderError as plugin_error
            credentials = {'appId': fields['appId'].strip(), 'secretKey': key} if provider == 'chanjing' else {'apiKey': key}
            try:
                async with httpx.AsyncClient(timeout=20, transport=self.transport) as client:
                    result = await factory(provider, credentials, client=client).balance()
            except plugin_error as exc:
                kind = {'unauthorized': 'credential', 'forbidden': 'credential', 'rate_limited': 'rate',
                        'network': 'network'}.get(exc.code, 'upstream')
                raise ProviderError(kind) from None
            if not result.get('available'):
                return missing
            amounts = [(result['amount'], result['unit'])]
        else:
            return unsupported

        balances = []
        for value, unit in amounts:
            try:
                amount = Decimal(str(value))
            except InvalidOperation:
                continue
            if amount.is_finite():
                balances.append({'amount': str(amount), 'unit': 'USD' if unit == 'usd' else unit})
        return {'balances': balances} if balances else missing

    async def models(self):
        _, fields, key, _ = await self.resolve('text')
        payload = await self.request('GET', fields['baseUrl'] + '/models', key)
        rows = payload.get('data')
        if not isinstance(rows, list):
            raise ProviderError('upstream')
        return sorted({row['id'] for row in rows if isinstance(row, dict) and isinstance(row.get('id'), str) and 0 < len(row['id']) <= 256})

    async def text(self, *, messages, **options):
        _, fields, key, _ = await self.resolve('text')
        body = {'model': fields['model'], 'messages': messages, 'stream': False}
        for name in ('temperature', 'max_tokens', 'response_format'):
            if options.get(name) is not None:
                body[name] = options[name]
        payload = await self.request('POST', fields['baseUrl'] + '/chat/completions', key, body)
        try:
            choice = payload['choices'][0]
            content = choice['message']['content']
            if not isinstance(content, str) or not content.strip():
                raise ValueError()
            return {'content': content, 'finishReason': choice.get('finish_reason', '')}
        except (KeyError, IndexError, TypeError, ValueError):
            raise ProviderError('upstream') from None

    async def parse(self, url, *, credentials=None):
        safe_url(url)
        _, _, key, _ = credentials or await self.resolve('parse')
        payload = await self.request('POST', 'https://api.snapany.com/openapi/v1/extract/post', key, {'url': url})
        rows = payload.get('medias')
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and row.get('media_type') in ('video', 'audio') and isinstance(row.get('resource_url'), str):
                    safe_url(row['resource_url'])
                    return {'url': row['resource_url'], 'title': str(payload.get('title') or '')[:2000], 'mediaType': row['media_type']}
        raise ProviderError('unsupported', 'SnapAny 未返回可下载的音视频，请检查分享链接。')

    async def download(self, url, target):
        """媒体请求不携带 API Key；逐跳检查，不暴露本机/私网服务。"""
        target = Path(target)
        partial = target.with_suffix('.part')
        try:
            async with httpx.AsyncClient(timeout=180, follow_redirects=False, transport=self.transport) as client:
                for _ in range(6):
                    parsed = safe_url(url)
                    addresses = await asyncio.to_thread(socket.getaddrinfo, parsed.hostname, parsed.port or 443, 0, socket.SOCK_STREAM)
                    ips = [ipaddress.ip_address(a[4][0]) for a in addresses]
                    # TUN 代理常用 198.18/15 Fake-IP。只在此情形用公共 DNS 核验域名，
                    # 不把 benchmark 网段直接当公网放行，也不发送媒体路径或签名。
                    if ips and all(ip in ipaddress.ip_network('198.18.0.0/15') for ip in ips):
                        dns = await client.get('https://cloudflare-dns.com/dns-query', params={'name': parsed.hostname, 'type': 'A'}, headers={'Accept': 'application/dns-json'})
                        try:
                            payload = dns.json()
                            ips = [ipaddress.ip_address(r['data']) for r in payload.get('Answer', []) if r.get('type') in (1, 28)] if dns.status_code == 200 and payload.get('Status') == 0 else []
                        except (ValueError, TypeError, KeyError, AttributeError):
                            ips = []
                    if not ips or any(not ip.is_global for ip in ips):
                        raise ProviderError('unsupported', '下载地址指向本机或私有网络，已阻止访问。')
                    async with client.stream('GET', url) as response:
                        if response.is_redirect:
                            url = urljoin(url, response.headers.get('location', ''))
                            continue
                        if response.status_code != 200:
                            raise ProviderError('upstream', '媒体下载失败，链接可能已过期，请重新解析。')
                        total = 0
                        with partial.open('wb') as out:
                            async for block in response.aiter_bytes():
                                total += len(block)
                                if total > 2 * 1024**3:
                                    raise ProviderError('unsupported', '视频超过 2GB，请先下载并裁剪后再导入。')
                                out.write(block)
                        if not total:
                            raise ProviderError('upstream')
                        partial.replace(target)
                        return target
                raise ProviderError('upstream', '媒体下载重定向次数过多。')
        except (httpx.HTTPError, socket.gaierror):
            raise ProviderError('network') from None
        finally:
            partial.unlink(missing_ok=True)

    async def transcribe_chunk(self, path, *, credentials=None):
        _, fields, key, _ = credentials or await self.resolve('speech')
        data = await asyncio.to_thread(Path(path).read_bytes)
        if not data or len(data) > 10 * 1024**2:
            raise ProviderError('unsupported', '单段音频需为非空文件且不超过 10MB。')
        payload = await self.request('POST', 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions', key, {
            'model': fields['model'], 'stream': False,
            'messages': [{'role': 'user', 'content': [{'type': 'input_audio', 'input_audio': {'data': 'data:audio/mpeg;base64,' + base64.b64encode(data).decode()}}]}],
        })
        try:
            text = payload['choices'][0]['message']['content']
            if not isinstance(text, str):
                raise ValueError()
            return text.strip()
        except (KeyError, IndexError, TypeError, ValueError):
            raise ProviderError('upstream') from None

    async def verify_digital_platform(self, base_url, key):
        if not key.isascii() or not key.isprintable():
            raise ProviderError('credential', '请检查 API Key 格式。')
        try:
            async with httpx.AsyncClient(timeout=15, transport=self.transport, follow_redirects=False) as client:
                response = await client.get(base_url + '/v1/digital-human/config', headers={'Authorization': 'Bearer ' + key})
        except (httpx.HTTPError, httpx.InvalidURL):
            raise ProviderError('network', '无法连接数字人平台，请检查平台地址。') from None
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            if response.is_success and payload.get('ok') is True and isinstance(payload.get('data'), dict):
                return
            error = payload.get('error')
            if isinstance(error, dict) and isinstance(error.get('message'), str):
                reason = error['message'].replace(key, '••••')[:300]
                raise ProviderError('credential' if response.status_code in (401, 403) else 'upstream', reason)
        raise ProviderError('upstream', '未收到数字人平台的配置响应，请检查平台地址。')

    async def verify(self, capability):
        provider, fields, key, revision = await self.resolve(capability)
        try:
            if capability == 'text':
                # 列表鉴权不证明所选模型可以生成；使用真实最小生成请求。
                body = {'model': fields['model'], 'messages': [{'role': 'user', 'content': '回复 OK'}], 'max_tokens': 64}
                # 官方默认开启思考；短连接探测关闭思考，避免预算耗尽但正文为空。
                # 不向自定义兼容服务发送供应商专有字段。
                if provider == 'deepseek':
                    body['thinking'] = {'type': 'disabled'}
                result = await self.request('POST', fields['baseUrl'] + '/chat/completions', key, body)
                try:
                    if not isinstance(result['choices'][0]['message']['content'], str) or not result['choices'][0]['message']['content'].strip():
                        raise ValueError()
                except (KeyError, IndexError, TypeError, ValueError):
                    raise ProviderError('upstream') from None
            elif capability == 'image':
                from .images import generate
                await generate(self, (provider, fields, key, revision), '纯白背景上的一个蓝色圆形，无文字。', '3:4')
            elif capability == 'speech':
                sample = Path(__file__).parent / 'assets' / 'speech-test.mp3'
                text = await self.transcribe_chunk(sample, credentials=(provider, fields, key, revision))
                if not text:
                    raise ProviderError('upstream', '测试音频未识别出文字。')
            elif capability == 'data':
                payload = await self.request('GET', 'https://api.tikhub.io/api/v1/tikhub/user/get_user_info', key)
                if payload.get('code') not in (None, 200):
                    raise ProviderError('credential')
            elif provider == 'digital-human-platform':
                await self.verify_digital_platform(fields['baseUrl'], key)
            elif capability in ('digital', 'voice'):
                from .provider_accounts import provider as plugin_provider, ProviderError as PluginError
                values = {'appId': fields['appId'], 'secretKey': key} if provider == 'chanjing' else {'apiKey': key}
                try:
                    async with httpx.AsyncClient(timeout=90, transport=self.transport) as client:
                        await plugin_provider(provider, values, client=client).connection()
                except PluginError as exc:
                    kind = {'unauthorized':'credential','forbidden':'credential','insufficient_balance':'quota','rate_limited':'rate','network':'network'}.get(exc.code, 'upstream')
                    raise ProviderError(kind) from None
            elif capability == 'parse':
                await self.request('GET', 'https://api.snapany.com/openapi/v1/credits/balance', key)
            else:
                raise ProviderError('unsupported', '该渠道的连接测试尚未接入；配置可以保存，但不会标记验证通过。')
        except ProviderError as exc:
            if capability in ('text', 'parse', 'image', 'speech', 'data', 'digital', 'voice'):
                await asyncio.to_thread(self.store.record_verification, provider, revision, exc.kind, capability=capability)
            raise
        applied = await asyncio.to_thread(self.store.record_verification, provider, revision, capability=capability, level="credential" if capability in ("data", "parse", "digital", "voice") else "generation")
        if not applied:
            raise ProviderError('unsupported', '配置已修改，本次测试结果已失效，请重新测试。')
        return self.store.view()
