import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.workspace import WorkspaceStore


TODAY = "2026-09-17"
WEEK = "2026-09-14"
YESTERDAY = "2026-09-16"
TOMORROW = "2026-09-18"


class HomeStoreTest(unittest.TestCase):
    def setUp(self):
        self._temp_dir = TemporaryDirectory()
        root = Path(self._temp_dir.name)
        self.workspace_dir = root / "workspace"
        self.store = WorkspaceStore(self.workspace_dir, root / "downloads")
        self.account = self.store.create_account("账号", "both")
        self.other_account = self.store.create_account("另一个账号", "both")

    def tearDown(self):
        self._temp_dir.cleanup()

    def create_task(self, **overrides):
        payload = {"title": "补拍会议纪要的操作演示", "date": TODAY}
        payload.update(overrides)
        return self.store.create_manual_task(self.account["id"], payload)

    def create_inspiration(self, **overrides):
        payload = {"text": "试试用 AI 整理客户需求", "source": "评论区"}
        payload.update(overrides)
        return self.store.create_inspiration(self.account["id"], payload)

    def create_topic(self, **overrides):
        payload = {
            "title": "AI 会议纪要，为什么总漏掉关键任务",
            "outline": "用一个真实会议演示从录音到待办",
            "category": "daily",
            "format": "video",
            "publishDate": TODAY,
            "materials": "录屏",
            "weekStart": WEEK,
        }
        payload.update(overrides)
        return self.store.create_topic(self.account["id"], payload)

    # ---------------------------------------------------------------- tasks

    def test_manual_task_persists_with_defaults_and_survives_reload(self):
        created = self.store.create_manual_task(self.account["id"], {"title": "  整理素材  "})
        reopened = WorkspaceStore(self.workspace_dir, Path(self._temp_dir.name) / "downloads")
        listed = reopened.list_manual_tasks(self.account["id"])

        self.assertEqual(created["title"], "整理素材")
        self.assertEqual(created["date"], self.store._normalize_task_date(""))
        self.assertFalse(created["done"])
        self.assertEqual(created["kind"], "manual")
        self.assertEqual(listed["total"], 1)
        self.assertEqual(listed["items"][0]["id"], created["id"])

    def test_manual_task_update_completes_and_reopens(self):
        created = self.create_task()

        completed = self.store.update_manual_task(created["id"], {"done": True})
        self.assertTrue(completed["done"])
        self.assertNotEqual(completed["completedAt"], "")

        reopened_task = self.store.update_manual_task(
            created["id"],
            {"done": False, "title": "改过的任务", "date": TOMORROW},
        )
        self.assertFalse(reopened_task["done"])
        self.assertEqual(reopened_task["completedAt"], "")
        self.assertEqual(reopened_task["title"], "改过的任务")
        self.assertEqual(reopened_task["date"], TOMORROW)

    def test_manual_task_validation_and_account_isolation(self):
        with self.assertRaisesRegex(ValueError, "任务标题不能为空"):
            self.create_task(title="   ")
        with self.assertRaisesRegex(ValueError, "任务标题不能超过160个字符"):
            self.create_task(title="字" * 161)
        with self.assertRaisesRegex(ValueError, "任务日期无效"):
            self.create_task(date="2026/09/17")
        with self.assertRaisesRegex(ValueError, "任务字段无效"):
            self.store.update_manual_task("missing", {"unknown": 1})
        with self.assertRaisesRegex(ValueError, "任务不存在"):
            self.store.update_manual_task("missing", {"title": "标题"})

        other = self.store.create_manual_task(self.other_account["id"], {"title": "别的账号的任务"})
        self.assertEqual(self.store.list_manual_tasks(self.account["id"])["items"], [])
        self.assertEqual(self.store.list_manual_tasks(self.other_account["id"])["total"], 1)
        self.assertEqual(other["accountId"], self.other_account["id"])

    def test_manual_task_links_resolve_and_report_a_deleted_target(self):
        topic = self.create_topic()
        task = self.create_task(linkType="topic", linkId=topic["id"])
        self.assertEqual(task["linkTitle"], topic["title"])
        self.assertFalse(task["linkMissing"])

        with self.assertRaisesRegex(ValueError, "不属于当前账号"):
            self.store.create_manual_task(
                self.other_account["id"],
                {"title": "越界关联", "linkType": "topic", "linkId": topic["id"]},
            )

        self.store.delete_topic(topic["id"])
        listed = self.store.list_manual_tasks(self.account["id"])
        self.assertTrue(listed["items"][0]["linkMissing"])
        self.assertEqual(listed["items"][0]["linkTitle"], "")

    def test_manual_task_can_link_a_script_of_the_same_account(self):
        script = self.store.create_blank_script(self.account["id"], "我的 AI 工作流")
        task = self.create_task(linkType="script", linkId=script["id"])

        self.assertEqual(task["linkTitle"], "我的 AI 工作流")
        with self.assertRaisesRegex(ValueError, "不属于当前账号"):
            self.create_task(linkType="script", linkId="missing-script")

    def test_delete_manual_task_returns_the_removed_view(self):
        created = self.create_task()

        removed = self.store.delete_manual_task(created["id"])

        self.assertEqual(removed["id"], created["id"])
        self.assertEqual(self.store.list_manual_tasks(self.account["id"])["items"], [])
        with self.assertRaisesRegex(ValueError, "任务不存在"):
            self.store.delete_manual_task(created["id"])

    # ---------------------------------------------------------- inspirations

    def test_inspiration_records_persist_and_update(self):
        created = self.create_inspiration()
        reopened = WorkspaceStore(self.workspace_dir, Path(self._temp_dir.name) / "downloads")

        self.assertEqual(created["text"], "试试用 AI 整理客户需求")
        self.assertEqual(created["source"], "评论区")
        self.assertEqual(created["topicId"], "")
        self.assertEqual(reopened.list_inspirations(self.account["id"])["total"], 1)

        updated = self.store.update_inspiration(created["id"], {"text": "改过的灵感", "source": ""})
        self.assertEqual(updated["text"], "改过的灵感")
        self.assertEqual(updated["source"], "")

        with self.assertRaisesRegex(ValueError, "灵感内容不能为空"):
            self.store.update_inspiration(created["id"], {"text": "  "})
        with self.assertRaisesRegex(ValueError, "灵感字段无效"):
            self.store.update_inspiration(created["id"], {"unknown": 1})

        self.store.delete_inspiration(created["id"])
        self.assertEqual(self.store.list_inspirations(self.account["id"])["items"], [])

    def test_convert_inspiration_creates_one_topic_and_stays_idempotent(self):
        created = self.create_inspiration()

        first = self.store.convert_inspiration(created["id"], {})
        second = self.store.convert_inspiration(created["id"], {})

        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["topic"]["id"], second["topic"]["id"])
        self.assertEqual(first["inspiration"]["topicId"], first["topic"]["id"])
        self.assertEqual(first["topic"]["outline"], "试试用 AI 整理客户需求")
        self.assertEqual(first["topic"]["category"], "daily")
        self.assertEqual(first["topic"]["materials"], "评论区")
        self.assertEqual(first["topic"]["weekStart"], WorkspaceStore._current_week_start())
        self.assertEqual(len(self.store.list_topics(self.account["id"])["items"]), 1)

    def test_convert_inspiration_accepts_edited_fields_and_recovers_after_delete(self):
        created = self.create_inspiration()
        converted = self.store.convert_inspiration(created["id"], {
            "title": "自定义标题",
            "outline": "自定义大纲",
            "category": "series",
            "format": "article",
            "publishDate": TOMORROW,
            "weekStart": WEEK,
        })
        self.assertEqual(converted["topic"]["title"], "自定义标题")
        self.assertEqual(converted["topic"]["category"], "series")
        self.assertEqual(converted["topic"]["publishDate"], TOMORROW)

        self.store.delete_topic(converted["topic"]["id"])
        listed = self.store.list_inspirations(self.account["id"])
        self.assertTrue(listed["items"][0]["topicMissing"])

        again = self.store.convert_inspiration(created["id"], {})
        self.assertTrue(again["created"])
        self.assertNotEqual(again["topic"]["id"], converted["topic"]["id"])
        self.assertEqual(len(self.store.list_topics(self.account["id"])["items"]), 1)

    # ------------------------------------------------------------- overview

    def test_home_overview_counts_topics_scripts_and_pending_ideas(self):
        self.create_topic()
        script = self.store.create_blank_script(self.account["id"], "我的 AI 工作流")
        self.store.update_workflow_status(script["id"], "ready_to_publish")
        self.create_inspiration()
        converted = self.create_inspiration(text="已经转成选题的灵感")
        self.store.convert_inspiration(converted["id"], {})

        overview = self.store.home_overview(self.account["id"], today=TODAY, week_start=WEEK)

        self.assertEqual(overview["date"], TODAY)
        self.assertEqual(overview["weekStart"], WEEK)
        self.assertEqual(overview["stats"]["topicCount"], 2)
        self.assertEqual(overview["stats"]["scriptCount"], 1)
        self.assertEqual(overview["stats"]["statusCounts"]["ready_to_publish"], 1)
        self.assertEqual(overview["stats"]["statusCounts"]["pending"], 0)
        self.assertEqual(overview["stats"]["pendingInspirationCount"], 1)
        self.assertEqual(overview["inspirations"]["total"], 2)
        self.assertEqual(len(overview["inspirations"]["items"]), 2)

    def test_home_overview_keeps_only_due_unpublished_reminders(self):
        overdue = self.create_topic(title="逾期的选题", publishDate=YESTERDAY)
        self.create_topic(title="今天要发的选题", publishDate=TODAY)
        self.create_topic(title="未来的选题", publishDate=TOMORROW)
        self.create_topic(title="没有排期的选题", publishDate="")
        published = self.create_topic(title="已发布选题", publishDate=YESTERDAY)
        self.store.update_topic(published["id"], {"status": "published"})

        overview = self.store.home_overview(self.account["id"], today=TODAY, week_start=WEEK)
        items = overview["todayTasks"]["items"]

        self.assertEqual(overview["todayTasks"]["count"], 2)
        self.assertEqual([item["title"] for item in items], ["逾期的选题", "今天要发的选题"])
        self.assertEqual(items[0]["overdueDays"], 1)
        self.assertEqual(items[0]["kind"], "topic")
        self.assertEqual(items[0]["topicId"], overdue["id"])
        self.assertEqual(items[1]["overdueDays"], 0)

    def test_home_overview_merges_manual_tasks_and_limits_the_preview(self):
        self.create_task(title="今天的手动任务")
        for index in range(6):
            self.create_topic(title=f"选题 {index}", publishDate=YESTERDAY)

        self.create_topic(title="未来选题", publishDate=TOMORROW)
        self.store.create_manual_task(self.other_account["id"], {"title": "其他账号任务", "date": TODAY})
        overview = self.store.home_overview(self.account["id"], today=TODAY, week_start=WEEK)

        self.assertEqual(overview["todayTasks"]["count"], 7)
        self.assertEqual(len(overview["todayTasks"]["items"]), overview["todayTasks"]["previewLimit"])
        self.assertEqual(overview["todayTasks"]["previewLimit"], 5)
        self.assertEqual(len(overview["todayTasks"]["allItems"]), 7)
        self.assertTrue(all(item["date"] <= TODAY for item in overview["todayTasks"]["allItems"]))

    def test_home_overview_reports_the_week_progress_from_topics(self):
        self.store.save_topic_plan(self.account["id"], WEEK, {"highlight": 2, "daily": 1, "series": 0, "test": 0})
        published = self.create_topic(title="已发布", publishDate="")
        self.store.update_topic(published["id"], {"status": "published"})
        editing = self.create_topic(title="待拍摄", publishDate="")
        self.store.update_topic(editing["id"], {"status": "editing"})
        ready = self.create_topic(title="待发布", publishDate="")
        self.store.update_topic(ready["id"], {"status": "ready_to_publish"})
        self.create_topic(title="下周的选题", publishDate="", weekStart="2026-09-21")

        overview = self.store.home_overview(self.account["id"], today=TODAY, week_start=WEEK)

        self.assertEqual(overview["week"]["target"], 3)
        self.assertEqual(overview["week"]["published"], 1)
        self.assertEqual(overview["week"]["editing"], 1)
        self.assertEqual(overview["week"]["readyToPublish"], 1)
        self.assertEqual(overview["week"]["percent"], 33)

    def test_home_overview_handles_a_week_without_a_target(self):
        self.store.save_topic_plan(self.account["id"], WEEK, {"highlight": 0, "daily": 0, "series": 0, "test": 0})

        overview = self.store.home_overview(self.account["id"], today=TODAY, week_start=WEEK)

        self.assertEqual(overview["week"]["target"], 0)
        self.assertIsNone(overview["week"]["percent"])

    def test_home_task_list_paginates_pending_and_done_items(self):
        for index in range(6):
            self.create_task(title=f"任务 {index}", date=YESTERDAY)
        done = self.create_task(title="已完成的任务")
        self.store.update_manual_task(done["id"], {"done": True})

        first = self.store.list_home_tasks(self.account["id"], page=1, page_size=4, today=TODAY)
        second = self.store.list_home_tasks(self.account["id"], page=2, page_size=4, today=TODAY)
        completed = self.store.list_home_tasks(self.account["id"], scope="done", today=TODAY)
        out_of_range = self.store.list_home_tasks(self.account["id"], page=99, page_size=4, today=TODAY)

        self.assertEqual(first["total"], 6)
        self.assertEqual(first["pageCount"], 2)
        self.assertEqual(len(first["items"]), 4)
        self.assertEqual(len(second["items"]), 2)
        self.assertEqual(second["page"], 2)
        self.assertEqual(out_of_range["page"], 2)
        self.assertEqual([item["title"] for item in completed["items"]], ["已完成的任务"])
        self.assertEqual(completed["total"], 1)

    def test_account_deletion_removes_home_records_and_reports_counts(self):
        self.create_task()
        self.create_inspiration()

        summary = self.store.get_account_deletion_summary(self.account["id"])
        deleted = self.store.delete_account(self.account["id"])

        self.assertEqual(summary["manualTaskCount"], 1)
        self.assertEqual(summary["inspirationCount"], 1)
        self.assertEqual(deleted["deletedManualTaskCount"], 1)
        self.assertEqual(deleted["deletedInspirationCount"], 1)
        tasks = json.loads((self.workspace_dir / "manual-tasks.json").read_text(encoding="utf-8"))
        ideas = json.loads((self.workspace_dir / "inspirations.json").read_text(encoding="utf-8"))
        self.assertEqual(tasks["accounts"], {})
        self.assertEqual(ideas["accounts"], {})


