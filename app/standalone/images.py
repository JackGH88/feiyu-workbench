"""火山方舟封面适配；本地任务记录先落盘，未知提交不自动重发。"""
from __future__ import annotations
import asyncio
import base64
import io
import json
import os
import uuid
from pathlib import Path
from PIL import Image
from app.creation_image import CreationImageError
from .clients import ProviderError

MODEL_ID = 'doubao-seedream-5-5-261028'
ENDPOINT = 'https://ark.cn-beijing.volces.com/api/v3/images/generations'
SIZES = {'3:4': '1536x2048', '4:3': '2048x1536'}
_LOCKS = {}


def write_json(path, data):
    temporary = path.with_suffix('.tmp')
    fd = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as out:
        json.dump(data, out, ensure_ascii=False)
    temporary.replace(path)


def image_png(payload):
    try:
        value = payload['data'][0]['b64_json']
        if not isinstance(value, str) or len(value) > 90 * 1024**2:
            raise ValueError()
        raw = base64.b64decode(value, validate=True)
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            result = io.BytesIO()
            image.save(result, format='PNG')
            return result.getvalue()
    except (KeyError, IndexError, TypeError, ValueError, OSError, Image.DecompressionBombError):
        raise ProviderError('upstream', '火山方舟未返回有效图片；未自动重试生成。') from None


async def generate(providers, credentials, prompt, ratio, references=None):
    _, fields, key, _ = credentials
    if ratio not in SIZES:
        raise ProviderError('unsupported', '不支持的封面比例。')
    model = MODEL_ID if fields['model'] == 'Seedream-5.5' else fields['model']
    body = {'model': model, 'prompt': prompt, 'size': SIZES[ratio],
            'response_format': 'b64_json', 'stream': False,
            'watermark': False}
    if references:
        body['image'] = references
    payload = await providers.request('POST', ENDPOINT, key, body)
    return await asyncio.to_thread(image_png, payload)


class StandaloneImageClient:
    def __init__(self, providers, root):
        self.providers = providers
        self.root = Path(root) / 'image-jobs'
        self.business_context = {}

    async def upload_reference(self, path):
        """参考图直接用 Base64 随生成请求发送，不上传平台或对象存储。"""
        try:
            data = await asyncio.to_thread(Path(path).read_bytes)
            if not data or len(data) > 10 * 1024**2:
                raise ValueError()
            with Image.open(io.BytesIO(data)) as img:
                mime = Image.MIME.get(img.format)
                img.verify()
            if mime not in ('image/jpeg', 'image/png', 'image/webp'):
                raise ValueError()
            return 'data:' + mime + ';base64,' + base64.b64encode(data).decode()
        except (OSError, ValueError, Image.DecompressionBombError):
            raise CreationImageError('invalid_reference', '参考图需为有效 PNG、JPEG 或 WebP，且不超过 10MB。', terminal=True) from None

    def path(self, task_id):
        if not task_id.startswith('ark-') or len(task_id) != 36 or any(c not in '0123456789abcdef' for c in task_id[4:]):
            raise CreationImageError('invalid_task', '不是有效的独立版图片任务。', terminal=True)
        return self.root / (task_id + '.json')

    async def submit(self, prompt, ratios, *, reference_upload_ids=None):
        try:
            credentials = await self.providers.resolve('image')
            if any(ratio not in SIZES for ratio in ratios):
                raise ProviderError('unsupported', '不支持的封面比例。')
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            result = {}
            for ratio in ratios:
                task_id = 'ark-' + uuid.uuid4().hex
                await asyncio.to_thread(write_json, self.path(task_id), {
                    'status': 'pending', 'revision': credentials[3], 'prompt': prompt,
                    'ratio': ratio, 'references': reference_upload_ids or []})
                result[ratio] = task_id
            return result
        except ProviderError as exc:
            raise CreationImageError(exc.code, exc.message, terminal=True) from None

    async def await_task(self, task_id, ratio):
        path = self.path(task_id)
        lock = _LOCKS.setdefault(str(path), asyncio.Lock())
        async with lock:
            try:
                record = json.loads(path.read_text())
                output = path.with_suffix('.png')
                if record['ratio'] != ratio:
                    raise CreationImageError('invalid_task', '封面比例与任务不符。', terminal=True)
                if output.is_file():
                    return {'images': [{'url': 'local-result', 'index': 0, 'ok': True}]}
                if record['status'] == 'failed':
                    raise CreationImageError(record['code'], record['message'], terminal=True)
                if record['status'] != 'pending':
                    raise CreationImageError('image_status_unknown', '生成请求曾中断，供应商可能已计费；请在火山控制台核对后再手动生成。', terminal=True)
                credentials = await self.providers.resolve('image')
                if credentials[3] != record['revision']:
                    raise ProviderError('credential', '图片配置已变更，请重新发起封面生成。')
                record['status'] = 'submitting'
                await asyncio.to_thread(write_json, path, record)
                data = await generate(self.providers, credentials, record['prompt'], ratio, record['references'])
                temporary = output.with_suffix('.partial')
                await asyncio.to_thread(temporary.write_bytes, data)
                temporary.replace(output)
                await asyncio.to_thread(write_json, path, {'status': 'done', 'ratio': ratio})
                return {'images': [{'url': 'local-result', 'index': 0, 'ok': True}]}
            except ProviderError as exc:
                await asyncio.to_thread(write_json, path, {'status': 'failed', 'ratio': ratio, 'code': exc.code, 'message': exc.message})
                raise CreationImageError(exc.code, exc.message, terminal=True) from None
            except (OSError, ValueError, KeyError):
                raise CreationImageError('image_local_error', '本地图片任务读写失败；不会自动重新提交付费请求。') from None

    async def download(self, task_id, index, target):
        if index != 0:
            raise CreationImageError('invalid_result', '图片结果索引无效。', terminal=True)
        source = self.path(task_id).with_suffix('.png')
        try:
            data = await asyncio.to_thread(source.read_bytes)
            temporary = Path(target).with_suffix('.partial')
            await asyncio.to_thread(temporary.write_bytes, data)
            temporary.replace(target)
            return Path(target)
        except OSError:
            raise CreationImageError('image_save_failed', '图片已生成，本地保存失败，可恢复任务。') from None
