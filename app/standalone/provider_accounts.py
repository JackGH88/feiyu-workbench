"""Provider boundaries: stable public errors, normalized resources, no credential logging."""
from __future__ import annotations
import asyncio
import hashlib
import json
import math
import time
import httpx

class ProviderError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code

PROVIDERS = ('heygen', 'minimax', 'chanjing')

def amount(value,unit):
    if type(value) not in (int,float) or not math.isfinite(value): return {'available':False,'message':'平台未返回可用余额。'}
    return {'available':True,'amount':value,'unit':unit}


class BaseProvider:
    base=''
    def __init__(self, credential, *, client=None):
        self.credential=credential; self.client=client
    async def request(self,method,path,**kwargs):
        owns=self.client is None
        client=self.client or httpx.AsyncClient(timeout=90)
        try:
            response=await client.request(method,self.base+path,**kwargs)
            if response.status_code>=400:
                code={401:'unauthorized',403:'forbidden',429:'rate_limited'}.get(response.status_code,'upstream')
                raise ProviderError(code,{'unauthorized':'平台凭据无效，请重新核对。','forbidden':'平台权限不足。','rate_limited':'平台请求受限，请稍后重试。'}.get(code,'平台请求失败，请稍后重试。'))
            return response.json()
        except httpx.HTTPError: raise ProviderError('network','无法连接平台，请检查网络后重试。') from None
        except ValueError: raise ProviderError('invalid','平台响应格式异常。') from None
        finally:
            if owns: await client.aclose()
class MiniMaxProvider(BaseProvider):
    base='https://api.minimax.cn'
    async def call(self,path,body):
        raw=await self.request('POST',path,json=body,headers={'Authorization':'Bearer '+self.credential['apiKey']})
        code=(raw.get('base_resp') or {}).get('status_code')
        if code!=0:
            key='unauthorized' if code in (1004,2049) else 'insufficient_balance' if code==1008 else 'upstream'
            raise ProviderError(key,{'unauthorized':'MiniMax 凭据无效。','insufficient_balance':'MiniMax 余额不足。'}.get(key,'MiniMax 请求未完成，请检查所选音色和账户权限。'))
        return raw
    async def connection(self):
        await self.call('/v1/get_voice',{'voice_type':'voice_cloning'})
        return {'code':'connected','message':'MiniMax 连接正常。'}
    async def balance(self):
        return {'available':False,'message':'MiniMax 未提供已确认的通用余额查询接口，请前往控制台查看。','url':'https://platform.minimax.cn/console/recharge-records'}
class HeyGenProvider(BaseProvider):
    base = 'https://api.heygen.com'

    async def current_user(self):
        raw = await self.request('GET', '/v3/users/me', headers={'X-Api-Key': self.credential['apiKey']})
        user = raw.get('data')
        if raw.get('error') or not isinstance(user, dict) or not user:
            raise ProviderError('invalid', '平台未返回账户信息。')
        return user

    async def connection(self):
        await self.current_user()
        return {'code':'connected','message':'HeyGen 连接正常。'}
    async def balance(self):
        user=await self.current_user(); wallet=user.get('wallet') or {}
        if user.get('billing_type')=='wallet' and wallet.get('currency') in ('usd','credits'):
            return amount(wallet.get('remaining_balance'),wallet['currency'])
        return {'available':False,'message':'当前 HeyGen 账户未返回可查询余额，请前往控制台查看。','url':'https://app.heygen.com/'}
class ChanjingProvider(BaseProvider):
    base='https://open-api.chanjing.cc/open/v1'
    def _token_state(self):
        # Package upgrades and workspaces load separate Python modules. Keep the
        # cache on the host loop so all those modules share one app_id refresh
        # lock. Nothing secret is persisted, and locks never cross event loops.
        loop = asyncio.get_running_loop()
        name = '_workbench_chanjing_tokens_v1'
        states = getattr(loop, name, None)
        if states is None:
            states = {}
            setattr(loop, name, states)
        key = (self.base, self.credential['appId'])
        return states.setdefault(key, {'lock': asyncio.Lock(), 'token': None,
                                       'expires': 0, 'credential': None})

    async def _access_token(self, rejected=None):
        state = self._token_state()
        fingerprint = hashlib.sha256(self.credential['secretKey'].encode()).hexdigest()
        async with state['lock']:
            # A late 10400 from an older request must not invalidate a token
            # another request has already refreshed successfully.
            if (state['token'] and state['token'] != rejected
                    and state['credential'] == fingerprint
                    and time.monotonic() < state['expires']):
                return state['token']
            raw = await self.request('POST', '/access_token', json={
                'app_id': self.credential['appId'], 'secret_key': self.credential['secretKey']})
            data = raw.get('data') or {}
            if raw.get('code') != 0 or not data.get('access_token'):
                raise ProviderError('unauthorized', '蝉镜凭据无效，请核对 App ID 和 Secret Key。')
            # Official expire_in is a Unix timestamp; tolerate relative seconds
            # used by older responses. The documented default lifetime is 1 day.
            try:
                expiry = float(data.get('expire_in', 86400))
                ttl = expiry - time.time() if expiry > 1_000_000_000 else expiry
                if not math.isfinite(ttl):
                    ttl = 86400
            except (TypeError, ValueError):
                ttl = 86400
            ttl = max(0, min(ttl, 86400))
            state.update(token=data['access_token'], credential=fingerprint,
                         expires=time.monotonic() + max(0, ttl - min(60, ttl / 10)))
            return state['token']

    async def call(self,method,path,**kwargs):
        token = await self._access_token()
        raw = await self.request(method, path, headers={'access_token': token}, **kwargs)
        # Only an explicit authentication rejection is safe to replay. Never
        # retry timeouts, transport errors or arbitrary failed paid submissions.
        if raw.get('code') == 10400:
            token = await self._access_token(rejected=token)
            raw = await self.request(method, path, headers={'access_token': token}, **kwargs)
        if raw.get('code') != 0:
            code = raw.get('code')
            suffix = f'（错误码 {code}）' if type(code) is int else ''
            if code == 10400:
                raise ProviderError('upstream', '蝉镜授权已失效，请检查是否有其他应用反复刷新同一账号授权。' + suffix)
            raise ProviderError('upstream', '蝉镜请求未完成，请检查资源状态、额度和权限。' + suffix)
        return raw.get('data')
    async def connection(self):
        await self.call('GET','/user_info');return {'code':'connected','message':'蝉镜连接正常。'}
    async def balance(self):
        data=await self.call('GET','/user_duration');return amount(data.get('resi_total_bean'),'蝉豆')
def provider(name,credential,**kwargs):
    if name not in PROVIDERS: raise ProviderError('invalid','不支持的平台。')
    required=('appId','secretKey') if name=='chanjing' else ('apiKey',)
    if not credential or any(not credential.get(k) for k in required): raise ProviderError('credential_missing','请先在模型配置中配置对应平台凭据。')
    return {'heygen':HeyGenProvider,'minimax':MiniMaxProvider,'chanjing':ChanjingProvider}[name](credential,**kwargs)
