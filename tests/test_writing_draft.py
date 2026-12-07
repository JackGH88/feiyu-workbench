"""直接创建 素材库、创建参数与 Agent 定稿回传。"""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

import app.main as main
from assistant_fixture import configured_manager, context_from_response
from app.writing_assets import BUILTIN_HOOKS, builtin_structures
from app.workspace import WorkspaceStore


def hook(**overrides):
    payload = {
        "id": "hook-pain",
        "name": "先说你的难",
        "content": "第一句说出用户正在经历的难题。",
        "note": "痛点扎心",
        "example": "例：资料找半天，整理又花一晚上？",
        "steps": [],
        "format": "",
    }
    payload.update(overrides)
    return payload


def structure(**overrides):
    payload = {
        "id": "structure-video-problem",
        "name": "痛点解决型",
        "content": "痛点开场 → 我踩的坑 → 3个方法 → 结果对比 → 结尾引导",
        "steps": ["痛点开场", "我踩的坑", "3个方法", "结果对比", "结尾引导"],
        "format": "video",
    }
    payload.update(overrides)
    return payload


def draft_payload(**overrides):
    payload = {
        "title": "资料整理",
        "topic": "如何用 AI 整理一周的工作资料",
        "contentFormat": "video",
        "platform": "douyin",
        "duration": "60-90秒",
        "points": "我接单亏 8000 的经历",
        "advanced": "少用专业词",
        "hook": hook(),
        "structure": structure(),
    }
    payload.update(overrides)
    return payload


