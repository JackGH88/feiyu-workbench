"""Download-only jobs. Never create a transcription task or workspace record."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import workbench
from .media_download import extract_douyin_url
from .subscription import SubscriptionError
from .standalone.clients import ProviderError

logger = logging.getLogger(__name__)


class VideoDownloadRequest(BaseModel):
    shareText: str = Field(min_length=1, max_length=10000)
    requestId: str = Field(min_length=1, max_length=128)


class DirectVideoDownloadClient:
    """Use only the standalone parse capability, with no platform or ASR calls."""
    def __init__(self, providers):
        self.providers = providers

    async def resolve_video(self, job, directory, save):
        if job.get("directParseSubmitted"):
            raise ProviderError("upstream", "原解析请求结果未知，请先核对服务商记录；未重复提交。")
        credentials = await self.providers.task_credentials("parse", directory)
        job["directParseSubmitted"] = True
        save(job)
        try:
            result = await self.providers.parse(job["url"], credentials=credentials)
        except ProviderError as exc:
            if exc.kind not in ("network", "upstream"):
                job["directParseSubmitted"] = False
                save(job)
            raise
        return {"mediaUrl": result["url"], "title": result.get("title"),
                "mediaType": result.get("mediaType", "video")}

    async def download_asset(self, url, target, **kwargs):
        return await self.providers.download(url, target)


class VideoDownloadStore:
    def __init__(self, root: Path):
        self.root = root
        self.jobs: dict[str, asyncio.Task] = {}

    def directory(self, job_id: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{64}", job_id):
            raise HTTPException(404, "下载任务不存在")
        directory = (self.root / job_id).resolve()
        if directory.parent != self.root.resolve():
            raise HTTPException(404, "下载任务不存在")
        return directory

    def read(self, job_id: str) -> dict:
        try:
            return json.loads((self.directory(job_id) / "job.json").read_text())
        except (OSError, ValueError):
            raise HTTPException(404, "下载任务不存在") from None

    def write(self, job: dict) -> None:
        directory = self.directory(job["id"])
        directory.mkdir(parents=True, exist_ok=True)
        temporary = directory / "job.json.tmp"
        temporary.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        temporary.replace(directory / "job.json")

    def create(self, account_id: str, owner: str, payload: VideoDownloadRequest, context: dict) -> dict:
        url = extract_douyin_url(payload.shareText)
        if not url:
            raise HTTPException(422, "请提供有效的抖音或视频号分享链接。")
        job_id = hashlib.sha256(json.dumps([owner, account_id, payload.requestId]).encode()).hexdigest()
        if (self.directory(job_id) / "job.json").exists():
            job = self.read(job_id)
            if job["url"] != url:
                raise HTTPException(409, "下载请求已用于其他链接，请重新提交。")
            return job
        job = {"id": job_id, "accountId": account_id, "owner": owner, "url": url,
               "phase": "queued", "message": "正在准备下载", "context": context,
               "parseIdempotencyKey": workbench.new_idempotency_key(), "parseTaskId": "",
               "mediaUrl": "", "filename": "视频.mp4", "retryable": False}
        self.write(job)
        return job

    @staticmethod
    def view(job: dict) -> dict:
        return {key: job.get(key) for key in ("id", "phase", "message", "filename", "retryable")}

    def start(self, job: dict, client, *, retry: bool = False) -> None:
        job_id = job["id"]
        if job_id in self.jobs or job["phase"] == "complete":
            return
        if job["phase"] == "failed" and not (retry and job.get("retryable")):
            return
        job.update(phase="queued", message="正在准备下载", retryable=False)
        self.write(job)
        self.jobs[job_id] = asyncio.create_task(self.run(job, client))
        self.jobs[job_id].add_done_callback(lambda _: self.jobs.pop(job_id, None))

    async def run(self, job: dict, client) -> None:
        target = self.directory(job["id"]) / "video.mp4"
        try:
            if not job.get("mediaUrl"):
                job.update(phase="parsing", message="正在解析视频链接", retryable=False)
                self.write(job)
                if isinstance(client, DirectVideoDownloadClient):
                    media = await client.resolve_video(job, self.directory(job["id"]), self.write)
                else:
                    if not job.get("parseTaskId"):
                        quoted = await workbench.quote_with_retry(client, workbench.SPEC_VIDEO_PARSE, "1")
                        created = await workbench._call_with_retry(lambda: client.video_parse(
                            quote_id=quoted.get("quoteId"), url=job["url"],
                            max_charge_points=workbench.quote_ceiling(quoted),
                            local_task_id=job["id"], account_label=job["context"].get("accountName"),
                            business_context=job["context"], idempotency_key=job["parseIdempotencyKey"]))
                        job["parseTaskId"] = workbench.task_id_of(created)
                        self.write(job)
                        if not job["parseTaskId"]:
                            raise SubscriptionError("status_pending", "解析结果暂未确认，请点击下载视频继续查询。")
                    view = await workbench.poll_task(client, job["parseTaskId"])
                    if view.get("status") != "succeeded":
                        error = view.get("error") or {}
                        message = error.get("message") if isinstance(error, dict) else str(error)
                        job.update(phase="failed", message=message or "视频解析失败，请检查分享链接。", retryable=False)
                        self.write(job)
                        return
                    result = await client.task_result(job["parseTaskId"])
                    media = result.get("result") or {}
                if media.get("mediaType") not in (None, "", "video"):
                    raise SubscriptionError("content_unavailable", "该链接不是可下载的视频。")
                job["mediaUrl"] = str(media.get("mediaUrl") or "")
                if not job["mediaUrl"]:
                    raise SubscriptionError("content_unavailable", "解析结果没有可下载的视频。")
                title = re.sub(r'[\x00-\x1f/\\:*?"<>|]', "_", str(media.get("title") or "视频"))[:80].strip(" .") or "视频"
                job["filename"] = title + ".mp4"
                self.write(job)
            job.update(phase="downloading", message="正在下载视频", retryable=False)
            self.write(job)
            if not target.is_file() or target.stat().st_size == 0:
                await client.download_asset(job["mediaUrl"], target, timeout=180.0)
            if not target.is_file() or target.stat().st_size == 0:
                raise OSError("Empty download")
            job.update(phase="complete", message="视频已就绪", retryable=False)
        except ProviderError as exc:
            unknown = bool(job.get("directParseSubmitted")) and not job.get("mediaUrl")
            job.update(phase="failed", message=("原解析请求结果未知，请先核对服务商记录；未重复提交。" if unknown else str(exc)),
                       retryable=not unknown and (bool(job.get("mediaUrl")) or exc.kind in ("credential", "quota", "rate")))
            target.unlink(missing_ok=True)
        except SubscriptionError as exc:
            expired = exc.code in {"media_link_expired", "result_expired"}
            transient = exc.code in {*workbench.TRANSIENT_POLL_CODES, "unreachable"}
            job.update(phase="failed", message=("视频直链已过期，请重新粘贴链接发起新的下载（将重新解析计费）。" if expired else str(exc)),
                       retryable=not expired and (bool(job.get("mediaUrl")) or transient))
            target.unlink(missing_ok=True)
        except Exception:
            logger.exception("video_download_failed id=%s", job["id"])
            job.update(phase="failed", message="视频下载失败，请稍后点击下载视频重试。", retryable=bool(job.get("mediaUrl")))
            target.unlink(missing_ok=True)
        self.write(job)


def build_router(store: VideoDownloadStore, service_factory, account_context, *, direct_providers=None):
    router = APIRouter(prefix="/api/accounts/{account_id}/video-downloads")

    def identity():
        if direct_providers is not None:
            return "standalone-local", DirectVideoDownloadClient(direct_providers)
        service = service_factory()
        try:
            service.business_client()
            owner = service.payment_owner()
            return owner, service.bound_business_client(owner)
        except SubscriptionError as exc:
            raise HTTPException(exc.status_code or 400, detail={"code": exc.code, "message": str(exc)}) from None

    def owned(account_id: str, job_id: str, owner: str):
        job = store.read(job_id)
        if job["accountId"] != account_id or job["owner"] != owner:
            raise HTTPException(404, "下载任务不存在")
        return job

    @router.post("")
    async def create(account_id: str, payload: VideoDownloadRequest):
        owner, client = identity()
        context = await account_context(account_id)
        job = store.create(account_id, owner, payload, context)
        store.start(job, client, retry=True)
        return store.view(job)

    @router.get("/{job_id}")
    async def status(account_id: str, job_id: str):
        owner, client = identity()
        job = owned(account_id, job_id, owner)
        # Resume interrupted local work with the persisted upstream task/key.
        store.start(job, client)
        return store.view(job)

    @router.get("/{job_id}/file")
    async def file(account_id: str, job_id: str):
        owner, _ = identity()
        job = owned(account_id, job_id, owner)
        directory = store.directory(job_id)
        path = (directory / "video.mp4").resolve()
        if job["phase"] != "complete" or path.parent != directory or not path.is_file():
            raise HTTPException(404, "视频尚未下载完成")
        return FileResponse(path, media_type="video/mp4", filename=job["filename"])

    return router
