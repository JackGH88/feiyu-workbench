"""记忆管理接口：目录配置、记忆增改启停，以及提示词里的记忆与个人经历。"""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

import app.main as main
from assistant_fixture import configured_manager, context_from_response
from app.settings import AppSettings
from app.tasks import LocalTaskStore, TaskRecord
from app.workspace import WorkspaceStore


def draft_payload(**overrides):
    payload = {
        "title": "资料整理",
        "topic": "如何用 AI 整理一周的工作资料",
        "contentFormat": "video",
        "platform": "douyin",
        "duration": "60-90秒",
        "points": "",
        "advanced": "",
    }
    payload.update(overrides)
    return payload


class MemoryApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = TemporaryDirectory()
        self.root = Path(self._temp_dir.name)
        self.workspace = self.root / "workspace"
        self.store = WorkspaceStore(self.workspace, self.root / "downloads")
        self.account = self.store.create_account("账号", "douyin")
        self.other = self.store.create_account("另一个账号", "douyin")
        self.client = TestClient(main.app)
        manager_patch = patch.object(main, "_assistant_manager", return_value=configured_manager(self.store))
        manager_patch.start()
        self.addCleanup(manager_patch.stop)
        self._patches = [patch.object(main, "workspace_store", self.store)]
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()
        self._temp_dir.cleanup()

    def memory_url(self, account_id: str) -> str:
        return f"/api/accounts/{account_id}/memories"

    # ------------------------------------------------------------------ 目录配置

    def test_save_current_workspace_directory_is_isolated_and_editable(self):
        owner = self.account["id"]
        memory = self.store.create_memory(owner, {"content": "保留原文"})
        old = Path(self.store.memory_settings_view(owner)["accountDirectory"])
        other = self.store.memory_settings_view(self.other["id"])["accountDirectory"]
        target = self.root / "custom-memory"
        target.mkdir()
        response = self.client.put("/api/memory-settings", json={"accountId": owner, "directory": str(target)})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["accountDirectory"], str(target.resolve()))
        self.assertEqual(self.store.memory_settings_view(self.other["id"])["accountDirectory"], other)
        self.assertTrue(list(old.rglob("*.md")))
        self.assertTrue(list(target.rglob("*.md")))
        self.store.update_memory(owner, memory["id"], {"content": "新正文"})
        self.assertEqual(self.store.list_memories(owner)["items"][0]["content"], "新正文")
        reloaded = WorkspaceStore(self.workspace, self.root / "downloads")
        self.assertEqual(reloaded.memory_settings_view(owner)["accountDirectory"], str(target.resolve()))
        self.assertEqual(reloaded.list_memories(owner)["items"][0]["content"], "新正文")
        self.assertEqual(reloaded._memory_library.read_entries(owner, scope="content")[0]["text"], "新正文")
        reloaded.delete_memory(owner, memory["id"])
        self.assertEqual(reloaded.list_memories(owner)["items"], [])
        self.assertTrue(list((target / ".trash").rglob("*.md")))
        self.assertTrue(list(old.rglob("*.md")))

    def test_current_directory_rejects_other_workspace_and_shared_root(self):
        owner = self.account["id"]
        other = Path(self.store.memory_settings_view(self.other["id"])["accountDirectory"])
        for target in [other, other.parent]:
            response = self.client.put("/api/memory-settings", json={"accountId": owner, "directory": str(target)})
            self.assertEqual(response.status_code, 400, response.text)

    def test_current_directory_conflict_preserves_configuration(self):
        owner = self.account["id"]
        memory = self.store.create_memory(owner, {"content": "不能丢失"})
        old = Path(self.store.memory_settings_view(owner)["accountDirectory"])
        target = self.root / "conflicting"
        target.mkdir()
        original = next(old.rglob("*.md"))
        conflict = target / original.relative_to(old)
        conflict.parent.mkdir(parents=True)
        conflict.write_text("conflicting text")
        response = self.client.put("/api/memory-settings", json={"accountId": owner, "directory": str(target)})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(self.store.memory_settings_view(owner)["accountDirectory"], str(old))
        self.assertEqual(conflict.read_text(), "conflicting text")

    def test_settings_view_reports_default_directory(self) -> None:
        response = self.client.get("/api/memory-settings")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(Path(payload["directory"]).name, "memories")
        self.assertTrue(payload["exists"])
        self.assertTrue(payload["writable"])
        self.assertEqual(payload["error"], "")

    def test_settings_account_path_and_open_targets(self):
        owner = self.account["id"]
        root = self.workspace / "memories"
        (root / ".obsidian").mkdir()
        view = self.client.get("/api/memory-settings", params={"accountId": owner}).json()
        self.assertEqual(view["accountDirectory"], str(root / owner))
        self.assertEqual(view["accountName"], "账号")
        self.assertEqual(self.client.get("/api/memory-settings?accountId=missing").status_code, 404)
        with patch.object(main, "_require_local_origin"), patch.object(main.subprocess, "run") as run:
            for target, expected in [("folder", root / owner), ("obsidian", root)]:
                response = self.client.post("/api/memory-settings/open", json={"target": target, "accountId": owner})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(run.call_args.args[0][-1], str(expected))
            self.assertEqual(self.client.post("/api/memory-settings/open", json={"accountId": "missing"}).status_code, 404)

    def test_missing_directory_is_rejected_with_reason(self) -> None:
        response = self.client.put(
            "/api/memory-settings", json={"directory": str(self.root / "not-there")}
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "memory_directory_invalid")
        self.assertEqual(Path(self.client.get("/api/memory-settings").json()["directory"]).name, "memories")

    def test_save_directory_after_existing_memory_folder_was_moved(self) -> None:
        created = self.client.post(
            self.memory_url(self.account["id"]),
            json={"title": "搬家后保留", "category": "preference", "scope": "content", "content": "原有正文"},
        ).json()
        old = self.root / "old-memories"
        old.mkdir()
        self.assertEqual(self.client.put("/api/memory-settings", json={"directory": str(old)}).status_code, 200)
        target = self.root / "新项目记忆"
        old.rename(target)
        before = (target / created["path"]).read_bytes()
        self.assertFalse(self.client.get("/api/memory-settings").json()["exists"])

        response = self.client.put("/api/memory-settings", json={"directory": str(target)})

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["migrated"], 0)
        self.assertEqual(response.json()["error"], "")
        self.assertEqual(self.client.get("/api/memory-settings").json()["directory"], str(target.resolve()))
        self.assertEqual((target / created["path"]).read_bytes(), before)
        self.assertFalse(old.exists())
        items = self.client.get(self.memory_url(self.account["id"])).json()["items"]
        self.assertEqual([item["id"] for item in items], [created["id"]])

    def test_switching_directory_moves_existing_memories(self) -> None:
        created = self.client.post(
            self.memory_url(self.account["id"]),
            json={"title": "搬家测试", "category": "preference", "scope": "content", "content": "正文"},
        ).json()
        target = self.root / "vault" / "创作记忆"
        target.mkdir(parents=True)

        switched = self.client.put("/api/memory-settings", json={"directory": str(target)})

        self.assertEqual(switched.status_code, 200)
        self.assertEqual(switched.json()["migrated"], 1)
        self.assertTrue((target / created["path"]).is_file())

    # ------------------------------------------------------------------ 记忆管理

    def test_create_update_toggle_and_read_back(self) -> None:
        """新增请求会带上启用状态：接口必须接受它，而不是当成未知字段拒绝。"""
        accepted = self.client.post(
            self.memory_url(self.account["id"]),
            json={
                "title": "结尾巴动作",
                "category": "preference",
                "scope": "content",
                "content": "结尾给一个今天就能照做的动作。",
                "enabled": False,
            },
        )
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertFalse(accepted.json()["enabled"])

        created = self.client.post(
            self.memory_url(self.account["id"]),
            json={
                "title": "开头先讲具体场景",
                "category": "preference",
                "scope": "content",
                "content": "用具体的使用场景开场，再引出观点。",
            },
        )
        self.assertEqual(created.status_code, 200, created.text)
        memory_id = created.json()["id"]

        listed = self.client.get(self.memory_url(self.account["id"])).json()
        self.assertEqual(listed["counts"], {"total": 2, "enabled": 1})
        created_item = next(item for item in listed["items"] if item["id"] == memory_id)
        self.assertEqual(created_item["source"], "manual")
        self.assertEqual([problem for problem in listed["errors"]], [])

        edited = self.client.put(
            f"{self.memory_url(self.account['id'])}/{memory_id}",
            json={"title": "改过的标题", "content": "改过的正文"},
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["title"], "改过的标题")
        self.assertEqual(edited.json()["id"], memory_id)

        disabled = self.client.patch(
            f"{self.memory_url(self.account['id'])}/{memory_id}", json={"enabled": False}
        )
        self.assertEqual(disabled.status_code, 200)
        self.assertFalse(disabled.json()["enabled"])
        self.assertEqual(self.client.get(self.memory_url(self.account["id"])).json()["counts"]["enabled"], 0)

    def test_memories_and_stopped_edits_are_scoped_to_one_account(self) -> None:
        created = self.client.post(
            self.memory_url(self.account["id"]),
            json={"title": "甲的记忆", "content": "正文"},
        ).json()

        self.assertEqual(self.client.get(self.memory_url(self.other["id"])).json()["counts"]["total"], 0)
        foreign = self.client.put(
            f"{self.memory_url(self.other['id'])}/{created['id']}", json={"title": "越权改名"}
        )
        self.assertEqual(foreign.status_code, 404)
        self.assertEqual(foreign.json()["detail"]["code"], "memory_not_found")

    def test_empty_or_overlong_content_is_rejected(self) -> None:
        blank = self.client.post(self.memory_url(self.account["id"]), json={"title": "空", "content": "   "})
        self.assertEqual(blank.status_code, 400)
        self.assertEqual(blank.json()["detail"]["code"], "memory_content_empty")

        too_long = self.client.post(
            self.memory_url(self.account["id"]), json={"title": "太长", "content": "字" * 4001}
        )
        self.assertEqual(too_long.status_code, 422)

    # ------------------------------------------------------------------ 提示词

    def test_preview_includes_enabled_preferences_and_selected_experiences(self) -> None:
        self.client.post(
            self.memory_url(self.account["id"]),
            json={"title": "开头偏好", "scope": "content", "content": "开头先讲具体场景。"},
        )
        self.client.post(
            self.memory_url(self.account["id"]),
            json={"title": "停用偏好", "scope": "content", "content": "这条不应该出现。"},
        )
        stopped = self.client.get(self.memory_url(self.account["id"])).json()["items"]
        stopped_id = next(item["id"] for item in stopped if item["title"] == "停用偏好")
        self.client.patch(f"{self.memory_url(self.account['id'])}/{stopped_id}", json={"enabled": False})

        experience = self.client.post(
            self.memory_url(self.account["id"]),
            json={"title": "我的经历", "category": "experience", "content": "我做过一期效率工具的视频。"},
        ).json()

        response = self.client.post(
            f"/api/accounts/{self.account['id']}/writing-agent/preview",
            json=draft_payload(experienceIds=[experience["id"]]),
        )

        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertIn("开头先讲具体场景。", payload["prompt"])
        self.assertNotIn("这条不应该出现。", payload["prompt"])
        self.assertIn("我做过一期效率工具的视频。", payload["prompt"])
        self.assertNotIn("memories/", payload["prompt"])
        self.assertEqual([item["title"] for item in payload["applied"]["experiences"]], ["我的经历"])
        self.assertEqual([item["title"] for item in payload["applied"]["preferences"]], ["开头偏好"])
        self.assertEqual(payload["warnings"], [])

    def test_unselected_experience_is_not_injected_and_stale_selection_warns(self) -> None:
        first = self.client.post(
            self.memory_url(self.account["id"]),
            json={"title": "经历甲", "category": "experience", "content": "甲的经历。"},
        ).json()
        second = self.client.post(
            self.memory_url(self.account["id"]),
            json={"title": "经历乙", "category": "experience", "content": "乙的经历。"},
        ).json()
        self.client.patch(f"{self.memory_url(self.account['id'])}/{second['id']}", json={"enabled": False})

        response = self.client.post(
            f"/api/accounts/{self.account['id']}/writing-agent/preview",
            json=draft_payload(experienceIds=[first["id"], "gone-id", second["id"]]),
        )

        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertIn("甲的经历。", payload["prompt"])
        self.assertNotIn("乙的经历。", payload["prompt"])
        self.assertEqual([item["id"] for item in payload["applied"]["experiences"]], [first["id"]])
        self.assertEqual(len(payload["warnings"]), 2)

    def test_unavailable_directory_blocks_generation_instead_of_dropping_memories(self) -> None:
        self.client.post(
            self.memory_url(self.account["id"]),
            json={"title": "会被藏起来的记忆", "content": "正文"},
        )
        config_path = self.workspace / "memory-config.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["directory"] = str(self.root / "unplugged-disk")
        config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

        response = self.client.post(
            f"/api/accounts/{self.account['id']}/writing-agent/preview", json=draft_payload()
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "memory_unavailable")

    def test_script_selections_round_trip_and_are_listed_in_writing_state(self) -> None:
        script = self.store.create_blank_script(self.account["id"], "选题")
        experience = self.client.post(
            self.memory_url(self.account["id"]),
            json={"title": "经历", "category": "experience", "content": "正文。"},
        ).json()

        saved = self.client.put(
            f"/api/scripts/{script['id']}/memory-selections", json={"experienceIds": [experience["id"]]}
        )
        state = self.client.get(f"/api/scripts/{script['id']}/writing-state").json()

        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(state["selections"], {"experienceIds": [experience["id"]], "referenceCopyIds": []})

    def test_adopting_pending_experience_writes_markdown_and_clears_the_queue(self) -> None:
        queued = self.store.queue_pending_experience(
            self.account["id"], node="content", text="多讲具体数字", evidence="第 3 次回传"
        )
        pending_id = queued["pending"]["content"][0]["id"]

        adopted = self.client.post(
            f"/api/accounts/{self.account['id']}/writing-pending/resolve",
            json={"ids": [pending_id], "adopt": True},
        )

        self.assertEqual(adopted.status_code, 200, adopted.text)
        items = self.client.get(self.memory_url(self.account["id"])).json()["items"]
        self.assertEqual([item["title"] for item in items], ["多讲具体数字"])
        self.assertEqual(items[0]["source"], "pending-experience")
        self.assertEqual(items[0]["evidence"], "第 3 次回传")
        self.assertEqual(self.store.list_pending_experiences(self.account["id"])["content"], [])
        files = list((self.workspace / "memories").rglob("*.md"))
        self.assertEqual(len(files), 1)


