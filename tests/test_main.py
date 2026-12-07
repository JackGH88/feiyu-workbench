import unittest
import asyncio
import base64
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

import app.main as main
from app.main import app
from app.publisher import PublishAssetsStore, PublisherError, PublisherService
from app.settings import AppSettings
from app.tasks import LocalTaskStore, TaskRecord
from app.workspace import WorkspaceStore


class FakePublisherService:
    def __init__(self):
        self.login_result = {
            "platform": "douyin",
            "status": "logged_in",
            "message": "已登录。",
            "loginUrl": "https://creator.example/login",
            "cookies": [{"name": "session", "value": "do-not-leak"}],
        }
        self.fill_result = {
            "taskId": "publish-task-1",
            "accountId": "ignored-account",
            "scriptId": "ignored-script",
            "platform": "douyin",
            "status": "queued",
            "message": "已排队。",
            "manualReviewUrl": "",
            "createdAt": "2026-08-10T01:00:00+00:00",
            "updatedAt": "2026-08-10T01:00:00+00:00",
            "cookies": "do-not-leak",
        }
        self.task_result = dict(self.fill_result)
        self.error = None
        self.opened = []
        self.fills = []
        self.dismissed = []
        self.prepared_for_deletion = []
        self.deletion_error = None
        self.prepared_for_move = []
        self.move_error = None
        self.close_count = 0
        self.deleted_identities = []

    def check_login(self, account_id, platform):
        if self.error:
            raise self.error
        return dict(self.login_result)

    def open_login(self, account_id, platform):
        if self.error:
            raise self.error
        self.opened.append((account_id, platform))
        result = dict(self.login_result)
        result.update(status="login_opened", message="已打开登录页。")
        return result

    def start_fill(self, account_id, script_id, platform, draft, assets):
        if self.error:
            raise self.error
        self.fills.append((account_id, script_id, platform, draft, assets))
        result = dict(self.fill_result)
        result.update(accountId=account_id, scriptId=script_id, platform=platform)
        return result

    def get_task(self, task_id):
        if self.error:
            raise self.error
        result = dict(self.task_result)
        result["taskId"] = task_id
        return result

    def dismiss_task(self, task_id):
        if self.error:
            raise self.error
        self.dismissed.append(task_id)
        return {"taskId": task_id, "status": "dismissed", "cookies": "do-not-leak"}

    def prepare_script_deletion(self, script_id):
        if self.deletion_error:
            raise self.deletion_error
        self.prepared_for_deletion.append(script_id)

    def prepare_script_move(self, script_id):
        if self.move_error:
            raise self.move_error
        self.prepared_for_move.append(script_id)

    def delete_account_identity(self, account_id):
        self.deleted_identities.append(account_id)

    def close(self):
        self.close_count += 1


