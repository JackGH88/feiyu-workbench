import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.workspace import DEFAULT_TOPIC_TARGETS, WorkspaceStore


WEEK = "2026-09-14"
NEXT_WEEK = "2026-09-21"


class TopicStoreTest(unittest.TestCase):
    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        root = Path(self._temp_dir.name)
        self.workspace_dir = root / "workspace"
        self.store = WorkspaceStore(self.workspace_dir, root / "downloads")
        self.account = self.store.create_account("账号", "both")
        self.other_account = self.store.create_account("另一个账号", "both")

    def tearDown(self):
        self._temp_dir.cleanup()

    def create_topic(self, **overrides):
        payload = {
            "title": "让 Codex 自动整理每天的 AI 资讯",
            "outline": "展示从资讯收集到选题清单的过程",
            "category": "highlight",
            "format": "video",
            "publishDate": "2026-09-18",
            "materials": "运行录屏、结果截图",
            "weekStart": WEEK,
        }
        payload.update(overrides)
        return self.store.create_topic(self.account["id"], payload)

    def test_topics_persist_with_week_and_default_targets(self):
        created = self.create_topic()
        reopened = WorkspaceStore(self.workspace_dir, Path(self._temp_dir.name) / "downloads")
        listed = reopened.list_topics(self.account["id"])

        self.assertEqual(created["status"], "pending_creation")
        self.assertEqual(created["scriptId"], "")
        self.assertEqual(listed["items"][0]["title"], "让 Codex 自动整理每天的 AI 资讯")
        self.assertEqual(listed["items"][0]["weekStart"], WEEK)
        self.assertEqual(listed["items"][0]["publishDate"], "2026-09-18")
        self.assertEqual(listed["defaultTargets"], DEFAULT_TOPIC_TARGETS)
        self.assertEqual(listed["plans"], {})

    def test_topics_are_isolated_per_account(self):
        self.create_topic()

        self.assertEqual(self.store.list_topics(self.other_account["id"])["items"], [])
        with self.assertRaisesRegex(ValueError, "账号不存在"):
            self.store.list_topics("missing-account")

    def test_topic_validation_rejects_blank_title_and_invalid_fields(self):
        with self.assertRaisesRegex(ValueError, "选题标题不能为空"):
            self.create_topic(title="   ")
        with self.assertRaisesRegex(ValueError, "选题分类无效"):
            self.create_topic(category="unknown")
        with self.assertRaisesRegex(ValueError, "内容形式无效"):
            self.create_topic(format="audio")
        with self.assertRaisesRegex(ValueError, "计划发布日期无效"):
            self.create_topic(publishDate="2026/09/18")
        with self.assertRaisesRegex(ValueError, "周起始日期必须是周一"):
            self.create_topic(weekStart="2026-09-16")
        with self.assertRaisesRegex(ValueError, "一句话大纲不能超过2000个字符"):
            self.create_topic(outline="字" * 2001)
        self.assertEqual(self.store.list_topics(self.account["id"])["items"], [])

    def test_topic_without_week_start_uses_the_current_monday(self):
        created = self.store.create_topic(self.account["id"], {"title": "未指定周"})

        self.assertEqual(created["weekStart"], WorkspaceStore._current_week_start())
        self.assertEqual(created["publishDate"], "")

    def test_update_topic_moves_week_and_resets_confirmation(self):
        created = self.create_topic()
        self.store.confirm_topic_plan(self.account["id"], WEEK)

        updated = self.store.update_topic(created["id"], {"weekStart": NEXT_WEEK, "title": "  新标题  "})
        listed = self.store.list_topics(self.account["id"])

        self.assertEqual(updated["title"], "新标题")
        self.assertEqual(updated["weekStart"], NEXT_WEEK)
        self.assertEqual(listed["items"][0]["weekStart"], NEXT_WEEK)
        self.assertEqual(listed["plans"][WEEK]["confirmedAt"], "")
        self.assertEqual(listed["plans"][WEEK]["targets"], DEFAULT_TOPIC_TARGETS)
        with self.assertRaisesRegex(ValueError, "选题字段无效"):
            self.store.update_topic(created["id"], {"unknown": 1})

    def test_status_only_change_keeps_the_week_confirmation(self):
        created = self.create_topic()
        self.store.confirm_topic_plan(self.account["id"], WEEK)

        self.store.update_topic(created["id"], {"status": "editing"})
        listed = self.store.list_topics(self.account["id"])

        self.assertEqual(listed["items"][0]["status"], "editing")
        self.assertNotEqual(listed["plans"][WEEK]["confirmedAt"], "")
        with self.assertRaisesRegex(ValueError, "选题状态无效"):
            self.store.update_topic(created["id"], {"status": "unknown"})

    def test_topics_start_at_pending_creation_and_accept_that_status(self):
        created = self.create_topic()

        self.assertEqual(created["status"], "pending_creation")
        updated = self.store.update_topic(created["id"], {"status": "pending_creation"})

        self.assertEqual(updated["status"], "pending_creation")
        with self.assertRaisesRegex(ValueError, "选题状态无效"):
            self.store.update_topic(created["id"], {"status": "pending_creation "})

    def test_legacy_pending_topics_without_a_script_read_as_pending_creation(self):
        self.create_topic()
        path = self.workspace_dir / "topic-plans.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["accounts"][self.account["id"]]["topics"][0]["status"] = "pending"
        path.write_text(json.dumps(data), encoding="utf-8")

        listed = self.store.list_topics(self.account["id"])

        self.assertEqual(listed["items"][0]["status"], "pending_creation")
        stored = json.loads(path.read_text(encoding="utf-8"))["accounts"][self.account["id"]]["topics"][0]
        self.assertEqual(stored["status"], "pending", "reading a legacy topic must not rewrite it")

    def test_a_linked_script_still_owns_the_shown_status(self):
        created = self.create_topic()
        script = self.store.create_script_draft(self.account["id"], {"title": "起稿", "topicId": created["id"]})

        # New topic scripts start at 待处理; later changes follow the script.
        self.assertEqual(script["workflowStatus"], "pending")
        self.assertEqual(self.store.list_topics(self.account["id"])["items"][0]["status"], "pending")
        self.store.update_workflow_status(script["id"], "editing")
        self.assertEqual(self.store.list_topics(self.account["id"])["items"][0]["status"], "editing")

    def test_creating_a_script_from_a_topic_links_it_back(self):
        created = self.create_topic()
        script = self.store.create_script_draft(self.account["id"], {"title": "起稿", "topicId": created["id"]})
        listed = self.store.list_topics(self.account["id"])["items"][0]

        self.assertEqual(listed["scriptId"], script["id"])
        self.assertEqual(listed["status"], "pending")

        second = self.store.create_script_draft(self.account["id"], {"title": "另一份", "topicId": created["id"]})
        self.assertNotEqual(second["id"], script["id"])
        self.assertEqual(
            self.store.list_topics(self.account["id"])["items"][0]["scriptId"],
            script["id"],
            "a second draft must not steal the topic's existing script",
        )
        self.assertEqual(
            self.store.list_topics(self.account["id"])["items"][0]["status"],
            "pending",
            "a second draft must not disturb the linked topic either",
        )

    def test_saving_creation_links_an_existing_script_to_its_topic(self):
        created = self.create_topic()
        script = self.store.create_script_draft(self.account["id"], {"title": "起稿"})

        self.assertEqual(self.store.list_topics(self.account["id"])["items"][0]["scriptId"], "")
        self.store.save_script_creation(script["id"], {"title": "起稿", "topicId": created["id"]})

        self.assertEqual(self.store.list_topics(self.account["id"])["items"][0]["scriptId"], script["id"])

    def test_a_topic_id_from_another_account_is_never_linked(self):
        created = self.create_topic()

        self.store.create_script_draft(self.other_account["id"], {"title": "别人的脚本", "topicId": created["id"]})
        listed = self.store.list_topics(self.account["id"])["items"][0]

        self.assertEqual(listed["scriptId"], "")
        self.assertEqual(listed["status"], "pending_creation")

    def test_an_unknown_topic_id_does_not_break_script_creation(self):
        script = self.store.create_script_draft(self.account["id"], {"title": "孤儿脚本", "topicId": "missing"})

        self.assertEqual(script["workflowStatus"], "pending")
        self.assertEqual(self.store.get_script(script["id"])["title"], "孤儿脚本")

    def test_a_topic_already_in_the_script_list_is_untouched(self):
        created = self.create_topic()
        script = self.store.create_script_from_topic(created["id"])["script"]
        self.store.update_workflow_status(script["id"], "ready_to_publish")

        # 待创作 never shows up for a linked topic, and its status follows the script.
        linked = self.store.list_topics(self.account["id"])["items"][0]
        self.assertEqual(linked["status"], "ready_to_publish")
        self.store.create_script_draft(self.account["id"], {"title": "无关脚本"})
        self.store.save_script_creation(script["id"], {"title": script["title"], "topicId": created["id"]})
        self.store.update_topic(created["id"], {"status": "pending_creation"})

        after = self.store.list_topics(self.account["id"])["items"][0]
        self.assertEqual(after["scriptId"], script["id"])
        self.assertEqual(after["status"], "ready_to_publish", "the linked script keeps owning the status")
        self.assertEqual(self.store.get_script(script["id"])["workflowStatus"], "ready_to_publish")

    def test_plan_targets_persist_and_confirmation_requires_topics(self):
        with self.assertRaisesRegex(ValueError, "先添加选题再确认"):
            self.store.confirm_topic_plan(self.account["id"], WEEK)

        targets = {"highlight": 2, "daily": 1, "series": 1, "test": 0}
        saved = self.store.save_topic_plan(self.account["id"], WEEK, targets)
        self.create_topic()
        confirmed = self.store.confirm_topic_plan(self.account["id"], WEEK)
        listed = self.store.list_topics(self.account["id"])

        self.assertEqual(saved["targets"], targets)
        self.assertEqual(saved["confirmedAt"], "")
        self.assertNotEqual(confirmed["confirmedAt"], "")
        self.assertEqual(listed["plans"][WEEK]["targets"], targets)
        with self.assertRaisesRegex(ValueError, "每个分类的目标不能超过50条"):
            self.store.save_topic_plan(self.account["id"], WEEK, {"highlight": 51, "daily": 0, "series": 0, "test": 0})

        self.store.create_topic(self.account["id"], {"title": "新增选题", "weekStart": WEEK})
        self.assertEqual(self.store.list_topics(self.account["id"])["plans"][WEEK]["confirmedAt"], "")

    def test_create_script_from_topic_is_idempotent_and_seeds_reference_notes(self):
        created = self.create_topic()

        first = self.store.create_script_from_topic(created["id"])
        second = self.store.create_script_from_topic(created["id"])
        script = self.store.get_script(first["script"]["id"])
        listed = self.store.list_topics(self.account["id"])

        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["script"]["id"], second["script"]["id"])
        self.assertEqual(len(self.store.list_scripts(self.account["id"])), 1)
        self.assertEqual(script["title"], created["title"])
        self.assertIn("选题：让 Codex 自动整理每天的 AI 资讯", script["content"])
        self.assertIn("准备素材：运行录屏、结果截图", script["content"])
        self.assertEqual(listed["items"][0]["scriptId"], script["id"])
        self.assertEqual(listed["items"][0]["status"], "pending")

    def test_linked_script_owns_the_topic_status(self):
        created = self.create_topic()
        linked = self.store.create_script_from_topic(created["id"])["script"]

        self.store.update_workflow_status(linked["id"], "published")
        self.assertEqual(self.store.list_topics(self.account["id"])["items"][0]["status"], "published")

        updated = self.store.update_topic(created["id"], {"status": "ready_to_publish"})
        self.assertEqual(self.store.get_script(linked["id"])["workflowStatus"], "ready_to_publish")
        self.assertEqual(updated["status"], "ready_to_publish")

    def test_editing_a_topic_never_overwrites_the_linked_script_body(self):
        created = self.create_topic()
        script = self.store.create_script_from_topic(created["id"])["script"]

        self.store.update_topic(created["id"], {"title": "改过的标题", "outline": "改过的大纲"})
        reloaded = self.store.get_script(script["id"])

        self.assertEqual(reloaded["title"], created["title"])
        self.assertNotIn("改过的大纲", reloaded["content"])

    def test_deleting_a_topic_keeps_its_script(self):
        created = self.create_topic()
        script = self.store.create_script_from_topic(created["id"])["script"]

        removed = self.store.delete_topic(created["id"])

        self.assertEqual(removed["id"], created["id"])
        self.assertEqual(self.store.list_topics(self.account["id"])["items"], [])
        self.assertEqual(self.store.get_script(script["id"])["id"], script["id"])
        with self.assertRaisesRegex(ValueError, "选题不存在"):
            self.store.delete_topic(created["id"])

    def test_deleting_or_moving_the_script_unlinks_the_topic_and_keeps_its_status(self):
        created = self.create_topic()
        script = self.store.create_script_from_topic(created["id"])["script"]
        self.store.update_workflow_status(script["id"], "published")

        moved = self.store.move_script(script["id"], self.other_account["id"])
        after_move = self.store.list_topics(self.account["id"])["items"][0]

        self.assertEqual(moved["accountId"], self.other_account["id"])
        self.assertEqual(after_move["scriptId"], "")
        self.assertEqual(after_move["status"], "published")
        self.assertEqual(self.store.list_topics(self.other_account["id"])["items"], [])

        self.store.delete_script(script["id"])
        self.assertEqual(self.store.list_topics(self.account["id"])["items"][0]["status"], "published")

    def test_account_deletion_reports_and_removes_topics(self):
        self.create_topic()

        summary = self.store.get_account_deletion_summary(self.account["id"])
        deleted = self.store.delete_account(self.account["id"])

        self.assertEqual(summary["topicCount"], 1)
        self.assertEqual(deleted["deletedTopicCount"], 1)
        stored = json.loads((self.workspace_dir / "topic-plans.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["accounts"], {})


class TopicApiTest(unittest.TestCase):
    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        root = Path(self._temp_dir.name)
        self.store = WorkspaceStore(root / "workspace", root / "downloads")
        self.account = self.store.create_account("账号", "both")
        self.patcher = patch("app.main.workspace_store", self.store)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def tearDown(self):
        self._temp_dir.cleanup()

    def test_topic_endpoints_cover_the_weekly_planning_flow(self):
        with TestClient(app) as client:
            created = client.post(f"/api/accounts/{self.account['id']}/topics", json={
                "title": "用 Codex 整理每天的 AI 资讯",
                "outline": "展示整理过程",
                "category": "daily",
                "format": "article",
                "publishDate": "2026-09-18",
                "materials": "截图",
                "weekStart": WEEK,
            })
            topic_id = created.json()["id"]
            listed = client.get(f"/api/accounts/{self.account['id']}/topics")
            plan = client.put(f"/api/accounts/{self.account['id']}/topic-plans/{WEEK}", json={
                "targets": {"highlight": 1, "daily": 2, "series": 0, "test": 0},
            })
            patched = client.patch(f"/api/topics/{topic_id}", json={"title": "改过的标题", "status": "editing"})
            confirmed = client.post(f"/api/accounts/{self.account['id']}/topic-plans/{WEEK}/confirm")
            linked = client.post(f"/api/topics/{topic_id}/script")
            relinked = client.post(f"/api/topics/{topic_id}/script")
            removed = client.delete(f"/api/topics/{topic_id}")

        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.json()["category"], "daily")
        self.assertEqual(created.json()["status"], "pending_creation")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["items"][0]["id"], topic_id)
        self.assertEqual(plan.status_code, 200)
        self.assertEqual(plan.json()["targets"]["daily"], 2)
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(patched.json()["title"], "改过的标题")
        self.assertEqual(confirmed.status_code, 200)
        self.assertNotEqual(confirmed.json()["confirmedAt"], "")
        self.assertTrue(linked.json()["created"])
        self.assertFalse(relinked.json()["created"])
        self.assertEqual(linked.json()["script"]["id"], relinked.json()["script"]["id"])
        self.assertEqual(removed.status_code, 204)

    def test_topic_endpoints_report_validation_and_missing_records(self):
        with TestClient(app) as client:
            blank = client.post(f"/api/accounts/{self.account['id']}/topics", json={"title": "   "})
            bad_status = client.post(f"/api/accounts/{self.account['id']}/topics", json={"title": "状态不对"})
            wrong_week = client.post(f"/api/accounts/{self.account['id']}/topics", json={
                "title": "日期不对", "weekStart": "2026-09-16",
            })
            missing_account = client.get("/api/accounts/missing/topics")
            extra_field = client.post(f"/api/accounts/{self.account['id']}/topics", json={
                "title": "多余字段", "unexpected": True,
            })
            missing_topic = client.patch("/api/topics/missing", json={"title": "不存在"})
            missing_delete = client.delete("/api/topics/missing")
            missing_script = client.post("/api/topics/missing/script")
            rejected_status = client.patch(f"/api/topics/{bad_status.json()['id']}", json={"status": "unknown"})
            kept_status = client.patch(f"/api/topics/{bad_status.json()['id']}", json={"status": "pending_creation"})

        self.assertEqual(blank.status_code, 400)
        self.assertEqual(blank.json()["detail"]["message"], "选题标题不能为空。")
        self.assertEqual(wrong_week.status_code, 400)
        self.assertEqual(wrong_week.json()["detail"]["code"], "workspace_validation_failed")
        self.assertEqual(missing_account.status_code, 400)
        self.assertEqual(extra_field.status_code, 422)
        self.assertEqual(missing_topic.status_code, 400)
        self.assertEqual(missing_delete.status_code, 400)
        self.assertEqual(missing_script.status_code, 400)
        self.assertEqual(rejected_status.status_code, 422, "an unknown 选题状态 is rejected by the schema")
        self.assertEqual(kept_status.status_code, 200)
        self.assertEqual(kept_status.json()["status"], "pending_creation")

    def test_a_topic_is_linked_when_its_draft_script_is_created(self):
        with TestClient(app) as client:
            topic = client.post(f"/api/accounts/{self.account['id']}/topics", json={
                "title": "用 Codex 整理每天的 AI 资讯", "weekStart": WEEK,
            }).json()
            draft = client.post(f"/api/accounts/{self.account['id']}/scripts/draft", json={
                "title": "用 Codex 整理每天的 AI 资讯", "topicId": topic["id"],
            })
            listed = client.get(f"/api/accounts/{self.account['id']}/topics")

        self.assertEqual(draft.status_code, 200)
        self.assertEqual(draft.json()["creation"]["topicId"], topic["id"])
        self.assertEqual(listed.json()["items"][0]["scriptId"], draft.json()["id"])
        self.assertEqual(draft.json()["workflowStatus"], "pending", "new scripts start at 待处理")
        self.assertEqual(listed.json()["items"][0]["status"], "pending")


if __name__ == "__main__":
    unittest.main()
