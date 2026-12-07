"""独立配置接口工厂；只供独立版装配，不注册到平台版 app.main。"""
from __future__ import annotations

import asyncio
from urllib.parse import urlsplit
from typing import Optional

from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, SecretStr

from app.plugins.credentials import CredentialStoreUnavailable
from .config import ConfigError, ProviderConfigStore


class SaveProvider(BaseModel):
    model_config = ConfigDict(extra='forbid')
    fields: dict[str, str]
    secret: Optional[SecretStr] = None


class SelectProvider(BaseModel):
    model_config = ConfigDict(extra='forbid')
    provider: str


def require_local(request: Request):
    host = request.url.hostname
    peer = request.client.host if request.client else ''
    if host not in ('localhost', '127.0.0.1', '::1') or peer not in ('127.0.0.1', '::1'):
        raise HTTPException(403, '配置接口仅允许本机访问。')
    origin = request.headers.get('origin')
    expected = urlsplit(str(request.base_url))
    if origin:
        supplied = urlsplit(origin)
        if (supplied.scheme, supplied.netloc) != (expected.scheme, expected.netloc):
            raise HTTPException(403, '不允许跨站访问配置接口。')
    if request.headers.get('sec-fetch-site') == 'cross-site':
        raise HTTPException(403, '不允许跨站访问配置接口。')


class RedactedRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def safe_handler(request: Request):
            try:
                return await handler(request)
            except RequestValidationError:
                # FastAPI 默认 422 的 input 字段可能回显密钥或未知配置字段。
                raise HTTPException(422, '配置请求格式不正确。') from None
        return safe_handler


def build_router(store: ProviderConfigStore, clients=None) -> APIRouter:
    router = APIRouter(prefix='/api/providers', route_class=RedactedRoute, dependencies=[Depends(require_local)])

    def call(action, *args):
        try:
            return action(*args)
        except ConfigError as exc:
            raise HTTPException(400, str(exc)) from None
        except CredentialStoreUnavailable:
            raise HTTPException(503, '系统密钥库不可用，请检查本机凭据存储。') from None
        except OSError:
            raise HTTPException(503, '配置保存失败，请检查本机数据目录。') from None

    @router.get('')
    def get_config():
        return call(store.view)

    @router.put('/selections/{capability}')
    def select(capability: str, data: SelectProvider):
        return call(store.select, capability, data.provider)

    @router.put('/{provider}')
    def save(provider: str, data: SaveProvider):
        return call(store.save, provider, data.fields, data.secret.get_secret_value() if data.secret is not None else None)

    @router.post('/{provider}/reveal')
    def reveal(provider: str, request: Request):
        # JSON-only prevents cross-origin simple form POSTs, including absent Origin.
        if request.headers.get('content-type', '').split(';')[0].strip() != 'application/json':
            raise HTTPException(415, '请从模型配置页面显示密钥。')
        secret = call(store.reveal_secret, provider)
        return JSONResponse({'secret': secret}, headers={'Cache-Control': 'no-store', 'Pragma': 'no-cache'})

    @router.post('/{provider}/balance')
    async def balance(provider: str, data: SaveProvider):
        if clients is None:
            raise HTTPException(503, '余额查询尚未启用。')
        from .clients import ProviderError
        secret = data.secret.get_secret_value() if data.secret is not None else None
        fields, key = await asyncio.to_thread(call, store.balance_credentials, provider, data.fields, secret)
        try:
            result = await asyncio.wait_for(clients.balance(provider, fields, key), timeout=15)
            return JSONResponse(result, headers={'Cache-Control': 'no-store'})
        except asyncio.TimeoutError:
            raise HTTPException(504, '余额查询超时，请稍后重试。') from None
        except ProviderError as exc:
            raise HTTPException(exc.status_code, exc.message) from None

    @router.delete('/{provider}')
    def clear(provider: str):
        return call(store.clear, provider)

    @router.get('/models/text')
    async def models():
        if clients is None:
            raise HTTPException(503, '模型适配器尚未启用。')
        from .clients import ProviderError
        try:
            return {'models': await clients.models()}
        except ProviderError as exc:
            raise HTTPException(exc.status_code, exc.message) from None
        except CredentialStoreUnavailable:
            raise HTTPException(503, '系统密钥库不可用。') from None

    @router.post('/test/{capability}')
    async def test(capability: str):
        if clients is None:
            raise HTTPException(503, '连接测试尚未启用。')
        from .clients import ProviderError
        try:
            return await clients.verify(capability)
        except ProviderError as exc:
            raise HTTPException(exc.status_code, exc.message) from None
        except CredentialStoreUnavailable:
            raise HTTPException(503, '系统密钥库不可用。') from None

    return router