class HomeApiTest(unittest.TestCase):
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

    def test_long_task_notes_create_update_and_reload_without_truncation(self):
        note = "长备注与执行要求。\n" * 100
        with TestClient(app) as client:
            created = client.post(f"/api/accounts/{self.account['id']}/manual-tasks", json={
                "title": "长备注任务", "note": note.strip(),
            })
            self.assertEqual(created.status_code, 200, created.text)
            task_id = created.json()["id"]
            self.assertEqual(created.json()["note"], note.strip())
            updated_note = note + "继续输入" * 200
            updated = client.patch(f"/api/manual-tasks/{task_id}", json={"note": updated_note})
            self.assertEqual(updated.status_code, 200, updated.text)
            reopened = WorkspaceStore(Path(self._temp_dir.name) / "workspace", Path(self._temp_dir.name) / "downloads")
            self.assertEqual(reopened.list_manual_tasks(self.account["id"])["items"][0]["note"], updated_note)

    def test_home_endpoints_cover_tasks_and_inspirations(self):
        account_id = self.account["id"]
        with TestClient(app) as client:
            topic = client.post(f"/api/accounts/{account_id}/topics", json={
                "title": "AI 会议纪要",
                "publishDate": TODAY,
                "weekStart": WEEK,
            }).json()
            task = client.post(f"/api/accounts/{account_id}/manual-tasks", json={
                "title": "补拍操作演示",
                "date": TODAY,
            })
            self.assertEqual(task.status_code, 200)
            task_id = task.json()["id"]

            overview = client.get(f"/api/accounts/{account_id}/home", params={"today": TODAY, "weekStart": WEEK})
            self.assertEqual(overview.status_code, 200)
            body = overview.json()
            self.assertEqual(body["stats"]["topicCount"], 1)
            self.assertEqual(body["todayTasks"]["count"], 2)

            tasks = client.get(f"/api/accounts/{account_id}/home/tasks", params={"today": TODAY, "pageSize": 1})
            self.assertEqual(tasks.status_code, 200)
            self.assertEqual(tasks.json()["total"], 2)
            self.assertEqual(len(tasks.json()["items"]), 1)

            completed = client.patch(f"/api/manual-tasks/{task_id}", json={"done": True})
            self.assertTrue(completed.json()["done"])
            pending_after = client.get(f"/api/accounts/{account_id}/home/tasks", params={"today": TODAY})
            self.assertEqual(pending_after.json()["total"], 1)
            done_list = client.get(
                f"/api/accounts/{account_id}/home/tasks",
                params={"today": TODAY, "scope": "done"},
            )
            self.assertEqual([item["id"] for item in done_list.json()["items"]], [task_id])

            removed = client.delete(f"/api/manual-tasks/{task_id}")
            self.assertEqual(removed.status_code, 204)
            self.assertEqual(client.get(f"/api/accounts/{account_id}/home/tasks").json()["total"], 1)

            idea = client.post(f"/api/accounts/{account_id}/inspirations", json={
                "text": "做一期自动化前后的效率对比",
                "source": "随手记录",
            })
            self.assertEqual(idea.status_code, 200)
            idea_id = idea.json()["id"]
            converted = client.post(f"/api/inspirations/{idea_id}/topic", json={})
            self.assertEqual(converted.status_code, 200)
            self.assertTrue(converted.json()["created"])
            self.assertEqual(converted.json()["topic"]["title"], "做一期自动化前后的效率对比")
            repeated = client.post(f"/api/inspirations/{idea_id}/topic", json={})
            self.assertFalse(repeated.json()["created"])

            updated = client.patch(f"/api/inspirations/{idea_id}", json={"source": "评论区"})
            self.assertEqual(updated.json()["source"], "评论区")
            listed = client.get(f"/api/accounts/{account_id}/inspirations")
            self.assertEqual(listed.json()["total"], 1)
            self.assertEqual(client.delete(f"/api/inspirations/{idea_id}").status_code, 204)
            self.assertEqual(client.get(f"/api/accounts/{account_id}/inspirations").json()["total"], 0)

            self.assertEqual(topic["title"], "AI 会议纪要")

    def test_home_endpoints_reject_invalid_input(self):
        account_id = self.account["id"]
        with TestClient(app) as client:
            self.assertEqual(
                client.post(f"/api/accounts/{account_id}/manual-tasks", json={"title": "  "}).status_code,
                400,
            )
            created = client.post(f"/api/accounts/{account_id}/manual-tasks", json={"title": "任务"})
            task_id = created.json()["id"]
            self.assertEqual(client.patch(f"/api/manual-tasks/{task_id}", json={"date": "2026/09/17"}).status_code, 400)
            self.assertEqual(client.patch("/api/manual-tasks/missing", json={"done": True}).status_code, 400)
            self.assertEqual(client.post(f"/api/accounts/{account_id}/inspirations", json={"text": ""}).status_code, 422)
            self.assertEqual(client.post("/api/inspirations/missing/topic", json={}).status_code, 400)
            self.assertEqual(client.get("/api/accounts/missing-account/home").status_code, 400)


if __name__ == "__main__":
    unittest.main()