class WritingDraftStoreTest(unittest.TestCase):
    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        root = Path(self._temp_dir.name)
        self.workspace_dir = root / "workspace"
        self.store = WorkspaceStore(self.workspace_dir, root / "downloads")
        self.account = self.store.create_account("账号", "douyin")
        self.other = self.store.create_account("另一个账号", "douyin")

    def tearDown(self):
        self._temp_dir.cleanup()

    def test_asset_library_merges_builtin_and_custom_per_account(self):
        listed = self.store.list_writing_assets(self.account["id"])

        self.assertEqual([item["name"] for item in listed["hooks"]][: len(BUILTIN_HOOKS)], [item["name"] for item in BUILTIN_HOOKS])
        self.assertTrue(all(item["builtin"] for item in listed["structures"]))
        self.assertEqual(len(listed["structures"]), len(builtin_structures()))

        created = self.store.create_writing_asset(
            self.account["id"],
            {"kind": "hook", "name": "我的开头", "content": "我踩过一次大坑", "example": "例：我踩过一次大坑"},
        )
        self.assertFalse(created["builtin"])
        self.assertEqual(created["kind"], "hook")

        reopened = WorkspaceStore(self.workspace_dir, Path(self._temp_dir.name) / "downloads")
        self.assertEqual(reopened.list_writing_assets(self.account["id"])["hooks"][-1]["name"], "我的开头")
        self.assertEqual(reopened.list_writing_assets(self.other["id"])["hooks"][-1]["name"], BUILTIN_HOOKS[-1]["name"])

    def test_custom_structure_keeps_format_and_splits_steps(self):
        created = self.store.create_writing_asset(
            self.account["id"],
            {"kind": "structure", "name": "我的结构", "content": "开场 → 举例 → 总结", "format": "article"},
        )

        self.assertEqual(created["format"], "article")
        self.assertEqual(created["steps"], ["开场", "举例", "总结"])
        with self.assertRaisesRegex(ValueError, "内容形式"):
            self.store.create_writing_asset(
                self.account["id"],
                {"kind": "structure", "name": "缺少形式", "content": "开场 → 总结"},
            )

    def test_builtin_assets_cannot_be_edited_or_deleted(self):
        with self.assertRaisesRegex(ValueError, "内置素材"):
            self.store.update_writing_asset("hook-pain", {"name": "改名"})
        with self.assertRaisesRegex(ValueError, "内置素材"):
            self.store.delete_writing_asset("hook-quantified")

    def test_custom_asset_update_and_delete_are_scoped(self):
        created = self.store.create_writing_asset(
            self.account["id"], {"kind": "hook", "name": "开头", "content": "内容"},
        )
        updated = self.store.update_writing_asset(created["id"], {"name": "新名字", "content": "新内容"})

        self.assertEqual(updated["name"], "新名字")
        with self.assertRaisesRegex(ValueError, "素材名称|素材内容"):
            self.store.update_writing_asset(created["id"], {"content": "   "})
        self.store.delete_writing_asset(created["id"])
        with self.assertRaises(KeyError):
            self.store.update_writing_asset(created["id"], {"name": "又改名"})

    def test_draft_script_freezes_settings_and_rejects_format_mismatch(self):
        script = self.store.create_script_draft(self.account["id"], draft_payload())

        self.assertEqual(script["source"], "blank")
        self.assertEqual(script["processingStatus"], "ready")
        self.assertEqual(script["creation"]["hook"]["name"], "先说你的难")
        self.assertEqual(script["creation"]["structure"]["steps"][0], "痛点开场")
        self.assertEqual(script["creation"]["points"], "我接单亏 8000 的经历")
        self.assertEqual(script["title"], "资料整理")

        with self.assertRaisesRegex(ValueError, "结构模板"):
            self.store.create_script_draft(
                self.account["id"], draft_payload(contentFormat="article"),
            )

    def test_article_draft_accepts_article_structure(self):
        script = self.store.create_script_draft(
            self.account["id"],
            draft_payload(
                contentFormat="article",
                structure=structure(format="article", name="图文痛点"),
            ),
        )

        self.assertEqual(script["creation"]["contentFormat"], "article")
        self.assertEqual(script["creation"]["structure"]["format"], "article")

    def test_agent_task_writes_descriptor_and_applies_return(self):
        script = self.store.create_script_draft(self.account["id"], draft_payload())
        task = self.store.create_writing_agent_task(
            script["id"], task_id="task-1", endpoint="http://127.0.0.1:18427/api/writing-agent-tasks/task-1",
            token="token-1",
        )
        descriptor = json.loads(Path(task["descriptorPath"]).read_text(encoding="utf-8"))

        self.assertEqual(descriptor["scriptId"], script["id"])
        self.assertEqual(descriptor["accountId"], self.account["id"])
        self.assertEqual(task["task"]["status"], "awaiting")

        result = self.store.submit_writing_agent_return(
            "task-1",
            {"submissionId": "s-1", "content": "定稿内容", "experiences": [{"rule": "开头先讲结果", "node": "content"}]},
        )

        self.assertTrue(result["applied"])
        self.assertEqual(result["candidateCreated"], 1)
        self.assertEqual(self.store.get_script(script["id"])["content"], "定稿内容")
        self.assertEqual(self.store.get_writing_agent_task(script["id"])["status"], "applied")

    def test_repeated_submission_is_not_written_twice(self):
        script = self.store.create_script_draft(self.account["id"], draft_payload())
        self.store.create_writing_agent_task(
            script["id"], task_id="task-2", endpoint="http://127.0.0.1:18427/api/writing-agent-tasks/task-2",
            token="token-2",
        )
        self.store.submit_writing_agent_return("task-2", {"submissionId": "s-1", "content": "第一版"})

        again = self.store.submit_writing_agent_return("task-2", {"submissionId": "s-1", "content": "第二版"})

        self.assertTrue(again["applied"])
        self.assertIn("已经处理过", again["message"])
        self.assertEqual(self.store.get_script(script["id"])["content"], "第一版")

    def test_changed_content_and_repeated_returns_overwrite(self):
        for source in ("blank", "link"):
            with self.subTest(source=source):
                script = self.store.create_script_draft(self.account["id"], draft_payload())
                script["source"] = source
                self.store._write_json(self.store._script_path(script["id"]), script)
                task_id = "task-" + source
                self.store.create_writing_agent_task(
                    script["id"], task_id=task_id, endpoint="http://127.0.0.1:18427/return", token="test",
                )
                self.store.apply_script_content(script["id"], "后来修改的正文")
                for number in (1, 2):
                    result = self.store.submit_writing_agent_return(task_id, {
                        "submissionId": str(number), "content": f"回传{number}",
                    })
                    self.assertTrue(result["applied"])
                    updated = self.store.get_script(script["id"])
                    self.assertEqual(self.store._script_content(updated), f"回传{number}")
                    self.assertNotIn("pendingReturn", updated["writingAgentTask"])
                self.store.submit_writing_agent_return(task_id, {"submissionId": "1", "content": "重复旧稿"})
                self.assertEqual(self.store._script_content(self.store.get_script(script["id"])), "回传2")

    def test_return_rejects_superseded_task_and_changed_account(self):
        script = self.store.create_script_draft(self.account["id"], draft_payload())
        for task_id in ("old-task", "current-task"):
            self.store.create_writing_agent_task(script["id"], task_id=task_id,
                endpoint="http://127.0.0.1/return", token="test")
        self.store.apply_script_content(script["id"], "保留正文")
        with self.assertRaises(ValueError):
            self.store.submit_writing_agent_return("old-task", {"submissionId": "old", "content": "失效稿"})
        updated = self.store.get_script(script["id"])
        updated["accountId"] = self.other["id"]
        self.store._write_json(self.store._script_path(script["id"]), updated)
        with self.assertRaises(ValueError):
            self.store.submit_writing_agent_return("current-task", {"submissionId": "new", "content": "错账号稿"})
        self.assertEqual(self.store.get_script(script["id"])["content"], "保留正文")

    def test_legacy_pending_return_migrates_once(self):
        for source in ("blank", "link"):
            with self.subTest(source=source):
                script = self.store.create_script_draft(self.account["id"], draft_payload())
                script["source"] = source
                script["writingAgentTask"] = {
                    "taskId": "legacy", "status": "pending_return",
                    "pendingReturn": {"content": "历史回传稿", "submissionId": "legacy-1"},
                }
                self.store._write_json(self.store._script_path(script["id"]), script)
                reopened = WorkspaceStore(self.workspace_dir, self.workspace_dir.parent / "downloads")
                updated = reopened.get_script(script["id"])
                self.assertEqual(reopened._script_content(updated), "历史回传稿")
                self.assertEqual(updated["writingAgentTask"]["status"], "applied")
                self.assertEqual(updated["writingAgentTask"]["submissionIds"], ["legacy-1"])
                self.assertNotIn("pendingReturn", updated["writingAgentTask"])
                reopened.apply_script_content(script["id"], "迁移后编辑")
                reopened = WorkspaceStore(self.workspace_dir, self.workspace_dir.parent / "downloads")
                self.assertEqual(reopened._script_content(reopened.get_script(script["id"])), "迁移后编辑")

    def test_return_for_deleted_script_never_writes_elsewhere(self):
        script = self.store.create_script_draft(self.account["id"], draft_payload())
        self.store.create_writing_agent_task(
            script["id"], task_id="task-5", endpoint="http://127.0.0.1:18427/api/writing-agent-tasks/task-5",
            token="token-5",
        )
        self.store.delete_script(script["id"])

        with self.assertRaises(KeyError):
            self.store.submit_writing_agent_return("task-5", {"submissionId": "s-1", "content": "内容"})

    def test_pending_experiences_activate_only_after_confirmation(self):
        script = self.store.create_script_draft(self.account["id"], draft_payload())
        self.store.create_writing_agent_task(
            script["id"], task_id="task-6", endpoint="http://127.0.0.1:18427/api/writing-agent-tasks/task-6",
            token="token-6",
        )
        self.store.submit_writing_agent_return(
            "task-6",
            {
                "submissionId": "s-1",
                "content": "内容",
                "experiences": [{"rule": "多说数字", "evidence": "用户要求的", "node": "content"}],
            },
        )

        pending = self.store.list_pending_experiences(self.account["id"])
        self.assertEqual([item["text"] for item in pending["content"]], ["多说数字"])
        self.assertEqual(self.store.read_account_memory(self.account["id"])["content"]["preferences"], [])

        self.store.resolve_pending_experiences(self.account["id"], [pending["content"][0]["id"]], adopt=True)

        preferences = self.store.read_account_memory(self.account["id"])["content"]["preferences"]
        self.assertEqual([item["text"] for item in preferences], ["多说数字"])
        self.assertEqual(self.store.list_pending_experiences(self.account["id"])["content"], [])