class PublisherApiTest(unittest.TestCase):
    @staticmethod
    def _seed_drafts(store, script_id):
        store.save_title_candidates(script_id, {
            "douyin": [{
                "id": f"d-{index}",
                "title": f"抖音标题 {index}",
                "description": "发布描述",
                "topics": ["家居"],
            } for index in range(3)],
            "channels": [{
                "id": f"c-{index}",
                "shortTitle": f"短标题 {index}",
                "description": "视频号描述",
                "topics": ["生活"],
            } for index in range(3)],
        })

    def test_manual_covers_save_before_video_and_survive_later_uploads(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_blank_script(account["id"], "封面先上传")
            url = f"/api/scripts/{script['id']}/publish-assets"
            assets_store = PublishAssetsStore(root / "workspace", root / "downloads")
            with patch("app.main.workspace_store", store), patch("app.main.publish_assets_store", assets_store):
                with TestClient(app) as client:
                    for slot, name, data, mime in [
                        ("portrait", "portrait.png", b"portrait", "image/png"),
                        ("landscape", "landscape.jpg", b"landscape", "image/jpeg"),
                        ("portrait", "replacement.png", b"replacement", "image/png"),
                        ("video", "video.mp4", b"video", "video/mp4"),
                    ]:
                        response = client.put(url, files={slot: (name, data, mime)})
                        self.assertEqual(response.status_code, 200, response.text)
                        assets = response.json()
                        if slot != "video":
                            self.assertIsNone(assets["video"])
                        self.assertEqual(client.get(url).json(), assets)
                    self.assertEqual(assets["coverSources"], {"3:4": {"type": "manual"}, "4:3": {"type": "manual"}})
                    self.assertEqual(assets["covers"]["3:4"]["name"], "replacement.png")
                    self.assertEqual(assets["covers"]["4:3"]["name"], "landscape.jpg")
                    # Replacing a cover after video upload must retain that video.
                    response = client.put(url, files={"landscape": ("wide.png", b"wide", "image/png")})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()["video"], assets["video"])
                    self.assertEqual((root / "workspace" / assets["covers"]["3:4"]["path"]).read_bytes(), b"replacement")

    def test_publish_assets_accept_multipart_files_then_copy_per_script(self):
        """Returning source paths or sharing directories would expose files across scripts."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            downloads = root / "downloads"
            downloads.mkdir()
            generated = downloads / "generated-portrait.png"
            generated.write_bytes(b"generated-cover")
            external_landscape = root / "outside-landscape.jpg"
            external_landscape.write_bytes(b"landscape")
            store = WorkspaceStore(workspace, downloads)
            account = store.create_account("账号", "both")
            first = store.create_blank_script(account["id"], "第一条")
            second = store.create_blank_script(account["id"], "第二条")
            store.save_cover_state(first["id"], {
                "results": [{
                    "aspect": "3:4",
                    "imageUrl": "/api/files/generated-portrait.png",
                    "status": "success",
                    "message": "",
                }]
            })
            assets_store = PublishAssetsStore(workspace, downloads)
            with patch("app.main.workspace_store", store), patch("app.main.publish_assets_store", assets_store):
                with TestClient(app) as client, external_landscape.open("rb") as landscape_handle:
                    saved = client.put(
                        f"/api/scripts/{first['id']}/publish-assets",
                        files={
                            "video": ("selected.mp4", b"video-bytes", "video/mp4"),
                            "landscape": ("wide.jpg", landscape_handle, "image/jpeg"),
                        },
                    )
                    got = client.get(f"/api/scripts/{first['id']}/publish-assets")
                    untouched = client.get(f"/api/scripts/{second['id']}/publish-assets")

            self.assertEqual(saved.status_code, 200)
            self.assertEqual(got.json(), saved.json())
            self.assertEqual(untouched.json(), {"video": None, "covers": {}})
            assets = saved.json()
            self.assertEqual(set(assets), {"video", "covers", "coverSources"})
            self.assertEqual(set(assets["covers"]), {"3:4", "4:3"})
            self.assertEqual(assets["coverSources"], {
                "3:4": {"type": "generated", "imageUrl": "/api/files/generated-portrait.png"},
                "4:3": {"type": "manual"},
            })
            self.assertNotIn(str(root), saved.text)
            asset_dir = workspace / "scripts" / first["id"] / "publish-assets"
            self.assertEqual((asset_dir / "video.mp4").read_bytes(), b"video-bytes")
            self.assertEqual((asset_dir / "cover-3x4.png").read_bytes(), b"generated-cover")
            self.assertEqual((asset_dir / "cover-4x3.jpg").read_bytes(), b"landscape")

    def test_publish_assets_replace_saved_covers_with_latest_generated_results(self):
        """A regeneration must replace existing publish copies instead of reusing their old paths."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            downloads = root / "downloads"
            generated_dir = downloads / "generated"
            generated_dir.mkdir(parents=True)
            (generated_dir / "new-portrait.png").write_bytes(b"new-portrait")
            (generated_dir / "new-landscape.webp").write_bytes(b"new-landscape")
            store = WorkspaceStore(workspace, downloads)
            account = store.create_account("账号", "both")
            script = store.create_blank_script(account["id"], "重新生成封面")
            assets_store = PublishAssetsStore(workspace, downloads)
            with patch("app.main.workspace_store", store), patch("app.main.publish_assets_store", assets_store):
                with TestClient(app) as client:
                    initial = client.put(
                        f"/api/scripts/{script['id']}/publish-assets",
                        files={
                            "video": ("video.mp4", b"video", "video/mp4"),
                            "portrait": ("old-portrait.png", b"old-portrait", "image/png"),
                            "landscape": ("old-landscape.jpg", b"old-landscape", "image/jpeg"),
                        },
                    )
                    store.save_cover_state(script["id"], {"results": [
                        {"aspect": "3:4", "imageUrl": "/api/files/generated/new-portrait.png", "status": "success", "message": ""},
                        {"aspect": "4:3", "imageUrl": "/api/files/generated/new-landscape.webp", "status": "success", "message": ""},
                    ]})
                    refreshed = client.put(
                        f"/api/scripts/{script['id']}/publish-assets",
                        data={
                            "videoPath": initial.json()["video"]["path"],
                            "videoName": initial.json()["video"]["name"],
                        },
                    )

            self.assertEqual(initial.status_code, 200)
            self.assertEqual(refreshed.status_code, 200)
            self.assertEqual(refreshed.json()["covers"], {
                "3:4": {"name": "new-portrait.png", "path": f"scripts/{script['id']}/publish-assets/cover-3x4.png"},
                "4:3": {"name": "new-landscape.webp", "path": f"scripts/{script['id']}/publish-assets/cover-4x3.webp"},
            })
            asset_dir = workspace / "scripts" / script["id"] / "publish-assets"
            self.assertEqual((asset_dir / "cover-3x4.png").read_bytes(), b"new-portrait")
            self.assertEqual((asset_dir / "cover-4x3.webp").read_bytes(), b"new-landscape")

    def test_completed_generated_aspect_replaces_only_its_saved_publish_cover(self):
        """A completed 3:4 or 4:3 job refreshes only that publish-cover slot."""
        for refreshed_aspect, generated_name, old_other_name in (
            ("3:4", "new-portrait.png", "old-landscape.jpg"),
            ("4:3", "new-landscape.webp", "old-portrait.png"),
        ):
            with self.subTest(refreshed_aspect=refreshed_aspect), TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                workspace = root / "workspace"
                downloads = root / "downloads"
                covers = downloads / "covers"
                covers.mkdir(parents=True)
                video = root / "video.mp4"
                old_portrait = root / "old-portrait.png"
                old_landscape = root / "old-landscape.jpg"
                new_portrait = covers / "new-portrait.png"
                new_landscape = covers / "new-landscape.webp"
                video.write_bytes(b"video")
                old_portrait.write_bytes(b"old-portrait")
                old_landscape.write_bytes(b"old-landscape")
                new_portrait.write_bytes(b"new-portrait")
                new_landscape.write_bytes(b"new-landscape")
                store = WorkspaceStore(workspace, downloads)
                account = store.create_account("账号", "both")
                script = store.create_blank_script(account["id"], "重生成封面")
                assets_store = PublishAssetsStore(workspace, downloads)
                initial_assets = assets_store.save(
                    script["id"], video, old_portrait, old_landscape, None,
                )
                store.save_publish_assets(script["id"], initial_assets)
                store.save_cover_state(script["id"], {"results": [
                    {"aspect": "3:4", "imageUrl": "/api/files/covers/new-portrait.png", "status": "success", "message": ""},
                    {"aspect": "4:3", "imageUrl": "/api/files/covers/new-landscape.webp", "status": "success", "message": ""},
                ]})

                with patch("app.main.workspace_store", store), patch("app.main.publish_assets_store", assets_store):
                    main._refresh_publish_assets_after_cover_completion(script["id"], refreshed_aspect)

                assets = store.get_publish_assets(script["id"])
                asset_dir = workspace / "scripts" / script["id"] / "publish-assets"
                self.assertEqual(assets["covers"][refreshed_aspect]["name"], generated_name)
                self.assertEqual(
                    assets["coverSources"][refreshed_aspect],
                    {
                        "type": "generated",
                        "imageUrl": "/api/files/covers/new-portrait.png" if refreshed_aspect == "3:4"
                        else "/api/files/covers/new-landscape.webp",
                    },
                    "a completed generated cover records its source for later publish-page reconciliation",
                )
                self.assertEqual(
                    assets["covers"]["4:3" if refreshed_aspect == "3:4" else "3:4"]["name"],
                    old_other_name,
                )
                if refreshed_aspect == "3:4":
                    self.assertEqual((asset_dir / "cover-3x4.png").read_bytes(), b"new-portrait")
                    self.assertEqual((asset_dir / "cover-4x3.jpg").read_bytes(), b"old-landscape")
                    with patch("app.main.workspace_store", store), patch("app.main.publish_assets_store", assets_store):
                        main._refresh_publish_assets_after_cover_completion(script["id"], "4:3")
                    self.assertEqual(
                        store.get_publish_assets(script["id"])["covers"],
                        {
                            "3:4": {"name": "new-portrait.png", "path": f"scripts/{script['id']}/publish-assets/cover-3x4.png"},
                            "4:3": {"name": "new-landscape.webp", "path": f"scripts/{script['id']}/publish-assets/cover-4x3.webp"},
                        },
                        "a later 4:3 completion retains the already refreshed 3:4 selection",
                    )
                else:
                    self.assertEqual((asset_dir / "cover-3x4.png").read_bytes(), b"old-portrait")
                    self.assertEqual((asset_dir / "cover-4x3.webp").read_bytes(), b"new-landscape")

    def test_completed_cover_without_publish_video_does_not_create_publish_assets(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            downloads = root / "downloads"
            (downloads / "covers").mkdir(parents=True)
            (downloads / "covers" / "new-portrait.png").write_bytes(b"new-portrait")
            store = WorkspaceStore(workspace, downloads)
            account = store.create_account("账号", "both")
            script = store.create_blank_script(account["id"], "尚未选择视频")
            assets_store = PublishAssetsStore(workspace, downloads)
            store.save_cover_state(script["id"], {"results": [{
                "aspect": "3:4", "imageUrl": "/api/files/covers/new-portrait.png", "status": "success", "message": "",
            }]})

            with patch("app.main.workspace_store", store), patch("app.main.publish_assets_store", assets_store):
                main._refresh_publish_assets_after_cover_completion(script["id"], "3:4")

            self.assertEqual(store.get_publish_assets(script["id"]), {"video": None, "covers": {}})

    def test_publish_reconciliation_preserves_manual_cover_and_migrates_legacy_generated_cover(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            downloads = root / "downloads"
            covers = downloads / "covers"
            covers.mkdir(parents=True)
            (covers / "new-portrait.png").write_bytes(b"new-portrait")
            manual_portrait = root / "manual-portrait.png"
            manual_portrait.write_bytes(b"manual-portrait")
            video = root / "video.mp4"
            video.write_bytes(b"video")
            store = WorkspaceStore(workspace, downloads)
            account = store.create_account("账号", "both")
            manual_script = store.create_blank_script(account["id"], "手动封面")
            legacy_script = store.create_blank_script(account["id"], "历史生成封面")
            assets_store = PublishAssetsStore(workspace, downloads)
            generated_state = {"results": [{
                "aspect": "3:4", "imageUrl": "/api/files/covers/new-portrait.png", "status": "success", "message": "",
            }]}
            store.save_cover_state(manual_script["id"], generated_state)
            store.save_cover_state(legacy_script["id"], generated_state)
            manual_assets = assets_store.save(manual_script["id"], video, manual_portrait, None, None)
            manual_assets["coverSources"] = {"3:4": {"type": "manual"}}
            store.save_publish_assets(manual_script["id"], manual_assets)
            legacy_assets = assets_store.save(legacy_script["id"], video, manual_portrait, None, None)
            store.save_publish_assets(legacy_script["id"], legacy_assets)

            with patch("app.main.workspace_store", store), patch("app.main.publish_assets_store", assets_store):
                with TestClient(app) as client:
                    manual = client.post(f"/api/scripts/{manual_script['id']}/publish-assets/reconcile-generated-covers")
                    legacy = client.post(f"/api/scripts/{legacy_script['id']}/publish-assets/reconcile-generated-covers")

            self.assertEqual(manual.status_code, 200)
            self.assertEqual(manual.json()["covers"]["3:4"]["name"], "manual-portrait.png")
            self.assertEqual(manual.json()["coverSources"]["3:4"], {"type": "manual"})
            with patch("app.main.workspace_store", store), patch("app.main.publish_assets_store", assets_store):
                main._refresh_publish_assets_after_cover_completion(manual_script["id"], "3:4")
            refreshed_manual = store.get_publish_assets(manual_script["id"])
            self.assertEqual(refreshed_manual["covers"]["3:4"]["name"], "new-portrait.png")
            self.assertEqual(
                refreshed_manual["coverSources"]["3:4"],
                {"type": "generated", "imageUrl": "/api/files/covers/new-portrait.png"},
                "a later successful regeneration overrides the manual choice for the same aspect",
            )
            self.assertEqual(legacy.status_code, 200)
            self.assertEqual(legacy.json()["covers"]["3:4"]["name"], "new-portrait.png")
            self.assertEqual(
                legacy.json()["coverSources"]["3:4"],
                {"type": "generated", "imageUrl": "/api/files/covers/new-portrait.png"},
            )
            with patch("app.main.workspace_store", store), patch(
                "app.main.publish_assets_store", assets_store
            ), patch.object(assets_store, "save", wraps=assets_store.save) as save_copy:
                unchanged = main._reconcile_generated_publish_covers(legacy_script["id"])
            self.assertFalse(save_copy.called, "an unchanged generated source is not copied again on later publish-page loads")
            self.assertEqual(unchanged, legacy.json())

    def test_publish_video_multipart_stream_exceeds_legacy_base64_cap(self):
        """A file over the old data-URL cap must stream without a giant Base64 JSON value."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            store = WorkspaceStore(workspace, root / "downloads")
            account = store.create_account("账号", "douyin")
            script = store.create_blank_script(account["id"], "大视频")
            assets_store = PublishAssetsStore(workspace, root / "downloads")
            source = root / "large.mp4"
            logical_size = 121 * 1024 * 1024
            with source.open("wb") as handle:
                handle.seek(logical_size - 1)
                handle.write(b"x")

            with patch("app.main.workspace_store", store), patch("app.main.publish_assets_store", assets_store):
                with TestClient(app) as client, source.open("rb") as handle:
                    response = client.put(
                        f"/api/scripts/{script['id']}/publish-assets",
                        files={"video": (source.name, handle, "video/mp4")},
                    )

            self.assertEqual(response.status_code, 200, response.text)
            saved_path = workspace / response.json()["video"]["path"]
            self.assertEqual(saved_path.stat().st_size, logical_size)
            self.assertNotIn("data", response.json()["video"])

    def test_slow_publish_asset_save_does_not_stall_health_requests(self):
        """The potentially GiB-scale final copy must not run on the API event loop."""
        started = threading.Event()
        release = threading.Event()

        class SlowPublishAssetsStore(PublishAssetsStore):
            def save(self, *args, **kwargs):
                started.set()
                if not release.wait(2):
                    raise RuntimeError("controlled publish asset save timed out")
                return super().save(*args, **kwargs)

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            store = WorkspaceStore(workspace, root / "downloads")
            account = store.create_account("账号", "douyin")
            script = store.create_blank_script(account["id"], "慢复制")
            assets_store = SlowPublishAssetsStore(workspace, root / "downloads")
            responsive = False

            with patch("app.main.workspace_store", store), patch(
                "app.main.publish_assets_store", assets_store
            ):
                with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as executor:
                    saving = executor.submit(
                        client.put,
                        f"/api/scripts/{script['id']}/publish-assets",
                        files={"video": ("video.mp4", b"video", "video/mp4")},
                    )
                    self.assertTrue(started.wait(1), "controlled store save did not start")
                    health = executor.submit(client.get, "/api/health")
                    try:
                        responsive = health.result(timeout=0.25).status_code == 200
                    except FutureTimeoutError:
                        responsive = False
                    finally:
                        release.set()

                    self.assertEqual(saving.result(timeout=1).status_code, 200)

            self.assertTrue(responsive, "publish asset copying blocked the API event loop")

    def test_overlapping_publish_asset_saves_keep_bytes_and_metadata_consistent(self):
        """Same-script save transactions must not interleave fixed paths and metadata."""
        first_at_metadata = threading.Event()
        second_saved = threading.Event()

        class InterleavingWorkspaceStore(WorkspaceStore):
            def save_publish_assets(self, script_id, assets):
                video_name = assets["video"]["name"]
                if video_name == "first.mp4":
                    first_at_metadata.set()
                    second_saved.wait(0.25)
                    return super().save_publish_assets(script_id, assets)
                result = super().save_publish_assets(script_id, assets)
                second_saved.set()
                return result

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            store = InterleavingWorkspaceStore(workspace, root / "downloads")
            account = store.create_account("账号", "douyin")
            script = store.create_blank_script(account["id"], "并发保存")
            assets_store = PublishAssetsStore(workspace, root / "downloads")

            with patch("app.main.workspace_store", store), patch(
                "app.main.publish_assets_store", assets_store
            ):
                with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as executor:
                    first = executor.submit(
                        client.put,
                        f"/api/scripts/{script['id']}/publish-assets",
                        files={"video": ("first.mp4", b"first-bytes", "video/mp4")},
                    )
                    self.assertTrue(first_at_metadata.wait(1))
                    second = executor.submit(
                        client.put,
                        f"/api/scripts/{script['id']}/publish-assets",
                        files={"video": ("second.mp4", b"second-bytes", "video/mp4")},
                    )
                    self.assertEqual(first.result(timeout=1).status_code, 200)
                    self.assertEqual(second.result(timeout=1).status_code, 200)

            saved = store.get_publish_assets(script["id"])["video"]
            expected_bytes = {
                "first.mp4": b"first-bytes",
                "second.mp4": b"second-bytes",
            }[saved["name"]]
            self.assertEqual((workspace / saved["path"]).read_bytes(), expected_bytes)

    def test_cancelled_publish_asset_save_keeps_staging_until_worker_finishes(self):
        """Cancelling the route must not delete a source still owned by the copy worker."""
        started = threading.Event()
        release = threading.Event()

        class BlockingPublishAssetsStore(PublishAssetsStore):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.worker_source = Path()

            def save(self, script_id, video_source, *args, **kwargs):
                self.worker_source = Path(video_source)
                started.set()
                if not release.wait(2):
                    raise RuntimeError("controlled publish asset save timed out")
                return super().save(script_id, video_source, *args, **kwargs)

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            store = WorkspaceStore(workspace, root / "downloads")
            account = store.create_account("账号", "douyin")
            script = store.create_blank_script(account["id"], "取消保存")
            asset_dir = workspace / "scripts" / script["id"] / "publish-assets"
            asset_dir.mkdir(parents=True)
            source = asset_dir / "video.mp4"
            source.write_bytes(b"video")
            relative_source = f"scripts/{script['id']}/publish-assets/video.mp4"
            assets_store = BlockingPublishAssetsStore(workspace, root / "downloads")

            async def cancel_during_copy():
                task = asyncio.create_task(
                    main.save_script_publish_assets(
                        script["id"],
                        video=None,
                        portrait=None,
                        landscape=None,
                        videoPath=relative_source,
                        videoName="video.mp4",
                        portraitPath=None,
                        portraitName=None,
                        landscapePath=None,
                        landscapeName=None,
                    )
                )
                self.assertTrue(await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=1))
                task.cancel()
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                retained_while_worker_active = assets_store.worker_source.is_file()
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                return retained_while_worker_active, assets_store.worker_source.exists()

            with patch("app.main.workspace_store", store), patch(
                "app.main.publish_assets_store", assets_store
            ):
                retained, left_after_worker = asyncio.run(cancel_during_copy())

            self.assertTrue(retained)
            self.assertFalse(left_after_worker)

    def test_publish_asset_save_preserves_concurrent_cover_state_update(self):
        """Worker metadata persistence must not overwrite another script field update."""
        publish_at_write = threading.Event()
        cover_saved = threading.Event()

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            store = WorkspaceStore(workspace, root / "downloads")
            account = store.create_account("账号", "douyin")
            script = store.create_blank_script(account["id"], "并发元数据")
            assets_store = PublishAssetsStore(workspace, root / "downloads")
            real_write_json = store._write_json

            def controlled_write_json(path, value):
                if isinstance(value, dict) and "publishAssets" in value:
                    publish_at_write.set()
                    cover_saved.wait(0.25)
                real_write_json(path, value)
                if isinstance(value, dict) and "coverState" in value:
                    cover_saved.set()

            with (
                patch("app.main.workspace_store", store),
                patch("app.main.publish_assets_store", assets_store),
                patch.object(store, "_write_json", side_effect=controlled_write_json),
            ):
                with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as executor:
                    publishing = executor.submit(
                        client.put,
                        f"/api/scripts/{script['id']}/publish-assets",
                        files={"video": ("video.mp4", b"video", "video/mp4")},
                    )
                    self.assertTrue(publish_at_write.wait(1))
                    saving_cover = executor.submit(
                        store.save_cover_state,
                        script["id"],
                        {"marker": "concurrent-cover"},
                    )
                    self.assertEqual(publishing.result(timeout=1).status_code, 200)
                    self.assertEqual(
                        saving_cover.result(timeout=1),
                        {"marker": "concurrent-cover"},
                    )

            final_script = store.get_script(script["id"])
            self.assertEqual(final_script.get("coverState"), {"marker": "concurrent-cover"})
            self.assertEqual(final_script["publishAssets"]["video"]["name"], "video.mp4")

    def test_saved_path_reuse_never_snapshots_a_concurrent_partial_overwrite(self):
        """Reference staging must share the transaction lock with fixed-path replacement."""
        overwrite_started = threading.Event()
        release_overwrite = threading.Event()
        reference_copied = threading.Event()

        class PausedOverwriteAssetsStore(PublishAssetsStore):
            def save(self, script_id, video_source, *args, **kwargs):
                if Path(video_source).read_bytes() == b"replacement-bytes":
                    destination = self._safe_asset_dir(script_id, create=True) / "video.mp4"
                    with destination.open("wb") as handle:
                        handle.write(b"partial")
                        handle.flush()
                        overwrite_started.set()
                        if not release_overwrite.wait(2):
                            raise RuntimeError("controlled overwrite timed out")
                return super().save(script_id, video_source, *args, **kwargs)

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            store = WorkspaceStore(workspace, root / "downloads")
            account = store.create_account("账号", "douyin")
            script = store.create_blank_script(account["id"], "引用并发")
            asset_dir = workspace / "scripts" / script["id"] / "publish-assets"
            asset_dir.mkdir(parents=True)
            saved_video = asset_dir / "video.mp4"
            saved_video.write_bytes(b"original-bytes")
            relative_video = f"scripts/{script['id']}/publish-assets/video.mp4"
            store.save_publish_assets(script["id"], {
                "video": {"name": "original.mp4", "path": relative_video},
                "covers": {},
            })
            assets_store = PausedOverwriteAssetsStore(workspace, root / "downloads")
            real_copy2 = main.shutil.copy2

            def recording_copy2(source, destination):
                result = real_copy2(source, destination)
                if Path(source) == saved_video and ".incoming-" in str(destination):
                    reference_copied.set()
                return result

            with (
                patch("app.main.workspace_store", store),
                patch("app.main.publish_assets_store", assets_store),
                patch("app.main.shutil.copy2", side_effect=recording_copy2),
            ):
                with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as executor:
                    replacing = executor.submit(
                        client.put,
                        f"/api/scripts/{script['id']}/publish-assets",
                        files={
                            "video": (
                                "replacement.mp4",
                                b"replacement-bytes",
                                "video/mp4",
                            )
                        },
                    )
                    self.assertTrue(overwrite_started.wait(1))
                    reusing = executor.submit(
                        client.put,
                        f"/api/scripts/{script['id']}/publish-assets",
                        data={"videoPath": relative_video, "videoName": "reused.mp4"},
                    )
                    reference_copied.wait(0.25)
                    release_overwrite.set()
                    self.assertEqual(replacing.result(timeout=1).status_code, 200)
                    self.assertEqual(reusing.result(timeout=1).status_code, 200)

            self.assertEqual(saved_video.read_bytes(), b"replacement-bytes")

    def test_publish_multipart_rejects_mime_extension_mismatch(self):
        """A trusted-looking extension cannot make an image upload a publish video."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            store = WorkspaceStore(workspace, root / "downloads")
            account = store.create_account("账号", "douyin")
            script = store.create_blank_script(account["id"], "类型校验")
            assets_store = PublishAssetsStore(workspace, root / "downloads")

            with patch("app.main.workspace_store", store), patch("app.main.publish_assets_store", assets_store):
                with TestClient(app) as client:
                    response = client.put(
                        f"/api/scripts/{script['id']}/publish-assets",
                        files={"video": ("looks-safe.mp4", b"image", "image/png")},
                    )

            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["detail"]["code"], "invalid_publish_asset_upload")

    def test_publish_multipart_enforces_explicit_byte_limit_without_overwrite(self):
        """An oversized streamed part must fail before replacing saved metadata or bytes."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            store = WorkspaceStore(workspace, root / "downloads")
            account = store.create_account("账号", "douyin")
            script = store.create_blank_script(account["id"], "大小限制")
            assets_store = PublishAssetsStore(workspace, root / "downloads")
            asset_dir = workspace / "scripts" / script["id"] / "publish-assets"
            asset_dir.mkdir(parents=True)
            existing = asset_dir / "video.mp4"
            existing.write_bytes(b"old")
            store.save_publish_assets(script["id"], {
                "video": {
                    "name": "old.mp4",
                    "path": f"scripts/{script['id']}/publish-assets/video.mp4",
                },
                "covers": {},
            })

            with (
                patch("app.main.workspace_store", store),
                patch("app.main.publish_assets_store", assets_store),
                patch("app.main._PUBLISH_VIDEO_MAX_BYTES", 4),
            ):
                with TestClient(app) as client:
                    response = client.put(
                        f"/api/scripts/{script['id']}/publish-assets",
                        files={"video": ("too-large.mp4", b"12345", "video/mp4")},
                    )

            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["detail"]["code"], "invalid_publish_asset_upload")
            self.assertEqual(existing.read_bytes(), b"old")
            self.assertEqual(store.get_publish_assets(script["id"])["video"]["name"], "old.mp4")

    def test_publish_assets_reject_malformed_upload_without_overwriting_saved_assets(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "douyin")
            script = store.create_blank_script(account["id"], "稿件")
            store.save_publish_assets(script["id"], {
                "video": {
                    "name": "existing.mp4",
                    "path": f"scripts/{script['id']}/publish-assets/video.mp4",
                },
                "covers": {},
            })
            fake_assets_store = PublishAssetsStore(root / "workspace", root / "downloads")

            with patch("app.main.workspace_store", store), patch("app.main.publish_assets_store", fake_assets_store):
                with TestClient(app) as client:
                    response = client.put(
                        f"/api/scripts/{script['id']}/publish-assets",
                        files={"video": ("bad.mp4", b"not-video", "image/png")},
                    )

            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["detail"]["code"], "invalid_publish_asset_upload")
            self.assertEqual(store.get_publish_assets(script["id"])["video"]["name"], "existing.mp4")

    def test_publish_assets_reject_dot_segment_filenames_as_serialized_client_errors(self):
        """Allowing '..' to reach write_bytes turns malformed input into an unhandled directory error."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "douyin")
            script = store.create_blank_script(account["id"], "稿件")
            assets_store = PublishAssetsStore(root / "workspace", root / "downloads")
            responses = []

            with patch("app.main.workspace_store", store), patch("app.main.publish_assets_store", assets_store):
                with TestClient(app, raise_server_exceptions=False) as client:
                    for name in (".", ".."):
                        responses.append(client.put(
                            f"/api/scripts/{script['id']}/publish-assets",
                            files={"video": (name, b"video", "video/mp4")},
                        ))

            for response in responses:
                self.assertGreaterEqual(response.status_code, 400)
                self.assertLess(response.status_code, 500)
                self.assertIn("detail", response.json())

    def test_publish_multipart_requires_slot_specific_mime_family_and_extension(self):
        """Ignoring MIME family lets image payloads masquerade as videos and vice versa."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_blank_script(account["id"], "素材类型")
            assets_store = PublishAssetsStore(root / "workspace", root / "downloads")
            payloads = [
                {"video": ("video.mp4", b"media", "image/png")},
                {"video": ("video.png", b"media", "video/mp4")},
                {
                    "video": ("video.mp4", b"media", "video/mp4"),
                    "portrait": ("cover.png", b"media", "video/mp4"),
                },
                {
                    "video": ("video.mp4", b"media", "video/mp4"),
                    "landscape": ("cover.mp4", b"media", "image/png"),
                },
            ]

            with patch("app.main.workspace_store", store), patch("app.main.publish_assets_store", assets_store):
                with TestClient(app) as client:
                    responses = [
                        client.put(f"/api/scripts/{script['id']}/publish-assets", files=payload)
                        for payload in payloads
                    ]

            for response in responses:
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["detail"]["code"], "invalid_publish_asset_upload")

    def test_publish_cover_uploads_with_the_same_filename_keep_each_aspect_bytes(self):
        """Materializing uploads by basename alone would overwrite one cover before copying."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            store = WorkspaceStore(workspace, root / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_blank_script(account["id"], "同名封面")
            assets_store = PublishAssetsStore(workspace, root / "downloads")
            with patch("app.main.workspace_store", store), patch("app.main.publish_assets_store", assets_store):
                with TestClient(app) as client:
                    response = client.put(
                        f"/api/scripts/{script['id']}/publish-assets",
                        files={
                            "video": ("video.mp4", b"video", "video/mp4"),
                            "portrait": ("cover.png", b"portrait", "image/png"),
                            "landscape": ("cover.png", b"landscape", "image/png"),
                        },
                    )

            self.assertEqual(response.status_code, 200)
            asset_dir = workspace / "scripts" / script["id"] / "publish-assets"
            self.assertEqual((asset_dir / "cover-3x4.png").read_bytes(), b"portrait")
            self.assertEqual((asset_dir / "cover-4x3.png").read_bytes(), b"landscape")

    def test_publish_assets_get_payload_roundtrips_when_replacing_one_cover(self):
        """Treating saved relative paths as CWD paths breaks independent cover replacement."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            store = WorkspaceStore(workspace, root / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_blank_script(account["id"], "替换封面")
            assets_store = PublishAssetsStore(workspace, root / "downloads")
            with patch("app.main.workspace_store", store), patch("app.main.publish_assets_store", assets_store):
                with TestClient(app) as client:
                    first = client.put(
                        f"/api/scripts/{script['id']}/publish-assets",
                        files={
                            "video": ("video.mp4", b"original-video", "video/mp4"),
                            "portrait": ("portrait.png", b"portrait", "image/png"),
                        },
                    )
                    existing = client.get(f"/api/scripts/{script['id']}/publish-assets").json()
                    replaced = client.put(
                        f"/api/scripts/{script['id']}/publish-assets",
                        data={
                            "videoPath": existing["video"]["path"],
                            "videoName": existing["video"]["name"],
                            "portraitPath": existing["covers"]["3:4"]["path"],
                            "portraitName": existing["covers"]["3:4"]["name"],
                        },
                        files={"landscape": ("landscape.png", b"landscape", "image/png")},
                    )

            self.assertEqual(first.status_code, 200)
            self.assertEqual(replaced.status_code, 200)
            asset_dir = workspace / "scripts" / script["id"] / "publish-assets"
            self.assertEqual((asset_dir / "video.mp4").read_bytes(), b"original-video")
            self.assertEqual((asset_dir / "cover-3x4.png").read_bytes(), b"portrait")
            self.assertEqual((asset_dir / "cover-4x3.png").read_bytes(), b"landscape")

    def test_fastapi_shutdown_closes_the_publisher_service(self):
        """Omitting shutdown cleanup leaves browser contexts and task snapshots behind."""
        fake = FakePublisherService()

        with patch("app.main.publisher_service", fake):
            with TestClient(app) as client:
                self.assertEqual(client.get("/api/health").status_code, 200)

        self.assertEqual(fake.close_count, 1)

    def test_publish_status_and_login_validate_account_platform_and_strip_private_state(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("抖音账号", "douyin")
            fake = FakePublisherService()
            fake.login_result["nickname"] = "真实平台账号"

            with patch("app.main.workspace_store", store), patch("app.main.publisher_service", fake):
                with TestClient(app) as client:
                    status = client.get(f"/api/accounts/{account['id']}/publish-status?platform=douyin")
                    login = client.post(f"/api/accounts/{account['id']}/publish-login", json={"platform": "douyin"})
                    other_platform = client.get(f"/api/accounts/{account['id']}/publish-status?platform=channels")

            self.assertEqual(status.json(), {
                "platform": "douyin",
                "status": "logged_in",
                "nickname": "真实平台账号",
                "message": "已登录。",
                "loginUrl": "https://creator.example/login",
            })
            self.assertEqual(login.json()["status"], "login_opened")
            self.assertNotIn("cookies", login.text)
            self.assertEqual(fake.opened, [(account["id"], "douyin")])
            self.assertEqual(other_platform.status_code, 200)
            self.assertEqual(other_platform.json()["platform"], "channels")

    def test_blocking_publish_status_does_not_stall_unrelated_api_requests(self):
        """Calling browser work on the async event loop stalls every request served by that loop."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "douyin")
            fake = FakePublisherService()
            started = threading.Event()
            release = threading.Event()

            def blocking_check_login(account_id, platform):
                started.set()
                release.wait(2)
                return dict(fake.login_result)

            fake.check_login = blocking_check_login
            responsive = False
            with patch("app.main.workspace_store", store), patch("app.main.publisher_service", fake):
                with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as executor:
                    blocked = executor.submit(
                        client.get,
                        f"/api/accounts/{account['id']}/publish-status?platform=douyin",
                    )
                    self.assertTrue(started.wait(1), "blocking publisher call did not start")
                    health = executor.submit(client.get, "/api/health")
                    try:
                        responsive = health.result(timeout=0.25).status_code == 200
                    except FutureTimeoutError:
                        responsive = False
                    finally:
                        release.set()
                    self.assertEqual(blocked.result(timeout=1).status_code, 200)

            self.assertTrue(responsive, "publisher browser work blocked the API event loop")

    def test_publish_fill_requires_assets_and_saved_platform_draft_then_forwards_both(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            store = WorkspaceStore(workspace, root / "downloads")
            account = store.create_account("抖音账号", "douyin")
            script = store.create_blank_script(account["id"], "发布稿")
            fake = FakePublisherService()

            with patch("app.main.workspace_store", store), patch("app.main.publisher_service", fake):
                with TestClient(app) as client:
                    no_assets = client.post(
                        f"/api/scripts/{script['id']}/publish-fill", json={"platform": "douyin"}
                    )
                    asset_path = workspace / "scripts" / script["id"] / "publish-assets" / "video.mp4"
                    asset_path.parent.mkdir(parents=True)
                    asset_path.write_bytes(b"video")
                    store.save_publish_assets(script["id"], {
                        "video": {
                            "name": "video.mp4",
                            "path": f"scripts/{script['id']}/publish-assets/video.mp4",
                        },
                        "covers": {},
                    })
                    for aspect, name in (("3:4", "portrait.png"), ("4:3", "landscape.png")):
                        (asset_path.parent / name).write_bytes(b"cover")
                    assets = store.get_publish_assets(script["id"])
                    assets["covers"] = {aspect: {"name": name, "path": f"scripts/{script['id']}/publish-assets/{name}"}
                                        for aspect, name in (("3:4", "portrait.png"), ("4:3", "landscape.png"))}
                    store.save_publish_assets(script["id"], assets)
                    no_draft = client.post(
                        f"/api/scripts/{script['id']}/publish-fill", json={"platform": "douyin"}
                    )
                    self._seed_drafts(store, script["id"])
                    started = client.post(
                        f"/api/scripts/{script['id']}/publish-fill", json={"platform": "douyin"}
                    )

            self.assertEqual(no_assets.status_code, 400)
            self.assertEqual(no_assets.json()["detail"]["code"], "publish_assets_required")
            self.assertEqual(no_draft.status_code, 400)
            self.assertEqual(no_draft.json()["detail"]["code"], "publish_draft_required")
            self.assertEqual(started.status_code, 200)
            self.assertEqual(started.json()["taskId"], "publish-task-1")
            self.assertNotIn("cookies", started.text)
            forwarded = fake.fills[0]
            self.assertEqual(forwarded[:3], (account["id"], script["id"], "douyin"))
            self.assertEqual(forwarded[3]["title"], "抖音标题 0")
            self.assertEqual(forwarded[4]["video"]["name"], "video.mp4")

    def test_publish_fill_requires_both_existing_owned_covers_on_both_platforms(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("双平台", "douyin")
            script = store.create_blank_script(account["id"], "素材门槛")
            self._seed_drafts(store, script["id"])
            directory = root / "workspace" / "scripts" / script["id"] / "publish-assets"
            directory.mkdir(parents=True)
            def asset(name):
                return {"name": name, "path": f"scripts/{script['id']}/publish-assets/{name}"}
            complete = {"video": asset("video.mp4"), "covers": {"3:4": asset("portrait.png"), "4:3": asset("landscape.png")}}
            fake = FakePublisherService()
            checks = []
            fake.check_login = lambda *args: (checks.append(args) or dict(fake.login_result))
            with patch("app.main.workspace_store", store), patch("app.main.publisher_service", fake), TestClient(app) as client:
                for platform in ("douyin", "channels"):
                    for missing in (("3:4", "4:3"), ("3:4",), ("4:3",)):
                        with self.subTest(platform=platform, missing=missing):
                            for name in ("video.mp4", "portrait.png", "landscape.png"):
                                (directory / name).write_bytes(b"asset")
                            assets = {"video": complete["video"], "covers": {k: v for k, v in complete["covers"].items() if k not in missing}}
                            store.save_publish_assets(script["id"], assets)
                            result = client.post(f"/api/scripts/{script['id']}/publish-fill", json={"platform": platform})
                            self.assertEqual(result.status_code, 400)
                            self.assertEqual(result.json()["detail"]["code"], "publish_assets_required")
                            for aspect in missing:
                                self.assertIn(aspect, result.json()["detail"]["message"])
                    for name in ("video.mp4", "portrait.png", "landscape.png"):
                        with self.subTest(platform=platform, lost_file=name):
                            store.save_publish_assets(script["id"], complete)
                            (directory / name).unlink()
                            result = client.post(f"/api/scripts/{script['id']}/publish-fill", json={"platform": platform})
                            self.assertEqual(result.status_code, 400)
                            self.assertEqual(result.json()["detail"]["code"], "publish_assets_required")
                            (directory / name).write_bytes(b"asset")
                self.assertEqual(fake.fills, [])
                self.assertEqual(checks, [], "invalid assets must not start browser login checks")
                for platform in ("douyin", "channels"):
                    store.save_publish_assets(script["id"], complete)
                    result = client.post(f"/api/scripts/{script['id']}/publish-fill", json={"platform": platform})
                    self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(len(fake.fills), 2)
                with patch.object(store, "get_publish_assets", side_effect=ValueError("发布素材路径无效。")):
                    result = client.post(f"/api/scripts/{script['id']}/publish-fill", json={"platform": "douyin"})
                    self.assertEqual(result.json()["detail"]["code"], "publish_assets_required")
                # A symlink to a foreign script is also rejected before browser work.
                (directory / "portrait.png").unlink()
                (directory / "portrait.png").symlink_to(root / "foreign.png")
                (root / "foreign.png").write_bytes(b"foreign")
                result = client.post(f"/api/scripts/{script['id']}/publish-fill", json={"platform": "douyin"})
                self.assertEqual(result.status_code, 400)
                self.assertEqual(result.json()["detail"]["code"], "publish_assets_required")
                self.assertEqual(len(fake.fills), 2)

    def test_assets_login_and_fill_reach_manual_review_without_final_publish(self):
        """Skipping the server-side login gate can launch a fill after the session expires."""
        class FakePage:
            def __init__(self):
                self.url = "about:blank"

            def goto(self, url):
                self.url = url

        class FakeSession:
            def __init__(self):
                self.page = FakePage()
                self.closed = False

            def new_page(self):
                return FakePage()

            def close(self):
                self.closed = True

        class FakeBrowserFactory:
            def __init__(self):
                self.calls = []

            def __call__(self, profile_path, *, headless):
                self.calls.append((Path(profile_path), headless))
                return FakeSession()

        class FakeAdapter:
            platform = "douyin"
            login_url = "https://creator.example/login"
            publish_url = "https://creator.example/editor"

            def __init__(self):
                self.logged_in = False
                self.fills = []

            def login_state(self, page):
                return "logged_in" if self.logged_in else "login_required"

            def fill(self, page, draft, assets):
                if not self.logged_in:
                    raise AssertionError("fill must not run before login is valid")
                self.fills.append({
                    "url": page.url,
                    "draft": dict(draft),
                    "video": Path(assets["video"]["path"]).read_bytes(),
                })

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            store = WorkspaceStore(workspace, root / "downloads")
            account = store.create_account("抖音账号", "douyin")
            script = store.create_blank_script(account["id"], "完整发布流程")
            self._seed_drafts(store, script["id"])
            adapter = FakeAdapter()
            browser_factory = FakeBrowserFactory()
            service = PublisherService(
                workspace,
                browser_factory=browser_factory,
                adapters={"douyin": adapter},
            )
            assets_store = PublishAssetsStore(workspace, root / "downloads")

            with (
                patch("app.main.workspace_store", store),
                patch("app.main.publish_assets_store", assets_store),
                patch("app.main.publisher_service", service),
            ):
                with TestClient(app) as client:
                    saved = client.put(
                        f"/api/scripts/{script['id']}/publish-assets",
                        files={"video": ("manual.mp4", b"selected-video", "video/mp4")},
                    )
                    complete_assets = store.get_publish_assets(script["id"])
                    for aspect, name in (("3:4", "portrait.png"), ("4:3", "landscape.png")):
                        cover_file = workspace / "scripts" / script["id"] / "publish-assets" / name
                        cover_file.write_bytes(b"cover")
                        complete_assets["covers"][aspect] = {"name": name, "path": f"scripts/{script['id']}/publish-assets/{name}"}
                    store.save_publish_assets(script["id"], complete_assets)
                    before_login = client.post(
                        f"/api/scripts/{script['id']}/publish-fill",
                        json={"platform": "douyin"},
                    )

                    self.assertEqual(saved.status_code, 200)
                    self.assertEqual(before_login.status_code, 400)
                    self.assertEqual(
                        before_login.json()["detail"]["code"],
                        "publish_login_required",
                    )

                    opened = client.post(
                        f"/api/accounts/{account['id']}/publish-login",
                        json={"platform": "douyin"},
                    )
                    adapter.logged_in = True  # Simulate the user's manual first login.
                    status = client.get(
                        f"/api/accounts/{account['id']}/publish-status?platform=douyin"
                    )
                    started = client.post(
                        f"/api/scripts/{script['id']}/publish-fill",
                        json={"platform": "douyin"},
                    )

                    deadline = time.monotonic() + 3
                    task = started.json()
                    while task.get("status") in {"queued", "running"} and time.monotonic() < deadline:
                        task = client.get(f"/api/publish-tasks/{task['taskId']}").json()
                        time.sleep(0.01)

                    self.assertEqual(opened.json()["status"], "login_opened")
                    self.assertEqual(status.json()["status"], "logged_in")
                    self.assertEqual(task["status"], "waiting_for_review")
                    self.assertEqual(task["manualReviewUrl"], adapter.publish_url)
                    self.assertIn("手动发布", task["message"])

            self.assertEqual(adapter.fills, [{
                "url": adapter.publish_url,
                "draft": {
                    "title": "抖音标题 0",
                    # Generated Douyin drafts omit the candidate description.
                    "description": "",
                    "topics": ["家居"],
                },
                "video": b"selected-video",
            }])
            self.assertTrue(any(not headless for _profile, headless in browser_factory.calls))

    def test_publisher_errors_are_serialized_safely_and_tasks_are_normalized(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            fake = FakePublisherService()

            with patch("app.main.workspace_store", store), patch("app.main.publisher_service", fake):
                with TestClient(app) as client:
                    task = client.get("/api/publish-tasks/task-safe")
                    fake.error = PublisherError("browser_unavailable", "无法启动浏览器。")
                    failed = client.get(f"/api/accounts/{account['id']}/publish-status?platform=douyin")
                    fake.error = PublisherError("publish_task_not_found", "任务不存在。")
                    missing = client.get("/api/publish-tasks/missing")

            self.assertEqual(task.json(), {
                "taskId": "task-safe",
                "accountId": "ignored-account",
                "scriptId": "ignored-script",
                "platform": "douyin",
                "status": "queued",
                "message": "已排队。",
                "manualReviewUrl": "",
                "createdAt": "2026-08-10T01:00:00+00:00",
                "updatedAt": "2026-08-10T01:00:00+00:00",
            })
            self.assertNotIn("cookies", task.text)
            self.assertEqual(failed.status_code, 503)
            self.assertEqual(failed.json()["detail"], {
                "code": "browser_unavailable",
                "message": "无法启动浏览器。",
            })
            self.assertEqual(missing.status_code, 404)
            self.assertEqual(missing.json()["detail"]["code"], "publish_task_not_found")

    def test_publish_task_dismiss_action_is_safe_and_sanitized(self):
        fake = FakePublisherService()

        with patch("app.main.publisher_service", fake):
            with TestClient(app) as client:
                response = client.delete("/api/publish-tasks/task-done")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"taskId": "task-done", "status": "dismissed"})
        self.assertEqual(fake.dismissed, ["task-done"])
        self.assertNotIn("cookies", response.text)


class PublicBrandingTest(unittest.TestCase):
    def test_root_and_openapi_identify_the_video_script_workbench(self):
        with TestClient(app) as client:
            home = client.get("/")
            openapi = client.get("/openapi.json")

        self.assertEqual(home.status_code, 200)
        self.assertIn("<title>飞鱼工作台 ·  Feiyu</title>", home.text)
        self.assertEqual(openapi.status_code, 200)
        self.assertEqual(openapi.json()["info"]["title"], "视频脚本工作台")


class TaskEndpointTest(unittest.TestCase):
    def test_link_script_rewrite_model_selection_round_trips(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_link_script(account["id"], "task-1")
            with patch("app.main.workspace_store", store), TestClient(app) as client:
                response = client.put(f"/api/scripts/{script['id']}/rewrite-model", json={"model": "text-option-2"})
                invalid = client.put(f"/api/scripts/{script['id']}/rewrite-model", json={"model": "other"})

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["selectedRewriteModel"], "text-option-2")
        self.assertEqual(invalid.status_code, 422)

    def test_account_rewrite_prompt_api_round_trips_multiline_content(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("提示词账号", "both")
            prompt = "第一行提示词\n第二行提示词"

            with patch("app.main.workspace_store", store):
                with TestClient(app) as client:
                    initial = client.get(f"/api/accounts/{account['id']}/rewrite-prompt")
                    saved = client.put(f"/api/accounts/{account['id']}/rewrite-prompt", json={"systemPrompt": prompt})
                    retention = client.put(
                        f"/api/accounts/{account['id']}/rewrite-prompt",
                        json={"templateId": "retention", "systemPrompt": "高留存提示词"},
                    )
                    restored = client.get(f"/api/accounts/{account['id']}/rewrite-prompt")
                    blank = client.put(f"/api/accounts/{account['id']}/rewrite-prompt", json={"systemPrompt": " \n "})
                    invalid_template = client.put(
                        f"/api/accounts/{account['id']}/rewrite-prompt",
                        json={"templateId": "other", "systemPrompt": "无效模板"},
                    )
                    missing = client.get("/api/accounts/missing/rewrite-prompt")

        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.json()["systemPrompt"], "请根据原脚本文案，生成一份主题相同、表达方式不同的视频仿写脚本。")
        self.assertEqual(initial.json()["selectedTemplateId"], "general")
        self.assertEqual([item["id"] for item in initial.json()["templates"]], ["general", "retention", "story"])
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["systemPrompt"], prompt)
        self.assertEqual(saved.json()["selectedTemplateId"], "general")
        self.assertEqual(retention.status_code, 200)
        self.assertEqual(retention.json()["systemPrompt"], "高留存提示词")
        self.assertEqual(retention.json()["selectedTemplateId"], "retention")
        self.assertEqual(restored.json()["systemPrompt"], "高留存提示词")
        self.assertEqual(restored.json()["selectedTemplateId"], "retention")
        self.assertEqual(blank.status_code, 422)
        self.assertEqual(invalid_template.status_code, 422)
        self.assertEqual(missing.status_code, 400)

    def test_legacy_task_creation_keeps_original_response_and_runner(self):
        """Moving legacy requests to the script runner would change their API contract."""
        created_task = TaskRecord(
            task_id="task-legacy",
            share_text="https://v.douyin.com/legacy",
            created_at="2026-08-05T00:00:00+00:00",
            updated_at="2026-08-05T00:00:00+00:00",
        )

        def discard_background_task(coroutine):
            coroutine.close()

        with patch("app.main.task_store.create", return_value=created_task), patch(
            "app.main.asyncio.create_task", side_effect=discard_background_task
        ) as schedule_task:
            with TestClient(app) as client:
                # Startup may resume existing local-only media jobs; assert only
                # the request-specific legacy task scheduling below.
                schedule_task.reset_mock()
                response = client.post("/api/tasks", json={"shareText": "https://v.douyin.com/legacy"})

        self.assertEqual(
            response.json(),
            {
                "taskId": "task-legacy",
                "phase": "queued",
                # 转写来源与创作服务费用档案是本次接入新增的两项，其余字段保持原样。
                "source": "link",
                "creationService": {},
                "message": "任务已创建，等待处理。",
                "errorCode": "",
                "rewriteStatus": "pending",
                "warningCode": "",
                "warningMessage": "",
                "createdAt": "2026-08-05T00:00:00+00:00",
                "updatedAt": "2026-08-05T00:00:00+00:00",
            },
        )
        schedule_task.assert_called_once()

    def test_task_endpoint_runs_the_pipeline_without_writing_a_script(self):
        """取消「链接仿写」后，任务接口只负责下载与转写，不再产出脚本。"""
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("艾瑞可", "douyin")
            created_task = TaskRecord(task_id="task-001", share_text="https://v.douyin.com/x")
            fake_task_store = MagicMock()
            fake_task_store.create.return_value = created_task
            fake_task_store.run = AsyncMock()

            with patch("app.main.workspace_store", store), patch("app.main.task_store", fake_task_store):
                with TestClient(app) as client:
                    response = client.post("/api/tasks", json={"shareText": "https://v.douyin.com/x"})

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["taskId"], "task-001")
            self.assertNotIn("scriptId", response.json())
            self.assertEqual(store.list_scripts(account["id"]), [])

    def test_task_endpoint_rejects_a_missing_share_link(self):
        fake_task_store = MagicMock()
        with patch("app.main.task_store", fake_task_store):
            with TestClient(app) as client:
                response = client.post("/api/tasks", json={"shareText": ""})

        self.assertEqual(response.status_code, 422)
        fake_task_store.create.assert_not_called()

    def test_failed_link_script_retries_in_place_with_its_saved_share_text(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("艾瑞可", "douyin")
            script = store.create_link_script(account["id"], "old-task", "https://v.douyin.com/x")
            store.mark_link_script(script["id"], "failed")
            retried_task = TaskRecord(task_id="new-task", share_text="https://v.douyin.com/x")

            with patch("app.main.workspace_store", store), patch(
                "app.main.task_store.create", return_value=retried_task
            ) as create_task, patch("app.main._schedule_link_task") as schedule_task:
                with TestClient(app) as client:
                    response = client.post(f"/api/scripts/{script['id']}/retry")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["script"]["id"], script["id"])
        self.assertEqual(response.json()["script"]["taskId"], "new-task")
        self.assertEqual(response.json()["script"]["processingStatus"], "processing")
        create_task.assert_called_once_with("https://v.douyin.com/x")
        schedule_task.assert_called_once_with("new-task", script["id"])

    def test_failed_link_script_delete_removes_its_script_and_task_directory(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            task_dir = root / "downloads" / "failed-video"
            task_dir.mkdir(parents=True)
            (task_dir / "task.json").write_text(json.dumps({"taskId": "failed-task", "phase": "failed"}), encoding="utf-8")
            (task_dir / "video.mp4").write_bytes(b"video")
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("艾瑞可", "douyin")
            script = store.create_link_script(account["id"], "failed-task", "https://v.douyin.com/x")
            store.mark_link_script(script["id"], "failed")
            task_store = LocalTaskStore(lambda: None)
            task_store._records["failed-task"] = TaskRecord(
                task_id="failed-task", share_text="https://v.douyin.com/x", phase="failed", directory=task_dir
            )

            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store):
                with TestClient(app) as client:
                    response = client.delete(f"/api/scripts/{script['id']}/task")

            self.assertEqual(response.status_code, 200)
            self.assertFalse(task_dir.exists())
            with self.assertRaisesRegex(ValueError, "脚本不存在"):
                store.get_script(script["id"])

    def test_failed_task_delete_accepts_a_task_that_failed_before_its_script_summary_updates(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            task_dir = root / "downloads" / "failed-before-sync"
            task_dir.mkdir(parents=True)
            (task_dir / "task.json").write_text(json.dumps({"taskId": "failed-before-sync", "phase": "failed"}), encoding="utf-8")
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("艾瑞可", "douyin")
            script = store.create_link_script(account["id"], "failed-before-sync", "https://v.douyin.com/x")
            task_store = LocalTaskStore(lambda: None)
            task_store._records["failed-before-sync"] = TaskRecord(
                task_id="failed-before-sync", share_text="https://v.douyin.com/x", phase="failed", directory=task_dir
            )

            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch(
                "app.main._cancel_link_script_jobs", new=AsyncMock()
            ) as cancel_jobs:
                with TestClient(app) as client:
                    response = client.delete(f"/api/scripts/{script['id']}/task")

            self.assertEqual(response.status_code, 200)
            cancel_jobs.assert_awaited_once_with("failed-before-sync")
            self.assertFalse(task_dir.exists())
            with self.assertRaisesRegex(ValueError, "脚本不存在"):
                store.get_script(script["id"])

    def test_linked_script_becomes_ready_with_completed_task_title(self):
        """Changing the complete branch must not leave a linked script processing."""
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("艾瑞可", "douyin")
            script = store.create_link_script(account["id"], "task-001")
            completed_task = TaskRecord(task_id="task-001", share_text="https://v.douyin.com/x", phase="complete")

            with patch("app.main.workspace_store", store), patch(
                "app.main.task_store.run", new=AsyncMock()
            ), patch("app.main.task_store.get", return_value=completed_task), patch(
                "app.main.task_store.workspace", return_value={"title": "完成的视频"}
            ):
                asyncio.run(main.run_task_for_script("task-001", script["id"]))

            saved_script = store.get_script(script["id"])
            self.assertEqual(saved_script["processingStatus"], "ready")
            self.assertEqual(saved_script["title"], "完成的视频")

    def test_linked_script_becomes_failed_when_task_fails(self):
        """Changing the failure branch must not report a failed task as processing."""
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("艾瑞可", "douyin")
            script = store.create_link_script(account["id"], "task-001")
            failed_task = TaskRecord(task_id="task-001", share_text="https://v.douyin.com/x", phase="failed")

            with patch("app.main.workspace_store", store), patch(
                "app.main.task_store.run", new=AsyncMock()
            ), patch("app.main.task_store.get", return_value=failed_task):
                asyncio.run(main.run_task_for_script("task-001", script["id"]))

            self.assertEqual(store.get_script(script["id"])["processingStatus"], "failed")

    def test_api_key_settings_endpoints_are_not_exposed(self):
        with TestClient(app) as client:
            read_response = client.get("/api/settings")
            write_response = client.put("/api/settings", json={"media_serviceApiKey": "controlled-secret"})

        self.assertEqual(read_response.status_code, 404)
        self.assertEqual(write_response.status_code, 404)
        self.assertNotIn("controlled-secret", write_response.text)

    def test_task_creation_blocks_when_pipeline_configuration_is_missing(self):
        with patch("app.main.task_store.create", side_effect=ValueError("语音服务语音、TOS 配置未完成。")):
            with TestClient(app) as client:
                response = client.post("/api/tasks", json={"shareText": "https://v.douyin.com/example/"})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "configuration_required")
        self.assertNotIn("API_KEY", response.text)

    def test_downloaded_video_in_its_own_folder_is_served(self):
        with TemporaryDirectory() as temp_dir:
            video_path = Path(temp_dir) / "我的视频_123" / "video.mp4"
            video_path.parent.mkdir()
            video_path.write_bytes(b"video-bytes")

            with patch("app.main.DOWNLOAD_DIR", Path(temp_dir)):
                with TestClient(app) as client:
                    response = client.get("/api/files/%E6%88%91%E7%9A%84%E8%A7%86%E9%A2%91_123/video.mp4")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"video-bytes")

    def test_downloaded_video_supports_byte_ranges_for_timeline_seeking(self):
        with TemporaryDirectory() as temp_dir:
            video_path = Path(temp_dir) / "可跳转视频" / "video.mp4"
            video_path.parent.mkdir()
            video_path.write_bytes(b"0123456789")

            with patch("app.main.DOWNLOAD_DIR", Path(temp_dir)):
                with TestClient(app) as client:
                    response = client.get(
                        "/api/files/%E5%8F%AF%E8%B7%B3%E8%BD%AC%E8%A7%86%E9%A2%91/video.mp4",
                        headers={"Range": "bytes=3-6"},
                    )

        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.content, b"3456")
        self.assertEqual(response.headers["accept-ranges"], "bytes")
        self.assertEqual(response.headers["content-range"], "bytes 3-6/10")
        self.assertEqual(response.headers["content-length"], "4")

    def test_downloaded_video_supports_safari_head_probe_and_head_range_probe(self):
        with TemporaryDirectory() as temp_dir:
            video_path = Path(temp_dir) / "可播放视频" / "video.mp4"
            video_path.parent.mkdir()
            video_path.write_bytes(b"0123456789")

            with patch("app.main.DOWNLOAD_DIR", Path(temp_dir)):
                with TestClient(app) as client:
                    full = client.head("/api/files/%E5%8F%AF%E6%92%AD%E6%94%BE%E8%A7%86%E9%A2%91/video.mp4")
                    ranged = client.head(
                        "/api/files/%E5%8F%AF%E6%92%AD%E6%94%BE%E8%A7%86%E9%A2%91/video.mp4",
                        headers={"Range": "bytes=3-6"},
                    )

        self.assertEqual(full.status_code, 200)
        self.assertEqual(full.content, b"")
        self.assertEqual(full.headers["accept-ranges"], "bytes")
        self.assertEqual(full.headers["content-length"], "10")
        self.assertEqual(full.headers["content-type"], "video/mp4")
        self.assertEqual(ranged.status_code, 206)
        self.assertEqual(ranged.content, b"")
        self.assertEqual(ranged.headers["content-range"], "bytes 3-6/10")
        self.assertEqual(ranged.headers["content-length"], "4")

    def test_account_and_blank_script_endpoints_persist_content_and_stage(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            with patch("app.main.workspace_store", store):
                with TestClient(app) as client:
                    account = client.post("/api/accounts", json={"name": "艾瑞可", "platform": "douyin"}).json()
                    script = client.post(
                        f"/api/accounts/{account['id']}/scripts", json={"title": "新中式沙发怎么选"}
                    ).json()
                    saved = client.put(
                        f"/api/scripts/{script['id']}/content", json={"content": "一条空白脚本"}
                    )
                    staged = client.patch(f"/api/scripts/{script['id']}/stage", json={"stage": "cover"})

        self.assertEqual(saved.status_code, 200)
        self.assertEqual(staged.json()["stage"], "cover")

    def test_workflow_status_endpoint_updates_a_script_and_rejects_unknown_values(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_blank_script(account["id"], "状态脚本")

            with patch("app.main.workspace_store", store), TestClient(app) as client:
                updated = client.patch(
                    f"/api/scripts/{script['id']}/workflow-status", json={"workflowStatus": "published"}
                )
                invalid = client.patch(
                    f"/api/scripts/{script['id']}/workflow-status", json={"workflowStatus": "unknown"}
                )
                persisted = store.get_script(script["id"])

        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["workflowStatus"], "published")
        self.assertEqual(persisted["workflowStatus"], "published")
        self.assertEqual(invalid.status_code, 422)

    def test_account_name_endpoint_renames_only_user_account_name(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("旧账号", "channels")
            system_account = store.list_accounts()[0]

            with patch("app.main.workspace_store", store), TestClient(app) as client:
                renamed = client.patch(f"/api/accounts/{account['id']}/name", json={"name": "  新账号  "})
                blank = client.patch(f"/api/accounts/{account['id']}/name", json={"name": "   "})
                system = client.patch(f"/api/accounts/{system_account['id']}/name", json={"name": "改名"})

            self.assertEqual(renamed.status_code, 200, renamed.text)
            self.assertEqual(renamed.json()["name"], "新账号")
            self.assertEqual(renamed.json()["platform"], "channels")
            self.assertEqual(blank.status_code, 422)
            self.assertEqual(system.status_code, 200)
            self.assertEqual(system.json()["name"], "改名")

    def test_default_account_api_delete_empty_restart_and_recreate(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            # All auxiliary cleanup is isolated: the default ID also exists in real installations.
            with patch("app.main.workspace_store", store), \
                 patch("app.main.publisher_service", FakePublisherService()), \
                 patch("app.main.review_store", MagicMock()), \
                 patch("app.main.monitor_store", MagicMock()), \
                 patch("app.main.radar_store", MagicMock()), \
                 patch("app.main.home_advice_store", MagicMock()), \
                 patch("app.main.home_advice_runtime.cancel", AsyncMock()), \
                 patch("app.main._cancel_review_jobs", AsyncMock()):
                client = TestClient(app)
                default, = client.get("/api/accounts").json()["items"]
                self.assertFalse(default["isSystem"])
                summary = client.get(f"/api/accounts/{default['id']}/deletion-summary")
                self.assertEqual(summary.status_code, 200)
                deleted = client.delete(f"/api/accounts/{default['id']}")
                self.assertEqual(deleted.status_code, 200, deleted.text)
                self.assertEqual(client.get("/api/accounts").json()["items"], [])
                restored = WorkspaceStore(root / "workspace", root / "downloads")
                with patch("app.main.workspace_store", restored):
                    self.assertEqual(client.get("/api/accounts").json()["items"], [])
                    created = client.post("/api/accounts", json={"name": "重新创建"})
                    self.assertEqual(created.status_code, 200, created.text)
                    self.assertEqual(client.get("/api/accounts").json()["items"], [created.json()])

    def test_delete_script_endpoint_removes_the_selected_script_and_its_assets(self):
        """Leaving the script file or its private assets behind makes deletion incomplete."""
        with TemporaryDirectory() as temp_dir:
            workspace_path = Path(temp_dir) / "workspace"
            store = WorkspaceStore(workspace_path, Path(temp_dir) / "downloads")
            account = store.create_account("账号", "douyin")
            script = store.create_blank_script(account["id"], "待删除脚本")
            asset_path = workspace_path / "scripts" / script["id"] / "publish-assets" / "cover.png"
            asset_path.parent.mkdir(parents=True)
            asset_path.write_bytes(b"cover")

            with patch("app.main.workspace_store", store):
                with TestClient(app) as client:
                    response = client.delete(f"/api/scripts/{script['id']}")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"deletedScriptId": script["id"]})
            self.assertEqual(store.list_scripts(account["id"]), [])
            self.assertFalse(asset_path.parent.parent.exists())

    def test_delete_ready_link_script_removes_its_task_directory_and_script_assets(self):
        """Leaving a ready task directory re-creates a supposedly deleted link script on startup."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            task_dir = root / "downloads" / "ready-task"
            task_dir.mkdir(parents=True)
            (task_dir / "video.json").write_text(json.dumps({"desc": "待删除视频"}, ensure_ascii=False), encoding="utf-8")
            (task_dir / "video.mp4").write_bytes(b"video")
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "douyin")
            script = store.create_link_script(account["id"], "ready-task", "https://v.douyin.com/x")
            store.mark_link_script(script["id"], "ready")
            asset_path = root / "workspace" / "scripts" / script["id"] / "publish-assets" / "cover.png"
            asset_path.parent.mkdir(parents=True)
            asset_path.write_bytes(b"cover")
            task_store = LocalTaskStore(lambda: None)
            publisher = FakePublisherService()

            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch("app.main.publisher_service", publisher):
                with TestClient(app) as client:
                    response = client.delete(f"/api/scripts/{script['id']}")

            self.assertEqual(response.status_code, 200)
            self.assertFalse(task_dir.exists())
            self.assertFalse(asset_path.parent.parent.exists())
            self.assertEqual(store.list_scripts(account["id"]), [])
            self.assertEqual(publisher.prepared_for_deletion, [script["id"]])

    def test_delete_script_is_blocked_while_publish_fill_is_active(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("账号", "douyin")
            script = store.create_blank_script(account["id"], "发布中脚本")
            publisher = FakePublisherService()
            publisher.deletion_error = PublisherError("publish_task_active", "发布填充任务仍在进行中。")

            with patch("app.main.workspace_store", store), patch("app.main.publisher_service", publisher):
                with TestClient(app) as client:
                    response = client.delete(f"/api/scripts/{script['id']}")

            self.assertEqual(response.status_code, 409)
            self.assertEqual(store.get_script(script["id"])["id"], script["id"])

    def test_move_script_endpoint_reassigns_the_script_after_publish_safety_check(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            source = store.create_account("来源账号", "both")
            target = store.create_account("目标账号", "both")
            script = store.create_blank_script(source["id"], "待移动脚本")
            publisher = FakePublisherService()

            with patch("app.main.workspace_store", store), patch("app.main.publisher_service", publisher):
                with TestClient(app) as client:
                    response = client.put(
                        f"/api/scripts/{script['id']}/account", json={"targetAccountId": target["id"]}
                    )

            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["accountId"], target["id"])
            self.assertEqual(store.list_scripts(source["id"]), [])
            self.assertEqual([item["id"] for item in store.list_scripts(target["id"])], [script["id"]])
            self.assertEqual(publisher.prepared_for_move, [script["id"]])

    def test_move_script_endpoint_rejects_active_publish_and_invalid_target(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            source = store.create_account("来源账号", "both")
            script = store.create_blank_script(source["id"], "待移动脚本")
            publisher = FakePublisherService()

            with patch("app.main.workspace_store", store), patch("app.main.publisher_service", publisher):
                with TestClient(app) as client:
                    publisher.move_error = PublisherError("publish_task_active", "发布流程仍在进行。")
                    blocked = client.put(
                        f"/api/scripts/{script['id']}/account", json={"targetAccountId": "missing-account"}
                    )
                    publisher.move_error = None
                    invalid = client.put(
                        f"/api/scripts/{script['id']}/account", json={"targetAccountId": "missing-account"}
                    )
                    same = client.put(
                        f"/api/scripts/{script['id']}/account", json={"targetAccountId": source["id"]}
                    )

            self.assertEqual(blocked.status_code, 409)
            self.assertEqual(invalid.status_code, 400)
            self.assertEqual(same.status_code, 400)
            self.assertEqual(store.get_script(script["id"])["accountId"], source["id"])

    def test_move_waits_for_publish_start_then_keeps_the_original_account(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            store = WorkspaceStore(workspace, root / "downloads")
            source = store.create_account("来源账号", "both")
            target = store.create_account("目标账号", "both")
            script = store.create_blank_script(source["id"], "发布中的脚本")
            asset_path = workspace / "scripts" / script["id"] / "publish-assets" / "video.mp4"
            asset_path.parent.mkdir(parents=True)
            asset_path.write_bytes(b"video")
            store.save_publish_assets(script["id"], {
                "video": {"name": "video.mp4", "path": f"scripts/{script['id']}/publish-assets/video.mp4"},
                "covers": {},
            })
            assets = store.get_publish_assets(script["id"])
            for aspect, name in (("3:4", "portrait.png"), ("4:3", "landscape.png")):
                (asset_path.parent / name).write_bytes(b"cover")
                assets["covers"][aspect] = {"name": name, "path": f"scripts/{script['id']}/publish-assets/{name}"}
            store.save_publish_assets(script["id"], assets)
            PublisherApiTest._seed_drafts(store, script["id"])
            publisher = FakePublisherService()
            login_started = threading.Event()
            release_login = threading.Event()
            publish_started = threading.Event()
            move_reached_store = threading.Event()
            original_move_script = store.move_script

            def blocking_login(account_id, platform):
                login_started.set()
                release_login.wait(2)
                return dict(publisher.login_result)

            def record_fill(account_id, script_id, platform, draft, assets):
                publisher.fills.append((account_id, script_id, platform, draft, assets))
                publish_started.set()
                result = dict(publisher.fill_result)
                result.update(accountId=account_id, scriptId=script_id, platform=platform)
                return result

            def reject_move_after_publish(script_id):
                if publish_started.is_set():
                    raise PublisherError("publish_task_active", "发布流程仍在进行。")
                publisher.prepared_for_move.append(script_id)

            publisher.check_login = blocking_login
            publisher.start_fill = record_fill
            publisher.prepare_script_move = reject_move_after_publish

            def tracked_move_script(script_id, target_account_id):
                move_reached_store.set()
                return original_move_script(script_id, target_account_id)

            store.move_script = tracked_move_script

            with patch("app.main.workspace_store", store), patch("app.main.publisher_service", publisher):
                with ThreadPoolExecutor(max_workers=2) as executor:
                    publish_future = executor.submit(
                        main.start_script_publish_fill,
                        script["id"],
                        main.PublishPlatformRequest(platform="douyin"),
                    )
                    self.assertTrue(login_started.wait(1))
                    move_future = executor.submit(
                        asyncio.run,
                        main.move_script(script["id"], main.ScriptAccountMoveRequest(targetAccountId=target["id"])),
                    )
                    self.assertFalse(
                        move_reached_store.wait(0.25),
                        "移动必须等待发布任务完成账号绑定后再触及脚本存储。",
                    )
                    release_login.set()
                    published = publish_future.result(timeout=2)
                    with self.assertRaises(HTTPException) as move_error:
                        move_future.result(timeout=2)

            self.assertEqual(published["accountId"], source["id"])
            self.assertEqual(move_error.exception.status_code, 409)
            self.assertEqual(publisher.fills[0][:3], (source["id"], script["id"], "douyin"))
            self.assertEqual(store.get_script(script["id"])["accountId"], source["id"])

    def test_move_rejects_accounts_reserved_for_deletion(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            source = store.create_account("来源账号", "both")
            target = store.create_account("待删除账号", "both")
            script = store.create_blank_script(source["id"], "待移动脚本")
            target_script = store.create_blank_script(target["id"], "用于阻塞删除")
            publisher = FakePublisherService()
            deletion_started = threading.Event()
            release_deletion = threading.Event()

            def blocking_deletion(script_id):
                if script_id == target_script["id"]:
                    deletion_started.set()
                    release_deletion.wait(2)
                publisher.prepared_for_deletion.append(script_id)

            publisher.prepare_script_deletion = blocking_deletion

            with patch("app.main.workspace_store", store), patch("app.main.publisher_service", publisher):
                with ThreadPoolExecutor(max_workers=2) as executor:
                    delete_future = executor.submit(asyncio.run, main.delete_account(target["id"]))
                    self.assertTrue(deletion_started.wait(1))
                    with self.assertRaises(HTTPException) as move_error:
                        asyncio.run(main.move_script(
                            script["id"], main.ScriptAccountMoveRequest(targetAccountId=target["id"])
                        ))
                    release_deletion.set()
                    deleted = delete_future.result(timeout=2)

            self.assertEqual(move_error.exception.status_code, 400)
            self.assertEqual(deleted["deletedAccountId"], target["id"])
            self.assertEqual(store.get_script(script["id"])["accountId"], source["id"])

    def test_move_rejects_a_source_account_reserved_for_deletion(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            source = store.create_account("待删除账号", "both")
            target = store.create_account("目标账号", "both")
            script = store.create_blank_script(source["id"], "待移动脚本")

            main._reserve_account_deletion(source["id"])
            try:
                with patch("app.main.workspace_store", store):
                    with self.assertRaises(HTTPException) as move_error:
                        asyncio.run(main.move_script(
                            script["id"], main.ScriptAccountMoveRequest(targetAccountId=target["id"])
                        ))
            finally:
                main._release_account_deletion(source["id"])

            self.assertEqual(move_error.exception.status_code, 400)
            self.assertEqual(store.get_script(script["id"])["accountId"], source["id"])

    def test_account_deletion_endpoints_remove_owned_scripts_assets_and_templates(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            task_dir = root / "downloads" / "account-task"
            task_dir.mkdir(parents=True)
            (task_dir / "task.json").write_text(json.dumps({"taskId": "account-task"}), encoding="utf-8")
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("待删除账号", "both")
            blank_script = store.create_blank_script(account["id"], "空白脚本")
            link_script = store.create_link_script(account["id"], "account-task", "https://v.douyin.com/x")
            store.create_cover_template(account["id"], {
                "label": "账号模板", "prompt": "产品特写", "accent": "#111", "images": [],
            })
            asset_path = root / "workspace" / "scripts" / blank_script["id"] / "publish-assets" / "cover.png"
            asset_path.parent.mkdir(parents=True)
            asset_path.write_bytes(b"cover")
            task_store = LocalTaskStore(lambda: None)
            task_store._records["account-task"] = TaskRecord(
                task_id="account-task", share_text="https://v.douyin.com/x", directory=task_dir
            )
            publisher = FakePublisherService()

            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch("app.main.publisher_service", publisher):
                with TestClient(app) as client:
                    summary = client.get(f"/api/accounts/{account['id']}/deletion-summary")
                    deleted = client.delete(f"/api/accounts/{account['id']}")

            self.assertEqual(summary.status_code, 200)
            self.assertEqual(summary.json(), {
                "account": {"id": account["id"], "name": "待删除账号"},
                "scriptCount": 2,
                "coverTemplateCount": 1,
                "topicCount": 0,
                "manualTaskCount": 0,
                "inspirationCount": 0,
            })
            self.assertEqual(deleted.status_code, 200)
            self.assertEqual(deleted.json()["deletedAccountId"], account["id"])
            self.assertEqual(set(deleted.json()["deletedScriptIds"]), {blank_script["id"], link_script["id"]})
            self.assertFalse(asset_path.parent.parent.exists())
            self.assertFalse(task_dir.exists())
            self.assertEqual(set(publisher.prepared_for_deletion), {blank_script["id"], link_script["id"]})
            self.assertEqual(publisher.deleted_identities, [account["id"]])

    def test_account_deletion_is_blocked_before_workspace_records_change_when_publish_is_active(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("发布中账号", "douyin")
            script = store.create_blank_script(account["id"], "发布中脚本")
            publisher = FakePublisherService()
            publisher.deletion_error = PublisherError("publish_task_active", "发布填充任务仍在进行中。")

            with patch("app.main.workspace_store", store), patch("app.main.publisher_service", publisher):
                with TestClient(app) as client:
                    response = client.delete(f"/api/accounts/{account['id']}")

            self.assertEqual(response.status_code, 409)
            self.assertEqual(store.get_script(script["id"])["id"], script["id"])
            self.assertIn(account["id"], [item["id"] for item in store.list_accounts()])

    def test_cancelling_link_script_jobs_stops_pipeline_and_media_workers(self):
        async def wait_forever():
            await asyncio.Event().wait()

        async def cancel_jobs():
            original_jobs = main._link_task_jobs, main._safari_compatibility_jobs, main._preview_poster_jobs
            main._link_task_jobs, main._safari_compatibility_jobs, main._preview_poster_jobs = {}, {}, {}
            try:
                jobs = [asyncio.create_task(wait_forever()) for _ in range(3)]
                main._link_task_jobs["processing-task"] = jobs[0]
                main._safari_compatibility_jobs["processing-task"] = jobs[1]
                main._preview_poster_jobs["processing-task"] = jobs[2]

                await main._cancel_link_script_jobs("processing-task")

                self.assertTrue(all(job.cancelled() for job in jobs))
            finally:
                main._link_task_jobs, main._safari_compatibility_jobs, main._preview_poster_jobs = original_jobs

        asyncio.run(cancel_jobs())

    def test_blank_script_title_endpoint_updates_blank_scripts_and_rejects_links(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("账号", "both")
            blank = store.create_blank_script(account["id"], "旧标题")
            link = store.create_link_script(account["id"], "task-link")

            with patch("app.main.workspace_store", store):
                with TestClient(app) as client:
                    response = client.put(f"/api/scripts/{blank['id']}/title", json={"title": "新的空白标题"})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json()["title"], "新的空白标题")
                    response = client.put(f"/api/scripts/{link['id']}/title", json={"title": "不可修改"})

        self.assertEqual(response.status_code, 400)

    def test_blank_script_title_endpoint_validates_trimmed_title_length(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_blank_script(account["id"], "旧标题")
            valid_title = "新" * 160

            with patch("app.main.workspace_store", store):
                with TestClient(app) as client:
                    accepted = client.put(f"/api/scripts/{script['id']}/title", json={"title": f"  {valid_title}  "})
                    rejected = client.put(f"/api/scripts/{script['id']}/title", json={"title": "新" * 161})

        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.json()["title"], valid_title)
        self.assertEqual(rejected.status_code, 400)

    def test_cover_state_endpoint_roundtrips_and_sanitizes(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            with patch("app.main.workspace_store", store):
                with TestClient(app) as client:
                    account = client.post("/api/accounts", json={"name": "艾瑞可", "platform": "douyin"}).json()
                    script = client.post(
                        f"/api/accounts/{account['id']}/scripts", json={"title": "封面脚本"}
                    ).json()
                    put = client.put(f"/api/scripts/{script['id']}/cover-state", json={"state": {
                        "prompt": "海边日落，人物剪影",
                        "ratio": "both",
                        "uploadedImages": [
                            {"id": "u1", "name": "参考图.png", "url": "/api/files/covers-refs/u1/参考图.png"},
                            {"id": "u2", "name": "参考图 B.png", "url": None, "nested": {"junk": True}},
                        ],
                        "results": [
                            {"aspect": "3:4", "imageUrl": "/api/files/covers/3x4.png", "status": "success", "message": ""},
                            {"aspect": "1:1", "imageUrl": "/api/files/covers/square.png", "status": "success", "message": ""},
                            {"aspect": "4:3", "imageUrl": "", "status": "failed", "message": "内容审核未通过"},
                        ],
                        "pendingJobs": [{"aspect": "4:3", "jobId": "job-1"}, {"aspect": "9:16", "jobId": "job-2"}],
                        "generatedReference": "upload",
                        "activeImageId": "u1",
                        "ratio": "both",
                        "extra": {"unexpected": True},
                    }})
                    got = client.get(f"/api/scripts/{script['id']}/cover-state")

        self.assertEqual(put.status_code, 200)
        state = got.json()["state"]
        self.assertEqual(state["prompt"], "海边日落，人物剪影")
        self.assertEqual(state["ratio"], "both")
        self.assertEqual(state["generatedReference"], "upload")
        self.assertEqual(len(state["uploadedImages"]), 1, "invalid uploaded images are dropped")
        self.assertEqual(state["uploadedImages"][0]["url"], "/api/files/covers-refs/u1/参考图.png")
        self.assertEqual(
            [result["aspect"] for result in state["results"]],
            ["3:4", "4:3"],
            "unsupported aspect results are dropped",
        )
        self.assertEqual(state["results"][1]["status"], "error", "non-success results are stored as errors")
        self.assertEqual(
            [job["aspect"] for job in state["pendingJobs"]],
            ["4:3"],
            "unsupported pending job aspects are dropped",
        )
        self.assertNotIn("extra", state, "unknown cover state fields are discarded")

    def test_cover_state_endpoint_rejects_missing_script(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            with patch("app.main.workspace_store", store):
                with TestClient(app) as client:
                    missing = client.get("/api/scripts/missing-script/cover-state")
                    put_missing = client.put(
                        "/api/scripts/missing-script/cover-state", json={"state": {"prompt": "x"}}
                    )

        self.assertEqual(missing.status_code, 400)
        self.assertEqual(put_missing.status_code, 400)
        self.assertEqual(missing.json()["detail"]["code"], "workspace_validation_failed")

    def test_stage_endpoint_retires_split_and_gates_write_on_a_reference_transcript(self):
        """拆片移到拆解视频后，编写只要求脚本真的有一份可用的原视频文案。"""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            download_dir = root / "downloads"
            eligible_dir = download_dir / "eligible"
            empty_dir = download_dir / "empty"
            eligible_dir.mkdir(parents=True)
            empty_dir.mkdir(parents=True)
            (eligible_dir / "transcript.txt").write_text("可用口播稿", encoding="utf-8")

            store = WorkspaceStore(root / "workspace", download_dir)
            account = store.create_account("账号", "douyin")
            blank_script = store.create_blank_script(account["id"], "空白稿")
            eligible_script = store.create_link_script(account["id"], "eligible-task")
            empty_script = store.create_link_script(account["id"], "empty-task")
            store.mark_link_script(eligible_script["id"], "ready")
            store.mark_link_script(empty_script["id"], "ready")

            task_store = LocalTaskStore(lambda: None)
            task_store._records["eligible-task"] = TaskRecord(
                task_id="eligible-task", share_text="link", phase="complete", directory=eligible_dir
            )
            task_store._records["empty-task"] = TaskRecord(
                task_id="empty-task", share_text="link", phase="complete", directory=empty_dir
            )

            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch(
                "app.tasks.DOWNLOAD_DIR", download_dir
            ):
                with TestClient(app) as client:
                    split_rejected = client.patch(
                        f"/api/scripts/{eligible_script['id']}/stage", json={"stage": "split"}
                    )
                    accepted = client.patch(
                        f"/api/scripts/{eligible_script['id']}/stage", json={"stage": "write"}
                    )
                    blank_rejected = client.patch(
                        f"/api/scripts/{blank_script['id']}/stage", json={"stage": "write"}
                    )
                    empty_rejected = client.patch(
                        f"/api/scripts/{empty_script['id']}/stage", json={"stage": "write"}
                    )
            blank_stage = store.get_script(blank_script["id"])["stage"]
            empty_stage = store.get_script(empty_script["id"])["stage"]

        self.assertEqual(split_rejected.status_code, 400)
        self.assertEqual(split_rejected.json()["detail"]["message"], "拆片已经移到「拆解视频」模块。")
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.json()["stage"], "write")
        self.assertEqual(blank_rejected.status_code, 400)
        self.assertEqual(empty_rejected.status_code, 400)
        self.assertEqual(
            empty_rejected.json()["detail"]["message"],
            "这条脚本还没有可用的原视频文案，先从「拆解视频」加入选题。",
        )
        self.assertEqual(blank_stage, "edit")
        self.assertEqual(empty_stage, "split")

    def test_link_script_stage_endpoint_rejects_edit_stage(self):
        """The removed edit module must not be reachable through the stage API for link scripts."""
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("账号", "both")
            link = store.create_link_script(account["id"], "task-link")
            blank = store.create_blank_script(account["id"], "空白稿")
            with patch("app.main.workspace_store", store):
                with TestClient(app) as client:
                    link_rejected = client.patch(f"/api/scripts/{link['id']}/stage", json={"stage": "edit"})
                    blank_accepted = client.patch(f"/api/scripts/{blank['id']}/stage", json={"stage": "edit"})

        self.assertEqual(link_rejected.status_code, 400)
        self.assertEqual(link_rejected.json()["detail"]["code"], "workspace_validation_failed")
        self.assertEqual(blank_accepted.status_code, 200)
        self.assertEqual(blank_accepted.json()["stage"], "edit")

    def test_blank_script_endpoint_generates_a_default_title_when_title_is_omitted(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("账号", "both")
            with patch("app.main.workspace_store", store):
                with TestClient(app) as client:
                    response = client.post(f"/api/accounts/{account['id']}/scripts", json={})

        self.assertEqual(response.status_code, 200)
        self.assertRegex(response.json()["title"], r"^未命名脚本 \d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

    def test_account_scripts_isolate_corrupt_script_files_without_exposing_them(self):
        secret = "task-6-regression-secret"
        with TemporaryDirectory() as temp_dir:
            workspace_dir = Path(temp_dir) / "workspace"
            store = WorkspaceStore(workspace_dir, Path(temp_dir) / "downloads")
            account = store.create_account("账号", "both")
            valid_script = store.create_blank_script(account["id"], "仍可读取的空白脚本")
            corrupt_script = workspace_dir / "scripts" / "corrupt-script.json"
            corrupt_script.write_text(f'{{"secret": "{secret}"', encoding="utf-8")

            with patch("app.main.workspace_store", store):
                with TestClient(app) as client:
                    response = client.get(f"/api/accounts/{account['id']}/scripts")

        self.assertEqual(response.status_code, 200)
        self.assertEqual([script["id"] for script in response.json()["items"]], [valid_script["id"]])
        self.assertNotIn(secret, response.text)

    def test_orphaned_link_script_workspace_returns_a_recoverable_failed_task(self):
        """A deleted task record must not make its retained link script impossible to open."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_link_script(account["id"], "missing-task", "https://v.douyin.com/example")
            store.mark_link_script(script["id"], "failed")
            task_store = LocalTaskStore(lambda: AppSettings())

            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store):
                with TestClient(app) as client:
                    response = client.get(f"/api/scripts/{script['id']}/workspace")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["script"]["id"], script["id"])
        self.assertEqual(payload["task"]["taskId"], "missing-task")
        self.assertEqual(payload["task"]["phase"], "failed")
        self.assertEqual(payload["task"]["errorCode"], "task_record_missing")
        self.assertIn("任务记录已丢失", payload["task"]["message"])

    def test_completed_link_workspace_serves_its_split_video_and_timed_transcript(self):
        """Removing media or segment fields would break the split workbench's real data contract."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            download_dir = root / "downloads"
            task_dir = download_dir / "completed-video"
            task_dir.mkdir(parents=True)
            (task_dir / "source.mp4").write_bytes(b"video-bytes")
            (task_dir / "transcript.txt").write_text("第一句。第二句。", encoding="utf-8")
            (task_dir / "video.json").write_text(
                json.dumps({"duration_seconds": 48}), encoding="utf-8"
            )
            store = WorkspaceStore(root / "workspace", download_dir)
            account = store.create_account("账号", "douyin")
            script = store.create_link_script(account["id"], "completed-task", "https://v.douyin.com/example")
            store.mark_link_script(script["id"], "ready")
            task_store = LocalTaskStore(lambda: None)
            task_store._records["completed-task"] = TaskRecord(
                task_id="completed-task",
                share_text="https://v.douyin.com/example",
                phase="complete",
                directory=task_dir,
            )

            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch(
                "app.main.DOWNLOAD_DIR", download_dir
            ), patch("app.tasks.DOWNLOAD_DIR", download_dir):
                with TestClient(app) as client:
                    response = client.get(f"/api/scripts/{script['id']}/workspace")
                    video_file = response.json()["task"]["videoFile"]
                    file_response = client.get(f"/api/files/{video_file}")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["task"]["videoFile"].endswith(".mp4"))
        self.assertEqual(response.json()["task"]["duration"], 48)
        self.assertEqual(response.json()["task"]["transcriptSegments"][0]["start"], 0.0)
        self.assertEqual(file_response.status_code, 200)
        self.assertEqual(file_response.headers["content-type"], "video/mp4")

    def test_completed_link_workspace_exposes_a_saved_cover_as_the_video_poster(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            download_dir = root / "downloads"
            task_dir = download_dir / "completed-video"
            task_dir.mkdir(parents=True)
            source = task_dir / "video.mp4"
            cover = task_dir / "video.cover.jpg"
            source.write_bytes(b"video-bytes")
            cover.write_bytes(b"cover-bytes")
            (task_dir / "video.json").write_text(json.dumps({"cover_file": str(cover)}), encoding="utf-8")
            task_store = LocalTaskStore(lambda: None)
            task_store._records["completed-task"] = TaskRecord(
                task_id="completed-task", share_text="link", phase="complete", directory=task_dir
            )

            with patch("app.tasks.DOWNLOAD_DIR", download_dir):
                workspace = task_store.workspace("completed-task")

        self.assertEqual(workspace["posterFile"], "completed-video/video.cover.jpg")
        self.assertEqual(workspace["posterStatus"], "ready")

    def test_file_endpoint_serves_supported_poster_images_without_broadening_file_access(self):
        with TemporaryDirectory() as temp_dir:
            poster_path = Path(temp_dir) / "视频封面" / "video.poster.jpg"
            poster_path.parent.mkdir()
            poster_path.write_bytes(b"poster-bytes")

            with patch("app.main.DOWNLOAD_DIR", Path(temp_dir)):
                with TestClient(app) as client:
                    response = client.get("/api/files/%E8%A7%86%E9%A2%91%E5%B0%81%E9%9D%A2/video.poster.jpg")
                    blocked = client.get("/api/files/%E8%A7%86%E9%A2%91%E5%B0%81%E9%9D%A2/video.json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/jpeg")
        self.assertEqual(response.content, b"poster-bytes")
        self.assertEqual(blocked.status_code, 404)

    def test_completed_link_workspace_prefers_a_ready_safari_compatibility_video(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            download_dir = root / "downloads"
            task_dir = download_dir / "completed-video"
            task_dir.mkdir(parents=True)
            (task_dir / "video.mp4").write_bytes(b"source-video")
            (task_dir / "video.safari.mp4").write_bytes(b"safari-video")
            (task_dir / "transcript.txt").write_text("可用口播稿", encoding="utf-8")

            task_store = LocalTaskStore(lambda: None)
            task_store._records["completed-task"] = TaskRecord(
                task_id="completed-task", share_text="link", phase="complete", directory=task_dir
            )
            with patch("app.tasks.DOWNLOAD_DIR", download_dir):
                workspace = task_store.workspace("completed-task")

        self.assertEqual(workspace["videoFile"], "completed-video/video.safari.mp4")
        self.assertEqual(workspace["safariCompatibility"], "ready")

    def test_opening_a_saved_split_stage_schedules_historical_safari_compatibility(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            download_dir = root / "downloads"
            task_dir = download_dir / "historical-video"
            task_dir.mkdir(parents=True)
            (task_dir / "video.mp4").write_bytes(b"source-video")
            (task_dir / "transcript.txt").write_text("可用口播稿", encoding="utf-8")
            store = WorkspaceStore(root / "workspace", download_dir)
            account = store.create_account("账号", "douyin")
            script = store.create_link_script(account["id"], "historical-task", "https://weixin.qq.com/sph/example")
            store.mark_link_script(script["id"], "ready")
            # 历史数据里仍可能留着拆片阶段，直接写入脚本文件模拟这一条。
            script_path = root / "workspace" / "scripts" / f"{script['id']}.json"
            legacy = json.loads(script_path.read_text(encoding="utf-8"))
            legacy["stage"] = "split"
            script_path.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
            task_store = LocalTaskStore(lambda: None)
            task_store._records["historical-task"] = TaskRecord(
                task_id="historical-task", share_text="link", phase="complete", directory=task_dir
            )

            with patch("app.main.workspace_store", store), patch("app.main.task_store", task_store), patch(
                "app.tasks.DOWNLOAD_DIR", download_dir
            ), patch("app.main._schedule_safari_compatibility") as schedule_compatibility, patch(
                "app.main._schedule_preview_poster"
            ) as schedule_poster:
                with TestClient(app) as client:
                    # Ignore startup's recovery scheduling for this persisted task.
                    schedule_compatibility.reset_mock()
                    schedule_poster.reset_mock()
                    response = client.get(f"/api/scripts/{script['id']}/workspace")

        self.assertEqual(response.status_code, 200)
        schedule_compatibility.assert_called_once_with("historical-task")
        schedule_poster.assert_called_once_with("historical-task")

    def test_task_rewrite_endpoint_allows_clearing_a_saved_draft(self):
        """A blank split draft must persist instead of failing validation after autosave starts."""
        with TemporaryDirectory() as temp_dir:
            task_dir = Path(temp_dir) / "task-clear"
            task_dir.mkdir()
            (task_dir / "task.json").write_text(
                json.dumps({"taskId": "task-clear", "phase": "complete"}), encoding="utf-8"
            )
            (task_dir / "rewrite.json").write_text(
                json.dumps({"content": "待清空的仿写稿"}, ensure_ascii=False), encoding="utf-8"
            )
            task_store = LocalTaskStore(lambda: AppSettings())
            task_store._records["task-clear"] = TaskRecord(
                task_id="task-clear", share_text="link", phase="complete", directory=task_dir
            )

            with patch("app.main.task_store", task_store):
                with TestClient(app) as client:
                    response = client.put("/api/tasks/task-clear/rewrite", json={"content": ""})

            saved = json.loads((task_dir / "rewrite.json").read_text(encoding="utf-8"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["rewrite"], "")
        self.assertEqual(saved["content"], "")


class HistoryEndpointTest(unittest.TestCase):
    def test_history_lists_completed_tasks_newest_first_with_source_and_author_fallbacks(self):
        with TemporaryDirectory() as temp_dir:
            download_dir = Path(temp_dir)
            older_task = download_dir / "older_task"
            newer_task = download_dir / "newer_task"
            older_task.mkdir()
            newer_task.mkdir()
            (older_task / "video.json").write_text(
                json.dumps(
                    {
                        "video_id": "old-id",
                        "desc": "较早的视频",
                        "fetch_time": "2026-08-03 10:00:00",
                        "author": {"nickname": "旧作者"},
                        "mediaMetadata": {"text": "较早的帖子文案"},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (newer_task / "video.json").write_text(
                json.dumps(
                    {
                        "video_id": "new-id",
                        "desc": "最新的视频",
                        "fetch_time": "2026-08-04 12:00:00",
                        "author": {"name": "新作者"},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (download_dir / "broken_task").mkdir()
            (download_dir / "broken_task" / "video.json").write_text("not-json", encoding="utf-8")

            with patch("app.main.DOWNLOAD_DIR", download_dir):
                with TestClient(app) as client:
                    response = client.get("/api/history")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "items": [
                    {
                        "taskId": "newer_task",
                        "videoId": "new-id",
                        "title": "最新的视频",
                        "author": "新作者",
                        "submittedAt": "2026-08-04 12:00:00",
                        "sourceText": "最新的视频",
                    },
                    {
                        "taskId": "older_task",
                        "videoId": "old-id",
                        "title": "较早的视频",
                        "author": "旧作者",
                        "submittedAt": "2026-08-03 10:00:00",
                        "sourceText": "较早的帖子文案",
                    },
                ]
            },
        )

    def test_history_returns_an_empty_list_when_no_completed_tasks_exist(self):
        with TemporaryDirectory() as temp_dir:
            with patch("app.main.DOWNLOAD_DIR", Path(temp_dir)):
                with TestClient(app) as client:
                    response = client.get("/api/history")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"items": []})

    def test_history_uses_media_service_text_when_legacy_metadata_only_has_generic_title(self):
        with TemporaryDirectory() as temp_dir:
            download_dir = Path(temp_dir)
            task_dir = download_dir / "douyin_video_123"
            task_dir.mkdir()
            (task_dir / "video.json").write_text(
                json.dumps(
                    {
                        "video_id": "123",
                        "desc": "douyin_video",
                        "fetch_time": "2026-08-05 10:00:00",
                        "mediaMetadata": {"text": "真正的视频标题"},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            with patch("app.main.DOWNLOAD_DIR", download_dir):
                with TestClient(app) as client:
                    response = client.get("/api/history")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"][0]["title"], "真正的视频标题")

    def test_history_uses_the_persisted_task_id_instead_of_the_video_directory_name(self):
        with TemporaryDirectory() as temp_dir:
            download_dir = Path(temp_dir)
            task_dir = download_dir / "视频标题_123"
            task_dir.mkdir()
            (task_dir / "video.json").write_text(
                json.dumps({"desc": "视频标题", "fetch_time": "2026-08-05 10:00:00"}, ensure_ascii=False),
                encoding="utf-8",
            )
            (task_dir / "task.json").write_text(
                json.dumps({"taskId": "persisted-task-id"}, ensure_ascii=False), encoding="utf-8"
            )

            with patch("app.main.DOWNLOAD_DIR", download_dir):
                with TestClient(app) as client:
                    response = client.get("/api/history")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"][0]["taskId"], "persisted-task-id")


def _data_url(raw: bytes, image_type: str = "png") -> str:
    return f"data:image/{image_type};base64,{base64.b64encode(raw).decode()}"



def _fixed_image_client(client):
    """把同一个替身实例交给被测代码：创作服务客户端通过 from_settings 构造。"""
    return type("FixedCreationImageClient", (), {"from_settings": staticmethod(lambda *_a, **_k: client)})


class FakeCreationImageClient:
    """封面链路替身：平台一次请求一个比例，因此每个比例各自一个任务。

    失败张数在 images[] 里带 errorCode；续查按任务号回放，绝不重新提交。
    """

    fail_ratios: set = set()
    raise_on_submit = None
    # 续查场景：任务号是上一次进程留下的，这里预登记它当时提交的比例。
    preset_ratios: dict = {}

    def __init__(self, *_args, **_kwargs):
        self.calls = []
        self.submits = []
        self.uploads = []
        self.tasks = {}

    @classmethod
    def from_settings(cls, *_args, **_kwargs):
        return cls()

    async def upload_reference(self, path):
        self.uploads.append(str(path))
        return f"UP-ref-{len(self.uploads)}"

    async def submit(self, prompt, ratios, reference_upload_ids=None):
        if type(self).raise_on_submit is not None:
            raise type(self).raise_on_submit
        task_ids = {}
        for ratio in ratios:
            self.calls.append((prompt, ratio, reference_upload_ids))
            self.submits.append({"prompt": prompt, "ratio": ratio,
                                 "reference_upload_ids": reference_upload_ids})
            task_id = f"IMG-{len(self.submits)}"
            self.tasks[task_id] = ratio
            task_ids[ratio] = task_id
        return task_ids

    async def await_task(self, task_id, ratio):
        ratio = self.tasks.get(task_id) or type(self).preset_ratios.get(task_id, ratio)
        if isinstance(ratio, list):  # 兼容旧的预登记形式
            ratio = ratio[0] if ratio else "3:4"
        if ratio in type(self).fail_ratios:
            return {"taskId": task_id, "ratio": ratio, "requested": 1, "count": 0,
                    "chargedPoints": "0.000",
                    "images": [{"index": 0, "ratio": ratio, "ok": False,
                                "errorCode": "image_generation_failed",
                                "errorMessage": "这一张没有生成成功。"}]}
        asset_id = f"AS-{ratio.replace(':', 'x')}"
        # 真实平台的成功张数只有受控地址 url，没有 assetId（assetId 只出现在成果详情里）。
        return {"taskId": task_id, "ratio": ratio, "requested": 1, "count": 1,
                "chargedPoints": "6.000",
                "images": [{"index": 0, "ratio": ratio, "ok": True,
                            "url": f"/api/assets/{asset_id}", "size": 1024, "mime": "image/png"}]}

    async def download(self, task_id, index, target):
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_bytes(b"local-image-bytes")
        return Path(target)


class CoverGenerationPersistenceTest(unittest.TestCase):
    def test_each_cover_refreshes_while_other_ratio_is_still_blocked(self):
        for entrypoint in ("generate", "resume", "persisted"):
            for blocked_stage in ("poll", "download"):
                for slow_ratio in ("3:4", "4:3"):
                    with self.subTest(entrypoint=entrypoint, stage=blocked_stage, slow=slow_ratio), TemporaryDirectory() as tmp:
                        root = Path(tmp)
                        store = WorkspaceStore(root / "workspace", root / "downloads")
                        account = store.create_account("测试", "both")
                        script_id = store.create_blank_script(account["id"], "独立跟踪")["id"]
                        store.start_cover_generation(script_id, "job", ["3:4", "4:3"])
                        client = FakeCreationImageClient()
                        if entrypoint != "generate":
                            for ratio in ("3:4", "4:3"):
                                store.record_cover_task(script_id, "job", ratio, ratio)
                                client.tasks[ratio] = ratio
                        fast_ratio = "4:3" if slow_ratio == "3:4" else "3:4"

                        async def scenario():
                            release = asyncio.Event()
                            blocked = asyncio.Event()
                            refreshed = asyncio.Event()
                            original_poll, original_download = client.await_task, client.download
                            polls, downloads, refreshes = [], [], []

                            async def poll(task_id, ratio):
                                polls.append(ratio)
                                if blocked_stage == "poll" and ratio == slow_ratio:
                                    blocked.set()
                                    await release.wait()
                                return await original_poll(task_id, ratio)

                            async def download(task_id, index, target):
                                ratio = client.tasks[task_id]
                                downloads.append(ratio)
                                if blocked_stage == "download" and ratio == slow_ratio:
                                    blocked.set()
                                    await release.wait()
                                return await original_download(task_id, index, target)

                            async def refresh(fn, sid, ratio):
                                self.assertIs(fn, main._refresh_publish_assets_after_cover_completion)
                                self.assertEqual(sid, script_id)
                                refreshes.append(ratio)
                                if ratio == fast_ratio:
                                    refreshed.set()

                            with patch.object(client, "await_task", poll), patch.object(client, "download", download), patch("app.main.run_generation", refresh):
                                coroutine = (main.resume_cover_generation(script_id, "job") if entrypoint == "resume" else
                                             main.run_persisted_cover_generation(script_id, "job", "封面", [], AppSettings()))
                                task = asyncio.create_task(coroutine)
                                try:
                                    await asyncio.wait_for(blocked.wait(), 3)
                                    await asyncio.wait_for(refreshed.wait(), 3)
                                    aspects = {a["aspect"]: a for a in store.get_cover_generation(script_id, "job")["aspects"]}
                                    self.assertEqual(aspects[fast_ratio]["status"], "success")
                                    self.assertEqual(aspects[slow_ratio]["status"], "submitted")
                                    self.assertTrue((root / "downloads" / aspects[fast_ratio]["imageUrl"].removeprefix("/api/files/")).is_file())
                                    self.assertFalse(task.done())
                                finally:
                                    release.set()
                                    await asyncio.wait_for(task, 3)
                            self.assertCountEqual(polls, ["3:4", "4:3"])
                            self.assertCountEqual(downloads, ["3:4", "4:3"])
                            self.assertEqual(refreshes, [fast_ratio, slow_ratio])
                            self.assertEqual(len(client.submits), 2 if entrypoint == "generate" else 0)

                        with patch("app.main.workspace_store", store), patch("app.main.DOWNLOAD_DIR", root / "downloads"), patch("app.main._creation_image_client", return_value=client):
                            asyncio.run(scenario())

    def test_cancelling_generation_stops_trackers_and_preserves_task_ids(self):
        for stage in ("submit", "poll"):
            with self.subTest(stage=stage), TemporaryDirectory() as tmp:
                root = Path(tmp)
                store = WorkspaceStore(root / "workspace", root / "downloads")
                account = store.create_account("测试", "both")
                script_id = store.create_blank_script(account["id"], "中断恢复")["id"]
                store.start_cover_generation(script_id, "job", ["3:4", "4:3"])
                client = FakeCreationImageClient()

                async def scenario():
                    started = asyncio.Event()
                    waiting, cancelled = set(), set()
                    original_submit = client.submit
                    async def submit(prompt, ratios, **kwargs):
                        if stage == "submit" and ratios == ["4:3"]:
                            await asyncio.Event().wait()
                        return await original_submit(prompt, ratios, **kwargs)
                    async def poll(task_id, ratio):
                        waiting.add(ratio)
                        if len(waiting) == (1 if stage == "submit" else 2):
                            started.set()
                        try:
                            await asyncio.Event().wait()
                        finally:
                            cancelled.add(ratio)
                    with patch.object(client, "submit", submit), patch.object(client, "await_task", poll):
                        task = asyncio.create_task(main.run_persisted_cover_generation(script_id, "job", "封面", [], AppSettings()))
                        try:
                            await asyncio.wait_for(started.wait(), 3)
                        finally:
                            task.cancel()
                            with self.assertRaises(asyncio.CancelledError):
                                await task
                        self.assertEqual(cancelled, waiting)

                with patch("app.main.workspace_store", store), patch("app.main._creation_image_client", return_value=client):
                    asyncio.run(scenario())
                aspects = store.get_cover_generation(script_id, "job")["aspects"]
                self.assertEqual(aspects[0]["status"], "submitted")
                self.assertEqual(aspects[0]["imageTaskId"], "IMG-1")
                self.assertEqual(aspects[1]["status"], "pending" if stage == "submit" else "submitted")

    def test_recovery_does_not_duplicate_an_active_generation_tracker(self):
        async def scenario():
            started = asyncio.Event()
            release = asyncio.Event()
            async def resume(*args):
                started.set()
                await release.wait()
            with patch("app.main._cover_generation_tasks", {}), patch("app.main.resume_cover_generation", side_effect=resume) as recover:
                main._start_cover_generation_recovery("script", "job")
                task = main._cover_generation_tasks["job"]
                try:
                    await asyncio.wait_for(started.wait(), 3)
                    main._start_cover_generation_recovery("script", "job")
                    self.assertIs(main._cover_generation_tasks["job"], task)
                    recover.assert_called_once_with("script", "job")
                finally:
                    release.set()
                    await task
                self.assertNotIn("job", main._cover_generation_tasks)
        asyncio.run(scenario())

    def test_accepted_cover_finishes_before_second_submission_returns(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("测试", "both")
            script_id = store.create_blank_script(account["id"], "提交独立")["id"]
            store.start_cover_generation(script_id, "job", ["3:4", "4:3"])
            client = FakeCreationImageClient()

            async def scenario():
                refreshed = asyncio.Event()
                original_submit = client.submit
                async def submit(prompt, ratios, **kwargs):
                    if ratios == ["4:3"]:
                        await asyncio.wait_for(refreshed.wait(), 3)
                        raise RuntimeError("second submission interrupted")
                    return await original_submit(prompt, ratios, **kwargs)
                async def refresh(fn, sid, ratio):
                    self.assertEqual(ratio, "3:4")
                    refreshed.set()
                with patch.object(client, "submit", submit), patch("app.main.run_generation", refresh):
                    await main.run_persisted_cover_generation(script_id, "job", "封面", [], AppSettings())
                self.assertTrue(refreshed.is_set())

            with patch("app.main.workspace_store", store), patch("app.main.DOWNLOAD_DIR", root / "downloads"), patch("app.main._creation_image_client", return_value=client):
                asyncio.run(scenario())
            self.assertEqual([a["status"] for a in store.get_cover_generation(script_id, "job")["aspects"]], ["success", "error"])

    def test_tracking_errors_are_isolated_and_uncertain_tasks_remain_recoverable(self):
        from app.creation_image import CreationImageError
        for stage in ("poll", "download", "refresh", "terminal", "nonterminal"):
            with self.subTest(stage=stage), TemporaryDirectory() as tmp:
                root = Path(tmp)
                store = WorkspaceStore(root / "workspace", root / "downloads")
                account = store.create_account("测试", "both")
                script_id = store.create_blank_script(account["id"], "错误隔离")["id"]
                store.start_cover_generation(script_id, "job", ["3:4", "4:3"])
                client = FakeCreationImageClient()
                for ratio in ("3:4", "4:3"):
                    store.record_cover_task(script_id, "job", ratio, ratio)
                    client.tasks[ratio] = ratio
                original_poll, original_download = client.await_task, client.download
                async def poll(task_id, ratio):
                    if ratio == "3:4":
                        if stage == "poll":
                            raise RuntimeError("unexpected polling error")
                        if stage in ("terminal", "nonterminal"):
                            raise CreationImageError("test_failure", "测试错误", terminal=stage == "terminal")
                    return await original_poll(task_id, ratio)
                async def download(task_id, index, target):
                    if task_id == "3:4" and stage == "download":
                        raise OSError("download unavailable")
                    return await original_download(task_id, index, target)
                async def refresh(fn, sid, ratio):
                    if ratio == "3:4" and stage == "refresh":
                        raise RuntimeError("refresh unavailable")
                with patch("app.main.workspace_store", store), patch("app.main.DOWNLOAD_DIR", root / "downloads"), patch("app.main._creation_image_client", return_value=client), patch.object(client, "await_task", poll), patch.object(client, "download", download), patch("app.main.run_generation", refresh):
                    asyncio.run(main.resume_cover_generation(script_id, "job"))
                    aspects = store.get_cover_generation(script_id, "job")["aspects"]
                    expected = "success" if stage == "refresh" else "error" if stage == "terminal" else "submitted"
                    self.assertEqual([a["status"] for a in aspects], [expected, "success"])
                    self.assertEqual(aspects[0]["imageTaskId"], "3:4")
                if expected == "submitted":
                    with patch("app.main.workspace_store", store), patch("app.main.DOWNLOAD_DIR", root / "downloads"), patch("app.main._creation_image_client", return_value=client), patch("app.main._refresh_publish_assets_after_cover_completion"):
                        asyncio.run(main.resume_cover_generation(script_id, "job"))
                    self.assertEqual(store.get_cover_generation(script_id, "job")["status"], "completed")
                self.assertEqual(client.submits, [])

    def test_pending_result_and_failed_download_resume_without_resubmission(self):
        from app.creation_image import CreationImageError
        for failure in ("status_pending", "download"):
            with self.subTest(failure=failure), TemporaryDirectory() as tmp:
                root = Path(tmp)
                store = WorkspaceStore(root / "workspace", root / "downloads")
                account = store.create_account("测试", "both")
                script = store.create_blank_script(account["id"], "封面")
                store.start_cover_generation(script["id"], "job", ["4:3"])
                store.record_cover_task(script["id"], "job", "4:3", "T-original")
                client = FakeCreationImageClient()
                client.tasks = {"T-original": "4:3"}
                async def unknown(*args):
                    raise CreationImageError("status_pending", "待确认")
                async def unavailable(*args, **kwargs):
                    raise main.ImageError("image_save_failed", "保存暂不可用")
                with patch("app.main.workspace_store", store), patch("app.main.DOWNLOAD_DIR", root / "downloads"), patch("app.main._refresh_publish_assets_after_cover_completion"):
                    if failure == "status_pending":
                        with patch.object(client, "await_task", unknown):
                            asyncio.run(main._settle_platform_cover_task(script["id"], "job", store.get_cover_generation(script["id"]), client))
                    else:
                        with patch("app.main._save_cover_image", unavailable):
                            asyncio.run(main._settle_platform_cover_task(script["id"], "job", store.get_cover_generation(script["id"]), client))
                    pending = store.get_cover_generation(script["id"])
                    self.assertEqual(pending["aspects"][0]["status"], "submitted")
                    self.assertEqual(pending["aspects"][0]["imageTaskId"], "T-original")
                    with patch("app.main._creation_image_client", return_value=client):
                        asyncio.run(main.resume_cover_generation(script["id"], "job"))
                    self.assertEqual(store.get_cover_generation(script["id"])["status"], "completed")
                    self.assertEqual(client.calls, [])

    def test_first_ratio_is_persisted_before_second_submission_fails(self):
        from app.creation_image import CreationImageError
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("测试", "both")
            script = store.create_blank_script(account["id"], "双尺寸")
            store.start_cover_generation(script["id"], "job", ["3:4", "4:3"])
            client = FakeCreationImageClient()
            original_submit = client.submit
            async def submit(prompt, ratios, **kwargs):
                if ratios == ["4:3"]:
                    first = store.get_cover_generation(script["id"])["aspects"][0]
                    self.assertEqual((first["status"], first["imageTaskId"]), ("submitted", "IMG-1"))
                    raise CreationImageError("insufficient_points", "积分不足")
                return await original_submit(prompt, ratios, **kwargs)
            with patch("app.main.workspace_store", store), patch("app.main.DOWNLOAD_DIR", root / "downloads"), patch("app.main._creation_image_client", return_value=client), patch.object(client, "submit", submit), patch("app.main._refresh_publish_assets_after_cover_completion"):
                asyncio.run(main.run_persisted_cover_generation(script["id"], "job", "封面", [], AppSettings()))
            self.assertEqual([i["status"] for i in store.get_cover_generation(script["id"])["aspects"]], ["success", "error"])

    def test_multi_ratio_cover_settles_success_and_failure_counts_honestly(self):
        """一次多规格提交：只有成功张数结算，失败的那一张各自记账，不拖累另一张。"""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            downloads = root / "downloads"
            store = WorkspaceStore(root / "workspace", downloads)
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "多规格封面脚本")
            store.start_cover_generation(script["id"], "cover-job", ["3:4", "4:3"])

            FakeCreationImageClient.fail_ratios = {"4:3"}
            FakeCreationImageClient.preset_ratios = {}
            client = FakeCreationImageClient()
            try:
                with patch("app.main.workspace_store", store), patch("app.main.DOWNLOAD_DIR", downloads), patch(
                    "app.main.load_settings",
                    return_value=AppSettings(),
                ), patch("app.main.CreationImageClient", _fixed_image_client(client)):
                    asyncio.run(main.run_persisted_cover_generation(
                        script["id"], "cover-job", "城市夜景", [],
                        AppSettings(),
                    ))
            finally:
                FakeCreationImageClient.fail_ratios = set()
            results = store.get_cover_status(script["id"])["state"]["results"]
            saved_portrait = (downloads / results[0]["imageUrl"].removeprefix("/api/files/")).is_file()

        # 平台一次只接受一个比例：两个比例就是两次提交，各自如实回报成功或失败。
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(sorted(call[1] for call in client.calls), ["3:4", "4:3"])
        by_ratio = {item["aspect"]: item for item in results}
        self.assertEqual(by_ratio["3:4"]["status"], "success")
        self.assertIn("/api/files/covers/", by_ratio["3:4"]["imageUrl"])
        self.assertTrue(saved_portrait, "成功的那一张确实落到了本地封面目录")
        self.assertEqual(by_ratio["4:3"]["status"], "error")
        self.assertEqual(by_ratio["4:3"]["imageUrl"], "")

    def test_cancel_cover_generation_preserves_completed_results_and_is_idempotent(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "可取消封面")
            store.start_cover_generation(script["id"], "cover-job-portrait", ["3:4"])
            store.start_cover_generation(script["id"], "cover-job-landscape", ["4:3"])
            store.complete_cover_aspect(
                script["id"], "cover-job-portrait", "3:4", "/api/files/covers/portrait.png"
            )

            first = store.cancel_cover_generation(script["id"])
            second = store.cancel_cover_generation(script["id"])
            status = store.get_cover_status(script["id"])

        self.assertEqual(first["status"], "completed")
        self.assertEqual(second, first)
        self.assertEqual(
            [(item["aspect"], item["status"]) for item in first["aspects"]],
            [("3:4", "success"), ("4:3", "cancelled")],
        )
        self.assertEqual(status["state"]["results"], [
            {"aspect": "3:4", "imageUrl": "/api/files/covers/portrait.png", "status": "success", "message": ""},
            {"aspect": "4:3", "imageUrl": "", "status": "cancelled", "message": "已取消，可重新生成"},
        ])

    def test_cancel_cover_generation_endpoint_returns_persisted_state(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "接口取消封面")
            store.start_cover_generation(script["id"], "cover-job", ["3:4", "4:3"])
            store.record_cover_task(script["id"], "cover-job", "3:4", "image-service-3x4")
            store.record_cover_task(script["id"], "cover-job", "4:3", "image-service-4x3")

            with patch("app.main.workspace_store", store), patch(
                "app.main._start_cover_generation_recovery"
            ), TestClient(app) as client:
                response = client.delete(f"/api/scripts/{script['id']}/cover-generation")
                persisted = store.get_cover_generation(script["id"])

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "cover_generation_not_cancellable")
        self.assertEqual(persisted["status"], "running")

    def test_unexpected_cover_submission_failure_becomes_a_retryable_result(self):
        class BrokenImageClient:
            @classmethod
            def from_settings(cls, *_args, **_kwargs):
                return cls()

            async def submit(self, *_args, **_kwargs):
                raise RuntimeError("unexpected provider failure")

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "异常封面")
            store.start_cover_generation(script["id"], "cover-job", ["3:4"])

            with patch("app.main.workspace_store", store), patch("app.main.CreationImageClient", BrokenImageClient):
                asyncio.run(main.run_persisted_cover_generation(
                    script["id"], "cover-job", "异常封面", [], AppSettings()
                ))
            status = store.get_cover_status(script["id"])

        self.assertEqual(status["generation"]["status"], "failed")
        self.assertEqual(status["state"]["results"], [{
            "aspect": "3:4", "imageUrl": "", "status": "error", "message": "封面生成意外中断，请重新生成。",
        }])

    def test_completed_cover_result_survives_a_late_client_state_save(self):
        """A stale browser snapshot must not replace a completed generated cover."""
        for aspect, ratio, suffix in (("3:4", "portrait", "3x4"), ("4:3", "landscape", "4x3")):
            with self.subTest(aspect=aspect), TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                store = WorkspaceStore(root / "workspace", root / "downloads")
                account = store.create_account("账号一", "both")
                script = store.create_blank_script(account["id"], "封面回写竞态脚本")
                old_url = f"/api/files/covers/old-{suffix}.png"
                new_url = f"/api/files/covers/new-{suffix}.png"
                stale_client_state = {
                    "prompt": "封面提示词",
                    "ratio": ratio,
                    "uploadedImages": [],
                    "results": [{"aspect": aspect, "imageUrl": old_url, "status": "success", "message": ""}],
                    "pendingJobs": [],
                    "generatedReference": "",
                    "activeImageId": "",
                }
                store.save_cover_state(script["id"], stale_client_state)
                store.start_cover_generation(script["id"], f"cover-job-{suffix}", [aspect])
                store.complete_cover_aspect(script["id"], f"cover-job-{suffix}", aspect, new_url)

                recovered = store.save_cover_state(script["id"], stale_client_state)

                self.assertEqual(recovered["results"], [{
                    "aspect": aspect, "imageUrl": new_url, "status": "success", "message": "",
                }])

    def test_late_state_save_preserves_completed_aspect_while_other_aspect_runs(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "并行封面回写竞态脚本")
            stale_client_state = {
                "prompt": "封面提示词",
                "ratio": "both",
                "uploadedImages": [],
                "results": [{
                    "aspect": "3:4", "imageUrl": "/api/files/covers/old-3x4.png", "status": "success", "message": "",
                }],
                "pendingJobs": [],
                "generatedReference": "",
                "activeImageId": "",
            }
            store.save_cover_state(script["id"], stale_client_state)
            store.start_cover_generation(script["id"], "cover-job-portrait", ["3:4"])
            store.start_cover_generation(script["id"], "cover-job-landscape", ["4:3"])
            store.complete_cover_aspect(
                script["id"], "cover-job-portrait", "3:4", "/api/files/covers/new-3x4.png",
            )

            saved = store.save_cover_state(script["id"], stale_client_state)
            generation = store.get_cover_generation(script["id"])

        self.assertEqual(saved["results"][0]["imageUrl"], "/api/files/covers/new-3x4.png")
        self.assertEqual(generation["status"], "running")
        self.assertEqual(
            [(item["aspect"], item["jobId"], item["status"]) for item in generation["aspects"]],
            [("3:4", "cover-job-portrait", "success"), ("4:3", "cover-job-landscape", "pending")],
        )

    def test_client_result_seeds_an_empty_server_cover_state(self):
        """Legacy browser state remains a valid first write when no server result exists."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "封面缓存迁移脚本")
            cached_state = {
                "prompt": "本地缓存提示词",
                "ratio": "landscape",
                "uploadedImages": [],
                "results": [{
                    "aspect": "4:3", "imageUrl": "/api/files/covers/legacy-4x3.png", "status": "success", "message": "",
                }],
                "pendingJobs": [],
                "generatedReference": "",
                "activeImageId": "",
            }

            saved = store.save_cover_state(script["id"], cached_state)

        self.assertEqual(saved["results"], cached_state["results"])

    def test_different_cover_aspects_can_run_concurrently_while_duplicates_conflict(self):
        """A script may have one active job per aspect, but never two for the same aspect."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "并行封面脚本")

            portrait = store.start_cover_generation(script["id"], "cover-job-portrait", ["3:4"])
            landscape = store.start_cover_generation(script["id"], "cover-job-landscape", ["3:4", "4:3"])
            running = store.get_cover_generation(script["id"])

            with self.assertRaisesRegex(ValueError, "3:4"):
                store.start_cover_generation(script["id"], "cover-job-duplicate", ["3:4"])

        self.assertEqual(portrait["jobId"], "cover-job-portrait")
        self.assertEqual(landscape["jobId"], "cover-job-landscape")
        self.assertEqual([item["aspect"] for item in landscape["aspects"]], ["4:3"])
        self.assertEqual(running["status"], "running")
        self.assertEqual(
            [(item["aspect"], item["jobId"]) for item in running["aspects"]],
            [("3:4", "cover-job-portrait"), ("4:3", "cover-job-landscape")],
        )

    def test_persisted_parallel_jobs_submit_only_their_own_aspect(self):
        """A job must not be abandoned or submit another job's pending aspect."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            downloads = root / "downloads"
            store = WorkspaceStore(root / "workspace", downloads)
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "并行封面恢复脚本")
            store.start_cover_generation(script["id"], "cover-job-portrait", ["3:4"])
            store.start_cover_generation(script["id"], "cover-job-landscape", ["4:3"])
            client = FakeCreationImageClient()

            with patch("app.main.workspace_store", store), patch("app.main.DOWNLOAD_DIR", downloads), patch(
                "app.main.CreationImageClient", _fixed_image_client(client)
            ):
                asyncio.run(main.run_persisted_cover_generation(
                    script["id"],
                    "cover-job-portrait",
                    "竖版提示词",
                    [],
                    AppSettings(),
                ))

            generation = store.get_cover_generation(script["id"])

        self.assertEqual(client.calls, [("竖版提示词", "3:4", None)])
        self.assertEqual(
            [(item["aspect"], item["status"]) for item in generation["aspects"]],
            [("3:4", "success"), ("4:3", "pending")],
        )

    def test_persisted_cover_completion_refreshes_only_the_matching_publish_asset(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            downloads = root / "downloads"
            workspace = root / "workspace"
            video = root / "video.mp4"
            old_portrait = root / "old-portrait.png"
            old_landscape = root / "old-landscape.jpg"
            video.write_bytes(b"video")
            old_portrait.write_bytes(b"old-portrait")
            old_landscape.write_bytes(b"old-landscape")
            store = WorkspaceStore(workspace, downloads)
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "封面完成后同步")
            assets_store = PublishAssetsStore(workspace, downloads)
            store.save_publish_assets(
                script["id"],
                assets_store.save(script["id"], video, old_portrait, old_landscape, None),
            )
            store.start_cover_generation(script["id"], "cover-job-portrait", ["3:4"])
            client = FakeCreationImageClient()

            with patch("app.main.workspace_store", store), patch(
                "app.main.publish_assets_store", assets_store
            ), patch("app.main.DOWNLOAD_DIR", downloads), patch(
                "app.main.CreationImageClient", _fixed_image_client(client)
            ):
                asyncio.run(main.run_persisted_cover_generation(
                    script["id"],
                    "cover-job-portrait",
                    "竖版提示词",
                    [],
                    AppSettings(),
                ))

            assets = store.get_publish_assets(script["id"])
            asset_dir = workspace / "scripts" / script["id"] / "publish-assets"
            self.assertEqual(assets["covers"]["3:4"]["name"], "3x4.png")
            self.assertEqual(assets["covers"]["4:3"]["name"], "old-landscape.jpg")
            self.assertEqual((asset_dir / "cover-3x4.png").read_bytes(), b"local-image-bytes")
            self.assertEqual((asset_dir / "cover-4x3.jpg").read_bytes(), b"old-landscape")

    def test_failed_aspect_is_persisted_without_hiding_the_other_running_job(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "并行封面失败脚本")
            store.start_cover_generation(script["id"], "cover-job-portrait", ["3:4"])
            store.start_cover_generation(script["id"], "cover-job-landscape", ["4:3"])

            store.fail_cover_aspect(
                script["id"],
                "cover-job-portrait",
                "3:4",
                code="image_rejected",
                message="竖版封面审核未通过",
            )
            portrait = store.get_cover_generation(script["id"], "cover-job-portrait")
            landscape = store.get_cover_generation(script["id"], "cover-job-landscape")
            running = store.get_cover_status(script["id"])
            store.complete_cover_aspect(script["id"], "cover-job-landscape", "4:3", "/api/files/covers/landscape.png")
            completed = store.get_cover_status(script["id"])
            completed_landscape = store.get_cover_generation(script["id"], "cover-job-landscape")

        self.assertEqual(portrait["status"], "failed")
        self.assertEqual(portrait["error"], {"code": "image_rejected", "message": "竖版封面审核未通过"})
        self.assertEqual(landscape["status"], "running")
        self.assertEqual(running["state"]["results"], [{
            "aspect": "3:4", "imageUrl": "", "status": "error", "message": "竖版封面审核未通过",
        }])
        self.assertEqual(completed["generation"]["status"], "completed")
        self.assertEqual(completed_landscape["error"], {})
        self.assertEqual(
            [(item["aspect"], item["status"]) for item in completed["state"]["results"]],
            [("3:4", "error"), ("4:3", "success")],
        )

    def test_cover_endpoint_skips_busy_aspects_and_returns_only_the_new_job(self):
        async def leave_job_pending(*_args, **_kwargs):
            await asyncio.sleep(0)

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "封面接口并行脚本")

            with patch("app.main.workspace_store", store), patch(
                "app.main.load_settings", return_value=AppSettings()
            ), patch("app.main.CreationImageClient", FakeCreationImageClient), patch(
                "app.main.run_persisted_cover_generation", leave_job_pending
            ), TestClient(app) as client:
                portrait = client.post(
                    f"/api/scripts/{script['id']}/cover-generate",
                    json={"prompt": "竖版封面", "ratio": "portrait", "imageUrls": []},
                )
                both = client.post(
                    f"/api/scripts/{script['id']}/cover-generate",
                    json={"prompt": "横版封面", "ratio": "both", "imageUrls": []},
                )
                duplicate = client.post(
                    f"/api/scripts/{script['id']}/cover-generate",
                    json={"prompt": "重复竖版", "ratio": "portrait", "imageUrls": []},
                )
                status = client.get(f"/api/scripts/{script['id']}/cover-state")

        self.assertEqual(portrait.status_code, 202)
        self.assertEqual(both.status_code, 202)
        self.assertEqual([item["aspect"] for item in both.json()["generation"]["aspects"]], ["4:3"])
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.json()["detail"]["code"], "cover_generation_conflict")
        self.assertEqual(
            [(item["aspect"], item["jobId"]) for item in status.json()["generation"]["aspects"]],
            [
                ("3:4", portrait.json()["generation"]["jobId"]),
                ("4:3", both.json()["generation"]["jobId"]),
            ],
        )

    def test_legacy_cover_generation_aspects_inherit_the_top_level_job_id(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "旧版封面任务")
            saved = store.get_script(script["id"])
            saved["coverGeneration"] = {
                "jobId": "legacy-cover-job",
                "status": "running",
                "aspects": [{"aspect": "3:4", "status": "submitted", "imageTaskId": "image-service-legacy"}],
            }
            store._write_json(store._script_path(script["id"]), saved)

            generation = store.get_cover_generation(script["id"])

        self.assertEqual(generation["aspects"][0]["jobId"], "legacy-cover-job")

    def test_terminal_failure_does_not_leak_into_the_other_ratio_job_view(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "独立失败归属脚本")
            store.start_cover_generation(script["id"], "cover-job-portrait", ["3:4"])
            store.start_cover_generation(script["id"], "cover-job-landscape", ["4:3"])
            store.complete_cover_aspect(script["id"], "cover-job-landscape", "4:3", "/api/files/covers/landscape.png")
            store.fail_cover_aspect(
                script["id"],
                "cover-job-portrait",
                "3:4",
                code="image_rejected",
                message="竖版封面审核未通过",
            )
            portrait = store.get_cover_generation(script["id"], "cover-job-portrait")
            landscape = store.get_cover_generation(script["id"], "cover-job-landscape")

        self.assertEqual(portrait["error"], {"code": "image_rejected", "message": "竖版封面审核未通过"})
        self.assertEqual(landscape["error"], {})

    def test_legacy_cover_endpoint_is_retired(self):
        with TestClient(app) as client:
            response = client.post("/api/cover/generate", json={"prompt": "城市夜景", "ratio": "portrait"})

        self.assertEqual(response.status_code, 410)
        self.assertEqual(response.json()["detail"]["code"], "cover_generation_endpoint_retired")

    def test_saved_cover_result_survives_a_service_restart(self):
        """A completed local image must remain attached to its script after in-memory jobs disappear."""
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "封面恢复脚本")

            generation = store.start_cover_generation(script["id"], "cover-job-1", ["3:4", "4:3"])
            store.record_cover_task(script["id"], "cover-job-1", "3:4", "image-service-task-3x4")
            store.complete_cover_aspect(
                script["id"],
                "cover-job-1",
                "3:4",
                "/api/files/covers/script-1/cover-job-1/3x4.png",
            )

            recovered = store.get_cover_status(script["id"])

        self.assertEqual(generation["status"], "running")
        self.assertEqual(recovered["generation"]["status"], "running")
        self.assertEqual(recovered["generation"]["aspects"][0]["imageTaskId"], "image-service-task-3x4")
        self.assertEqual(recovered["state"]["results"], [{
            "aspect": "3:4",
            "imageUrl": "/api/files/covers/script-1/cover-job-1/3x4.png",
            "status": "success",
            "message": "",
        }])

    def test_script_scoped_cover_generation_returns_persisted_recovery_state(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "封面恢复脚本")
            settings = AppSettings()

            with patch("app.main.workspace_store", store), patch("app.main.load_settings", return_value=settings), patch(
                "app.main.CreationImageClient", FakeCreationImageClient
            ), TestClient(app) as client:
                response = client.post(
                    f"/api/scripts/{script['id']}/cover-generate",
                    json={"prompt": "城市夜景", "ratio": "portrait", "imageUrls": []},
                )
                status = client.get(f"/api/scripts/{script['id']}/cover-state")
                deadline = time.monotonic() + 3.0
                while (
                    status.json()["generation"]["status"] != "completed"
                    and time.monotonic() < deadline
                ):
                    time.sleep(0.01)
                    status = client.get(f"/api/scripts/{script['id']}/cover-state")

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()["generation"]["status"], "running")
        self.assertEqual(response.json()["generation"]["aspects"][0]["aspect"], "3:4")
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json()["generation"]["status"], "completed")
        self.assertEqual(status.json()["state"]["results"][0]["aspect"], "3:4")

    def test_restart_resumes_submitted_image_task_without_submitting_a_second_task(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            downloads = root / "downloads"
            store = WorkspaceStore(root / "workspace", downloads)
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "封面恢复脚本")
            store.start_cover_generation(script["id"], "cover-job-1", ["3:4"])
            store.record_cover_task(script["id"], "cover-job-1", "3:4", "image-service-task-3x4")
            client = FakeCreationImageClient()
            FakeCreationImageClient.preset_ratios = {"image-service-task-3x4": ["3:4"]}

            with patch("app.main.workspace_store", store), patch("app.main.DOWNLOAD_DIR", downloads), patch(
                "app.main.load_settings", return_value=AppSettings()
            ), patch("app.main.CreationImageClient", _fixed_image_client(client)):
                asyncio.run(main.resume_cover_generation(script["id"], "cover-job-1"))

            recovered = store.get_cover_status(script["id"])

        self.assertEqual(client.calls, [], "recovery must only poll the previously submitted platform task")
        self.assertEqual(recovered["generation"]["status"], "completed")
        self.assertEqual(recovered["state"]["results"][0]["imageUrl"], "/api/files/covers/%s/cover-job-1/3x4.png" % script["id"])

    def test_restart_recovers_each_parallel_cover_job_independently(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            downloads = root / "downloads"
            store = WorkspaceStore(root / "workspace", downloads)
            account = store.create_account("账号一", "both")
            script = store.create_blank_script(account["id"], "并行封面恢复脚本")
            store.start_cover_generation(script["id"], "cover-job-portrait", ["3:4"])
            store.record_cover_task(script["id"], "cover-job-portrait", "3:4", "image-service-task-3x4")
            store.start_cover_generation(script["id"], "cover-job-landscape", ["4:3"])
            store.record_cover_task(script["id"], "cover-job-landscape", "4:3", "image-service-task-4x3")
            client = FakeCreationImageClient()
            FakeCreationImageClient.preset_ratios = {"image-service-task-3x4": ["3:4"], "image-service-task-4x3": ["4:3"]}

            with patch("app.main.workspace_store", store), patch("app.main.DOWNLOAD_DIR", downloads), patch(
                "app.main.load_settings", return_value=AppSettings()
            ), patch("app.main.CreationImageClient", _fixed_image_client(client)):
                records = store.list_running_cover_generations()
                self.assertEqual({record["generation"]["jobId"] for record in records}, {"cover-job-portrait", "cover-job-landscape"})
                for record in records:
                    asyncio.run(main.resume_cover_generation(script["id"], record["generation"]["jobId"]))

            recovered = store.get_cover_status(script["id"])

        self.assertEqual(client.calls, [], "recovery must poll persisted tasks rather than submit replacements")
        self.assertEqual(recovered["generation"]["status"], "completed")
        self.assertEqual(
            [(item["aspect"], item["imageUrl"]) for item in recovered["state"]["results"]],
            [
                ("3:4", "/api/files/covers/%s/cover-job-portrait/3x4.png" % script["id"]),
                ("4:3", "/api/files/covers/%s/cover-job-landscape/4x3.png" % script["id"]),
            ],
        )


class CoverTemplateEndpointTest(unittest.TestCase):
    def test_account_templates_are_created_updated_and_scoped(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            first_account = store.create_account("账号一", "both")
            second_account = store.create_account("账号二", "both")
            payload = {
                "label": "夏日冰饮",
                "prompt": "人物手持冰饮，暖色调特写。",
                "accent": "#123456",
                "images": [{"id": "ref-1", "name": "冰饮.png", "url": "/api/files/covers-refs/ref-1/0.png"}],
                "legacyId": "custom-1",
            }
            with patch("app.main.workspace_store", store), TestClient(app) as client:
                created = client.post(f"/api/accounts/{first_account['id']}/cover-templates", json=payload)
                other_items = client.get(f"/api/accounts/{second_account['id']}/cover-templates")
                template_id = created.json()["id"]
                updated = client.put(
                    f"/api/accounts/{first_account['id']}/cover-templates/{template_id}",
                    json={**payload, "label": "夏日冰饮升级版", "legacyId": None},
                )
                deleted = client.delete(f"/api/accounts/{first_account['id']}/cover-templates/{template_id}")

            self.assertEqual(created.status_code, 200, created.text)
            self.assertEqual(other_items.json(), {"items": []})
            self.assertEqual(updated.status_code, 200, updated.text)
            self.assertEqual(updated.json()["label"], "夏日冰饮升级版")
            self.assertEqual(deleted.status_code, 204, deleted.text)
            self.assertEqual(store.list_cover_templates(first_account["id"]), [])


class CoverReferenceEndpointTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.download_dir = Path(self.temp_dir.name) / "downloads"
        self.download_patch = patch("app.main.DOWNLOAD_DIR", self.download_dir)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _post(self, payload):
        with self.download_patch:
            with TestClient(app) as client:
                return client.post("/api/cover/references", json=payload)

    def test_upload_references_saves_files_and_returns_local_urls(self):
        response = self._post({
            "images": [
                {"name": "参考图 1.png", "data": _data_url(b"ref-one")},
                {"name": "photo.jpg", "data": _data_url(b"ref-two", "jpeg")},
            ],
        })

        self.assertEqual(response.status_code, 200)
        items = response.json()["items"]
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["name"], "参考图 1.png")
        self.assertRegex(items[0]["url"], r"^/api/files/covers-refs/[0-9a-f]{12}/0\.png$")
        self.assertRegex(items[1]["url"], r"^/api/files/covers-refs/[0-9a-f]{12}/1\.jpg$")
        saved = list((self.download_dir / "covers-refs").glob("*/*"))
        self.assertEqual(len(saved), 2, "uploaded references are persisted under the project covers-refs folder")
        self.assertEqual({path.read_bytes() for path in saved}, {b"ref-one", b"ref-two"})

    def test_upload_references_requires_images(self):
        response = self._post({"images": []})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "cover_image_required")

    def test_upload_references_rejects_invalid_image(self):
        response = self._post({"images": [{"name": "a.txt", "data": "not-an-image"}]})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "cover_image_invalid")

    def test_upload_references_rejects_oversized_image(self):
        huge = _data_url(b"x" * (8 * 1024 * 1024 + 1))
        response = self._post({"images": [{"name": "big.png", "data": huge}]})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "cover_image_too_large")


if __name__ == "__main__":
    unittest.main()