class LinkScriptMemoryPromptTest(unittest.TestCase):
    """链接脚本走 Agent 写稿时，选中的个人经历和已启用偏好都要进提示词。"""

    def setUp(self) -> None:
        self._temp_dir = TemporaryDirectory()
        root = Path(self._temp_dir.name)
        download_dir = root / "downloads"
        task_dir = download_dir / "writing-task"
        task_dir.mkdir(parents=True)
        (task_dir / "transcript.txt").write_text("原视频文案正文。", encoding="utf-8")
        self.store = WorkspaceStore(root / "workspace", download_dir)
        self.account = self.store.create_account("测试账号", "douyin")
        script = self.store.create_link_script(self.account["id"], "writing-task")
        self.store.mark_link_script(script["id"], "ready")
        (task_dir / "video.json").write_text(
            json.dumps({"title": "链接脚本标题"}, ensure_ascii=False), encoding="utf-8"
        )
        self.task_store = LocalTaskStore(lambda: AppSettings())
        self.task_store._records["writing-task"] = TaskRecord(
            task_id="writing-task", share_text="link", phase="complete", directory=task_dir
        )
        self.script = script
        raw = self.store.get_script(script["id"])
        raw["writingState"] = {
            "structure": {
                "topic": "通勤选题",
                "sections": [{"name": "开场", "purpose": "抓住注意力", "keyPoint": "先讲问题"}],
                "updatedAt": "2026-09-14T00:00:00Z",
            },
            "content": "",
        }
        self.store._write_json(self.store._script_path(script["id"]), raw)
        self.client = TestClient(main.app)
        manager_patch = patch.object(main, "_assistant_manager", return_value=configured_manager(self.store))
        manager_patch.start()
        self.addCleanup(manager_patch.stop)
        self._patches = [
            patch.object(main, "workspace_store", self.store),
            patch.object(main, "task_store", self.task_store),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()
        self._temp_dir.cleanup()

    def test_agent_prompt_carries_preferences_and_selected_experience(self) -> None:
        self.store.append_writing_memory(self.account["id"], "structure", "结构：先给结论再展开")
        self.store.append_writing_memory(self.account["id"], "content", "内容：少用专业词")
        experience = self.store.create_memory(self.account["id"], {
            "title": "我的经历", "category": "experience",
            "content": "我曾经用一周时间整理完全年的资料。",
        })
        self.store.save_memory_selections(self.script["id"], [experience["id"]])

        with patch("app.codex_agent.subprocess.run") as run:
            launched = self.client.post(f"/api/scripts/{self.script['id']}/writing-agent")

        self.assertEqual(launched.status_code, 200, launched.text)
        prompt = context_from_response(self.store, launched)
        self.assertIn("内容：少用专业词", prompt)
        self.assertIn("我曾经用一周时间整理完全年的资料。", prompt)
        # 只注入正文：管理信息不进入提示词。
        self.assertNotIn("memories/", prompt)
        self.assertNotIn("memoryFormat", prompt)

    def test_unselected_experience_never_reaches_the_prompt(self) -> None:
        self.store.create_memory(self.account["id"], {
            "title": "没选中的经历", "category": "experience", "content": "这段经历不该出现。",
        })

        with patch("app.codex_agent.subprocess.run") as run:
            launched = self.client.post(f"/api/scripts/{self.script['id']}/writing-agent")

        prompt = context_from_response(self.store, launched)
        self.assertNotIn("这段经历不该出现。", prompt)
        self.assertNotIn("本篇使用的个人经历", prompt)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