class WritingDraftApiTest(unittest.TestCase):
    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        root = Path(self._temp_dir.name)
        self.store = WorkspaceStore(root / "workspace", root / "downloads")
        self.account = self.store.create_account("账号", "douyin")
        self.client = TestClient(main.app)
        manager_patch = patch.object(main, "_assistant_manager", return_value=configured_manager(self.store))
        manager_patch.start()
        self.addCleanup(manager_patch.stop)
        self._patches = [
            patch.object(main, "workspace_store", self.store),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self):
        for item in self._patches:
            item.stop()
        self._temp_dir.cleanup()

    def test_asset_routes_round_trip(self):
        created = self.client.post(
            f"/api/accounts/{self.account['id']}/writing-assets",
            json={"kind": "hook", "name": "自定义开头", "content": "内容"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        asset_id = created.json()["id"]

        listed = self.client.get(f"/api/accounts/{self.account['id']}/writing-assets").json()
        self.assertEqual(listed["hooks"][-1]["name"], "自定义开头")
        self.assertTrue(listed["structures"][0]["builtin"])

        patched = self.client.patch(f"/api/writing-assets/{asset_id}", json={"name": "改过的开头"})
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(patched.json()["name"], "改过的开头")
        self.assertEqual(self.client.delete(f"/api/writing-assets/{asset_id}").status_code, 204)
        self.assertEqual(self.client.patch("/api/writing-assets/hook-pain", json={"name": "x"}).status_code, 400)

    def test_preview_does_not_create_a_script(self):
        response = self.client.post(
            f"/api/accounts/{self.account['id']}/writing-agent/preview", json=draft_payload(),
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("如何用 AI 整理一周的工作资料", response.json()["prompt"])
        self.assertNotIn("回传方式", response.json()["prompt"])
        self.assertNotIn("防同质化设置", response.json()["prompt"])
        self.assertNotIn("去同质化要求", response.json()["prompt"])
        self.assertEqual(self.store.list_scripts(self.account["id"]), [])
        self.assertEqual(
            self.client.post(
                f"/api/accounts/{self.account['id']}/writing-agent/preview",
                json=draft_payload(),
                headers={"Origin": "https://example.com"},
            ).status_code,
            403,
        )

    def test_agent_launch_creates_script_then_reuses_it(self):
        with patch("app.codex_agent.subprocess.run") as run:
            first = self.client.post(
                f"/api/accounts/{self.account['id']}/writing-agent", json=draft_payload(),
            )
            self.assertEqual(first.status_code, 200, first.text)
            script_id = first.json()["scriptId"]
            second = self.client.post(
                f"/api/accounts/{self.account['id']}/writing-agent",
                json=draft_payload(scriptId=script_id, topic="改过的主题"),
            )

        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["scriptId"], script_id)
        self.assertEqual(len(self.store.list_scripts(self.account["id"])), 1)
        prompt = parse_qs(urlparse(run.call_args.args[0][3]).query)["prompt"][0]
        self.assertNotIn("防同质化设置", prompt)
        self.assertNotIn("去同质化要求", prompt)
        self.assertIn("回传方式", prompt)
        self.assertIn("写作任务文件", prompt.replace("任务描述文件", "写作任务文件"))
        self.assertIn("定稿", prompt)
        self.assertEqual(self.store.get_script(script_id)["creation"]["topic"], "改过的主题")
        self.assertEqual(self.store.get_writing_agent_task(script_id)["status"], "awaiting")
        # 账号与脚本 ID 通过任务描述文件绑定，提示词只暴露描述文件路径。
        descriptor_path = self.store.writing_agent_descriptor_path(second.json()["taskId"])
        self.assertIn(str(descriptor_path), prompt)
        descriptor = json.loads(descriptor_path.read_text(encoding="utf-8"))
        self.assertEqual(descriptor["scriptId"], script_id)
        self.assertEqual(descriptor["accountId"], self.account["id"])
        self.assertIn("scriptId", prompt)
        self.assertIn("accountId", prompt)

    def test_return_endpoint_checks_token_and_host(self):
        with patch("app.codex_agent.subprocess.run"):
            launched = self.client.post(
                f"/api/accounts/{self.account['id']}/writing-agent", json=draft_payload(),
            )
        task_id = launched.json()["taskId"]
        descriptor = json.loads(
            (self.store.writing_agent_descriptor_path(task_id)).read_text(encoding="utf-8")
        )

        rejected = self.client.post(
            f"/api/writing-agent-tasks/{task_id}",
            json={"content": "内容"},
            headers={"X-Writing-Agent-Token": "wrong"},
        )
        self.assertEqual(rejected.status_code, 403)

        accepted = self.client.post(
            f"/api/writing-agent-tasks/{task_id}",
            json={"submissionId": "s-1", "content": "定稿脚本"},
            headers={"X-Writing-Agent-Token": descriptor["token"]},
        )

        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertTrue(accepted.json()["applied"])
        self.assertEqual(self.store.get_script(launched.json()["scriptId"])["content"], "定稿脚本")

    def test_direct_return_and_pending_experience_routes(self):
        script = self.store.create_script_draft(self.account["id"], draft_payload())
        self.store.create_writing_agent_task(
            script["id"], task_id="task-api", endpoint="http://127.0.0.1:18427/api/writing-agent-tasks/task-api",
            token="token-api",
        )
        self.store.apply_script_content(script["id"], "后来改的")
        self.store.submit_writing_agent_return(
            "task-api",
            {"submissionId": "s-1", "content": "回传稿", "experiences": [{"rule": "先讲结果", "node": "content"}]},
        )

        pending = self.client.get(f"/api/accounts/{self.account['id']}/writing-pending").json()
        self.assertEqual(len(pending["content"]), 1)
        resolved = self.client.post(
            f"/api/accounts/{self.account['id']}/writing-pending/resolve",
            json={"ids": [pending["content"][0]["id"]], "adopt": True},
        )
        self.assertEqual(resolved.status_code, 200, resolved.text)

        adopted = self.client.post(f"/api/scripts/{script['id']}/writing-return/adopt")
        self.assertEqual(adopted.status_code, 400, adopted.text)
        self.assertEqual(self.store.get_script(script["id"])["content"], "回传稿")


if __name__ == "__main__":
    unittest.main()
