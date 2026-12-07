from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from app.workspace import WorkspaceStore


class WorkspaceStoreTest(unittest.TestCase):
    """记忆正文以 Markdown 为唯一来源：写入生成文件，读取只认文件。"""

    def test_cover_title_generation_persists_completion_failure_and_restart_interruption(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_blank_script(account["id"], "封面标题")

            store.start_cover_title_generation(script["id"], "cover-title-success")
            self.assertTrue(store.complete_cover_title_generation(script["id"], "cover-title-success", {
                "mainTitle": "通勤显瘦穿搭", "subtitle": "三套不费力搭配思路",
            }))
            completed = store.get_cover_status(script["id"])
            store.start_cover_title_generation(script["id"], "cover-title-failure")
            self.assertTrue(store.fail_cover_title_generation(
                script["id"], "cover-title-failure", code="upstream_failed", message="调用失败"
            ))
            store.start_cover_title_generation(script["id"], "cover-title-interrupted")
            interrupted = store.interrupt_running_cover_title_generations()
            recovered = WorkspaceStore(root / "workspace", root / "downloads").get_cover_status(script["id"])

        self.assertIn("主标题：“通勤显瘦穿搭”", completed["state"]["prompt"])
        self.assertEqual(completed["titleGeneration"]["status"], "completed")
        self.assertEqual(interrupted, 1)
        self.assertEqual(recovered["titleGeneration"]["status"], "interrupted")
        self.assertEqual(recovered["titleGeneration"]["error"]["code"], "cover_title_generation_interrupted")

    def test_stale_empty_cover_state_cannot_erase_completed_cover_title_prompt(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_blank_script(account["id"], "封面标题")
            store.start_cover_title_generation(script["id"], "cover-title-job")
            store.complete_cover_title_generation(script["id"], "cover-title-job", {
                "mainTitle": "1亿 Token 免费送",
                "subtitle": "GLM 智谱直接被薅秃",
            })

            saved = store.save_cover_state(script["id"], {
                "prompt": "\n",
                "ratio": "both",
                "uploadedImages": [],
                "results": [],
                "pendingJobs": [],
                "generatedReference": "",
                "activeImageId": "",
            })

        self.assertIn("主标题：“1亿 Token 免费送”", saved["prompt"])

    def test_restart_marks_processing_link_scripts_retryable_and_lists_ready_media_tasks(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            processing = store.create_link_script(account["id"], "task-processing", "分享链接")
            ready = store.create_link_script(account["id"], "task-ready", "分享链接")
            store.mark_link_script(ready["id"], "ready", "已完成")

            interrupted = store.interrupt_processing_link_scripts()
            restored = store
            self.assertEqual(interrupted, [processing["id"]])
            self.assertEqual(restored.get_script(processing["id"])["processingStatus"], "failed")
            self.assertEqual(restored.list_ready_link_task_ids(), ["task-ready"])
    def test_workflow_status_defaults_for_new_and_legacy_scripts(self):
        """Scripts without an operator-confirmed status must remain pending."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            created = store.create_blank_script(account["id"], "新脚本")
            script_path = root / "workspace" / "scripts" / f"{created['id']}.json"
            legacy = json.loads(script_path.read_text(encoding="utf-8"))
            legacy.pop("workflowStatus")
            script_path.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")

            restored = WorkspaceStore(root / "workspace", root / "downloads").list_scripts(account["id"])
            persisted = json.loads(script_path.read_text(encoding="utf-8"))

        self.assertEqual(created["workflowStatus"], "pending")
        self.assertEqual(restored[0]["workflowStatus"], "pending")
        self.assertEqual(persisted["workflowStatus"], "pending")

    def test_workflow_status_update_persists_and_rejects_invalid_values(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_blank_script(account["id"], "待发布脚本")

            saved = store.update_workflow_status(script["id"], "ready_to_publish")
            restored = WorkspaceStore(root / "workspace", root / "downloads").get_script(script["id"])

            with self.assertRaisesRegex(ValueError, "运营状态无效"):
                store.update_workflow_status(script["id"], "completed")

        self.assertEqual(saved["workflowStatus"], "ready_to_publish")
        self.assertEqual(restored["workflowStatus"], "ready_to_publish")

    def test_account_rewrite_prompt_persists_per_account_and_defaults_when_unset(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            first = store.create_account("账号一", "both")
            second = store.create_account("账号二", "both")

            self.assertEqual(
                store.get_account_rewrite_prompt(first["id"]),
                "请根据原脚本文案，生成一份主题相同、表达方式不同的视频仿写脚本。",
            )
            store.save_account_rewrite_prompt(first["id"], "第一行提示词\n第二行提示词")
            store.save_account_rewrite_prompt(second["id"], "账号二提示词")
            restored = WorkspaceStore(root / "workspace", root / "downloads")

            self.assertEqual(restored.get_account_rewrite_prompt(first["id"]), "第一行提示词\n第二行提示词")
            self.assertEqual(restored.get_account_rewrite_prompt(second["id"]), "账号二提示词")

    def test_legacy_rewrite_prompt_migrates_into_independent_templates(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            workspace.mkdir()
            (workspace / "accounts.json").write_text(json.dumps([{
                "id": "legacy-account",
                "name": "旧账号",
                "platform": "both",
                "rewriteSystemPrompt": "旧账号的原始提示词",
            }], ensure_ascii=False), encoding="utf-8")
            store = WorkspaceStore(workspace, root / "downloads")

            config = store.get_account_rewrite_prompt_config("legacy-account")
            stored = next(
                account for account in json.loads((workspace / "accounts.json").read_text(encoding="utf-8"))
                if account["id"] == "legacy-account"
            )

        self.assertEqual(config["selectedTemplateId"], "general")
        self.assertEqual(config["systemPrompt"], "旧账号的原始提示词")
        self.assertEqual([item["id"] for item in config["templates"]], ["general", "retention", "story"])
        self.assertEqual([item["name"] for item in config["templates"]], ["通用仿写", "高留存口播", "故事化表达"])
        self.assertEqual(config["templates"][0]["systemPrompt"], "旧账号的原始提示词")
        self.assertIn("开场用最能让目标受众停留的钩子", config["templates"][1]["systemPrompt"])
        self.assertIn("以具体场景或冲突开场", config["templates"][2]["systemPrompt"])
        self.assertEqual(stored["rewriteSystemPrompt"], "旧账号的原始提示词")

    def test_rewrite_prompt_templates_save_independently_and_sync_the_active_prompt(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")

            saved = store.save_account_rewrite_prompt_config(account["id"], "高留存的自定义提示词", "retention")
            restored = WorkspaceStore(root / "workspace", root / "downloads").get_account_rewrite_prompt_config(account["id"])

            with self.assertRaisesRegex(ValueError, "仿写模板无效"):
                store.save_account_rewrite_prompt_config(account["id"], "无效模板", "other")

        self.assertEqual(saved["selectedTemplateId"], "retention")
        self.assertEqual(saved["systemPrompt"], "高留存的自定义提示词")
        self.assertEqual(restored["selectedTemplateId"], "retention")
        self.assertEqual(restored["systemPrompt"], "高留存的自定义提示词")
        self.assertEqual(restored["templates"][1]["systemPrompt"], "高留存的自定义提示词")
        self.assertEqual(restored["templates"][0]["systemPrompt"], "请根据原脚本文案，生成一份主题相同、表达方式不同的视频仿写脚本。")

    def test_script_list_orders_by_creation_time_and_ignores_edits(self):
        """Editing an older script must not reshuffle the creation-time order."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            earlier = store.create_blank_script(account["id"], "先创建")
            later = store.create_blank_script(account["id"], "后创建")

            # Touch the earlier script so its updatedAt becomes the newest.
            store.save_blank_content(earlier["id"], "修改内容")
            scripts = store.list_scripts(account["id"])

        self.assertEqual(scripts[0]["id"], later["id"], "newest created script stays first after editing an older one")
        self.assertEqual(scripts[1]["id"], earlier["id"], "the edited older script keeps its creation position")

    def test_move_script_changes_its_account_without_losing_link_task_data(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            source = store.create_account("来源账号", "both")
            target = store.create_account("目标账号", "both")
            script = store.create_link_script(source["id"], "linked-task-1", "分享链接")
            store.mark_link_script(script["id"], "ready", "已完成")

            moved = store.move_script(script["id"], target["id"])

            self.assertEqual(moved["accountId"], target["id"])
            self.assertEqual(moved["taskId"], "linked-task-1")
            self.assertEqual(moved["shareText"], "分享链接")
            self.assertEqual(store.list_scripts(source["id"]), [])
            self.assertEqual([item["id"] for item in store.list_scripts(target["id"])], [script["id"]])

    def test_move_script_rejects_the_current_or_a_missing_account(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_blank_script(account["id"], "脚本")

            with self.assertRaisesRegex(ValueError, "已归属"):
                store.move_script(script["id"], account["id"])
            with self.assertRaisesRegex(ValueError, "账号不存在"):
                store.move_script(script["id"], "missing-account")

            self.assertEqual(store.get_script(script["id"])["accountId"], account["id"])

    def test_publish_assets_are_isolated_per_script_and_reject_escaping_paths(self):
        """Removing script-prefix validation could publish another script's or an arbitrary file."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            first = store.create_blank_script(account["id"], "第一条")
            second = store.create_blank_script(account["id"], "第二条")
            assets = {
                "video": {
                    "name": "first.mp4",
                    "path": f"scripts/{first['id']}/publish-assets/video.mp4",
                },
                "covers": {
                    "3:4": {
                        "name": "portrait.png",
                        "path": f"scripts/{first['id']}/publish-assets/cover-3x4.png",
                    }
                },
            }

            saved = store.save_publish_assets(first["id"], assets)

            self.assertEqual(store.get_publish_assets(first["id"]), saved)
            self.assertEqual(store.get_publish_assets(second["id"]), {"video": None, "covers": {}})
            with self.assertRaisesRegex(ValueError, "发布素材路径无效"):
                store.save_publish_assets(first["id"], {
                    "video": {"name": "secret.mp4", "path": "../secret.mp4"},
                    "covers": {},
                })
            with self.assertRaisesRegex(ValueError, "发布素材路径无效"):
                store.save_publish_assets(first["id"], {
                    "video": {
                        "name": "other.mp4",
                        "path": f"scripts/{second['id']}/publish-assets/video.mp4",
                    },
                    "covers": {},
                })

    def test_publish_platform_and_saved_draft_are_validated_for_the_script_account(self):
        """Skipping account/platform and draft checks could fill the wrong platform profile."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("抖音账号", "douyin")
            script = store.create_blank_script(account["id"], "发布稿")
            store.save_title_candidates(script["id"], {
                "douyin": [{
                    "id": f"d-{index}",
                    "title": f"抖音标题 {index}",
                    "description": "抖音描述",
                    "topics": ["家居"],
                } for index in range(3)],
                "channels": [{
                    "id": f"c-{index}",
                    "shortTitle": f"短标题 {index}",
                    "description": "视频号描述",
                    "topics": ["生活"],
                } for index in range(3)],
            })

            validated = store.validate_publish_platform(account["id"], "douyin")
            draft = store.get_publish_draft(script["id"], "douyin")

            self.assertEqual(validated["id"], account["id"])
            self.assertEqual(draft["title"], "抖音标题 0")
            self.assertEqual(store.validate_publish_platform(account["id"], "channels")["id"], account["id"])
            with self.assertRaisesRegex(ValueError, "发布平台无效"):
                store.validate_publish_platform(account["id"], "kuaishou")

    def test_migration_creates_the_unclassified_account_exactly_once(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            task_dir = root / "downloads" / "历史视频_123"
            task_dir.mkdir(parents=True)
            (task_dir / "task.json").write_text(json.dumps({"taskId": "task-123"}), encoding="utf-8")
            (task_dir / "video.json").write_text(json.dumps({"desc": "历史视频"}, ensure_ascii=False), encoding="utf-8")
            store = WorkspaceStore(root / "workspace", root / "downloads")

            first = store.list_accounts()
            second = store.list_accounts()
            unclassified = first[0]

            self.assertEqual(len(second), 1)
            self.assertFalse(unclassified["isSystem"])
            # An orphan download directory is no longer turned into a script: reference
            # videos live in 拆解记录 now, and those are only created from the 拆解视频 page.
            self.assertEqual(store.list_scripts(unclassified["id"]), [])

    def test_deleting_link_script_prevents_task_migration_from_restoring_it(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            task_dir = root / "downloads" / "video-123"
            task_dir.mkdir(parents=True)
            (task_dir / "task.json").write_text(json.dumps({"taskId": "task-123"}), encoding="utf-8")
            (task_dir / "video.json").write_text(json.dumps({"desc": "已删除视频"}, ensure_ascii=False), encoding="utf-8")
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_link_script(account["id"], "task-123")

            store.delete_script(script["id"])

            self.assertEqual(store.list_scripts(account["id"]), [])

    def test_deleting_user_account_removes_its_scripts_and_cover_templates(self):
        """Account deletion must remove only the selected account's workspace records."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("待删除账号", "both")
            other_account = store.create_account("保留账号", "douyin")
            blank_script = store.create_blank_script(account["id"], "空白脚本")
            link_script = store.create_link_script(account["id"], "task-delete")
            kept_script = store.create_blank_script(other_account["id"], "保留脚本")
            store.create_cover_template(account["id"], {
                "label": "待删除模板",
                "prompt": "简洁构图",
                "accent": "#111",
                "images": [],
            })
            store.create_cover_template(other_account["id"], {
                "label": "保留模板",
                "prompt": "清晰构图",
                "accent": "#222",
                "images": [],
            })

            summary = store.get_account_deletion_summary(account["id"])
            deleted = store.delete_account(account["id"])

            self.assertEqual(summary, {
                "account": {"id": account["id"], "name": "待删除账号"},
                "scriptCount": 2,
                "coverTemplateCount": 1,
                "topicCount": 0,
                "manualTaskCount": 0,
                "inspirationCount": 0,
            })
            self.assertEqual(set(deleted["deletedScriptIds"]), {blank_script["id"], link_script["id"]})
            self.assertEqual(deleted["deletedCoverTemplateCount"], 1)
            self.assertEqual(deleted["deletedTopicCount"], 0)
            self.assertNotIn(account["id"], [item["id"] for item in store.list_accounts()])
            self.assertEqual(store.list_scripts(other_account["id"])[0]["id"], kept_script["id"])
            self.assertEqual(store.list_cover_templates(other_account["id"])[0]["label"], "保留模板")

    def test_default_account_is_normal_and_deletion_survives_restart(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account, = store.list_accounts()
            self.assertEqual(account["name"], "我的工作台")
            self.assertFalse(account["isSystem"])
            store.rename_account(account["id"], "我的创作")
            store.delete_account(account["id"])
            self.assertEqual(store.list_accounts(), [])
            restored = WorkspaceStore(root / "workspace", root / "downloads")
            self.assertEqual(restored.list_accounts(), [])
            created = restored.create_account("重新开始", "both")
            self.assertEqual([a["id"] for a in restored.list_accounts()], [created["id"]])

    def test_legacy_default_migration_preserves_identity_name_and_content(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account, = store.list_accounts()
            script = store.create_blank_script(account["id"], "保留脚本")
            account.update(name="未归类", isSystem=True)
            store._write_json(store._accounts_path, [account])
            restored = WorkspaceStore(root / "workspace", root / "downloads")
            migrated, = restored.list_accounts()
            self.assertEqual(migrated["id"], account["id"])
            self.assertEqual(migrated["name"], "未归类")
            self.assertEqual(migrated["createdAt"], account["createdAt"])
            self.assertFalse(migrated["isSystem"])
            self.assertEqual(restored.list_scripts(account["id"])[0]["id"], script["id"])
            renamed = restored.rename_account(account["id"], "旧工作台的新名字")
            again = WorkspaceStore(root / "workspace", root / "downloads")
            self.assertEqual(again.list_accounts(), [renamed])
            again.delete_account(account["id"])
            self.assertEqual(WorkspaceStore(root / "workspace", root / "downloads").list_accounts(), [])

    def test_existing_accounts_without_default_do_not_get_extra_account(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("已有工作台", "both")
            store._write_json(store._accounts_path, [account])
            self.assertEqual(WorkspaceStore(root / "workspace", root / "downloads").list_accounts(), [account])

    def test_renaming_account_trims_name_preserves_platform_and_persists(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("旧名称", "both")

            renamed = store.rename_account(account["id"], "  新名称  ")
            restored = WorkspaceStore(root / "workspace", root / "downloads").list_accounts()

            self.assertEqual(renamed["name"], "新名称")
            self.assertEqual(renamed["platform"], "both")
            self.assertEqual(next(item for item in restored if item["id"] == account["id"])["name"], "新名称")

    def test_renaming_account_rejects_invalid_names(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("普通账号", "douyin")

            with self.assertRaisesRegex(ValueError, "账号名称不能为空"):
                store.rename_account(account["id"], "   ")
            with self.assertRaisesRegex(ValueError, "不能超过80"):
                store.rename_account(account["id"], "新" * 81)

    def test_blank_script_saves_content_and_stage_after_restart(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("我的账号", "both")
            script = store.create_blank_script(account["id"], "夏季凉席开场")

            store.save_blank_content(script["id"], "先说一个反常识观点")
            store.update_stage(script["id"], "cover")
            restored = WorkspaceStore(root / "workspace", root / "downloads").get_script(script["id"])

            self.assertEqual(restored["content"], "先说一个反常识观点")
            self.assertEqual(restored["stage"], "cover")

    def test_blank_script_title_can_be_renamed_and_persists_after_restart(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_blank_script(account["id"], "旧标题")
            store.rename_blank_script(script["id"], "  新标题  ")
            restored = WorkspaceStore(root / "workspace", root / "downloads").get_script(script["id"])

            self.assertEqual(restored["title"], "新标题")

    def test_link_script_and_blank_title_are_rejected_when_renaming(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            link = store.create_link_script(account["id"], "task-link")
            blank = store.create_blank_script(account["id"], "空白标题")

            with self.assertRaisesRegex(ValueError, "空白脚本"):
                store.rename_blank_script(link["id"], "不可修改")
            with self.assertRaisesRegex(ValueError, "标题不能为空"):
                store.rename_blank_script(blank["id"], "   ")

    def test_renamed_blank_script_title_length_is_checked_after_trimming(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            script = store.create_blank_script(account["id"], "旧标题")
            valid_title = "新" * 160

            renamed = store.rename_blank_script(script["id"], f"  {valid_title}  ")

            self.assertEqual(renamed["title"], valid_title)
            with self.assertRaisesRegex(ValueError, "不能超过160"):
                store.rename_blank_script(script["id"], "新" * 161)

    def test_cover_state_persists_across_store_restart(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("我的账号", "both")
            script = store.create_blank_script(account["id"], "封面脚本")
            state = {
                "prompt": "海边日落，人物剪影",
                "ratio": "both",
                "uploadedImages": [{"id": "u1", "name": "参考图.png", "url": "/api/files/covers-refs/u1/参考图.png"}],
                "results": [
                    {"aspect": "3:4", "imageUrl": "/api/files/covers/3x4.png", "status": "success", "message": ""},
                ],
                "pendingJobs": [],
                "generatedReference": "",
                "activeImageId": "u1",
            }

            store.save_cover_state(script["id"], state)
            restored = WorkspaceStore(root / "workspace", root / "downloads").get_cover_state(script["id"])

            self.assertEqual(restored["prompt"], "海边日落，人物剪影")
            self.assertEqual(restored["results"][0]["imageUrl"], "/api/files/covers/3x4.png")
            self.assertEqual(restored["activeImageId"], "u1")

    def test_cover_state_requires_existing_script(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            with self.assertRaisesRegex(ValueError, "脚本不存在"):
                store.get_cover_state("missing-script")
            with self.assertRaisesRegex(ValueError, "脚本不存在"):
                store.save_cover_state("missing-script", {})

    def test_cover_templates_persist_per_account_across_store_restart(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            first_account = store.create_account("账号一", "both")
            second_account = store.create_account("账号二", "both")
            created = store.create_cover_template(first_account["id"], {
                "label": "夏日冰饮",
                "prompt": "人物手持冰饮，暖色调特写。",
                "accent": "linear-gradient(140deg, #bcd3d9, #7d9aa4 58%, #44545c)",
                "images": [{"id": "legacy-ref-1", "name": "冰饮.png", "url": "/api/files/covers-refs/ref-1/0.png"}],
                "legacyId": "custom-1",
            })

            self.assertEqual(store.list_cover_templates(second_account["id"]), [])
            self.assertEqual(store.list_cover_templates(first_account["id"])[0]["id"], created["id"])
            self.assertEqual(
                store.create_cover_template(first_account["id"], {
                    "label": "重复导入",
                    "prompt": "不会重复创建。",
                    "accent": "#000",
                    "images": [],
                    "legacyId": "custom-1",
                })["id"],
                created["id"],
            )

            updated = store.update_cover_template(first_account["id"], created["id"], {
                "label": "夏日冰饮升级版",
                "prompt": "人物手持冰饮，柔和自然光。",
                "accent": "#123456",
                "images": [],
            })
            restarted = WorkspaceStore(root / "workspace", root / "downloads")

            self.assertEqual(restarted.list_cover_templates(first_account["id"]), [updated])
            restarted.delete_cover_template(first_account["id"], created["id"])
            self.assertEqual(restarted.list_cover_templates(first_account["id"]), [])

    def test_stage_gates_retire_split_and_require_a_reference_for_write(self):
        """拆片已经移出脚本流程，编写只接受带原视频来源的脚本。"""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("我的账号", "douyin")
            blank_script = store.create_blank_script(account["id"], "空白稿")
            link_script = store.create_link_script(account["id"], "task-ready")

            with self.assertRaisesRegex(ValueError, "拆片已经移到"):
                store.update_stage(blank_script["id"], "split")
            with self.assertRaisesRegex(ValueError, "还没有可用的原视频文案"):
                store.update_stage(blank_script["id"], "write")

            store.mark_link_script(link_script["id"], "ready")
            persisted = store.update_stage(link_script["id"], "write")

            # 从拆解视频加入选题得到的脚本也带着可用的原视频文案。
            topic = store.create_topic(account["id"], {"title": "来自拆解的选题"})
            record = store.create_breakdown(account["id"], "task-breakdown")
            store.link_breakdown_topic(record["id"], topic["id"])
            topic_script = store.create_script_from_topic(topic["id"])["script"]
            from_topic = store.update_stage(topic_script["id"], "write")

        self.assertEqual(persisted["stage"], "write")
        self.assertEqual(from_topic["stage"], "write")

    def test_link_script_defaults_to_split_stage_and_rejects_edit(self):
        """Link scripts no longer have an edit stage; they start on split instead."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            link = store.create_link_script(account["id"], "task-link")
            blank = store.create_blank_script(account["id"], "空白稿")

            self.assertEqual(link["stage"], "split")
            self.assertEqual(blank["stage"], "edit")
            with self.assertRaisesRegex(ValueError, "编辑阶段"):
                store.update_stage(link["id"], "edit")
            self.assertEqual(store.get_script(link["id"])["stage"], "split")

    def test_legacy_link_scripts_migrate_into_breakdowns_and_leave_the_script_list(self):
        """拆解记录替换链接脚本后，旧脚本不再出现在脚本列表里，但数据保留在磁盘上。"""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "both")
            link = store.create_link_script(account["id"], "task-legacy", "https://v.douyin.com/x")
            script_path = root / "workspace" / "scripts" / f"{link['id']}.json"
            legacy = json.loads(script_path.read_text(encoding="utf-8"))
            legacy["title"] = "历史爆款视频"
            script_path.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")

            restarted = WorkspaceStore(root / "workspace", root / "downloads")
            scripts = restarted.list_scripts(account["id"])
            breakdowns = restarted.list_breakdowns(account["id"])["items"]
            # The conversion is idempotent: a second read must not duplicate the record.
            again = WorkspaceStore(root / "workspace", root / "downloads").list_breakdowns(account["id"])["items"]
            archived = json.loads(script_path.read_text(encoding="utf-8"))

        self.assertEqual(scripts, [])
        self.assertEqual(len(breakdowns), 1)
        self.assertEqual(len(again), 1)
        self.assertEqual(breakdowns[0]["taskId"], "task-legacy")
        self.assertEqual(breakdowns[0]["title"], "历史爆款视频")
        self.assertEqual(breakdowns[0]["shareText"], "https://v.douyin.com/x")
        self.assertTrue(archived["retiredAsBreakdown"])

    def test_rejects_blank_name_title_and_invalid_platform_or_stage(self):
        with TemporaryDirectory() as temp_dir:
            store = WorkspaceStore(Path(temp_dir) / "workspace", Path(temp_dir) / "downloads")
            with self.assertRaisesRegex(ValueError, "账号名称不能为空"):
                store.create_account("  ", "douyin")
            with self.assertRaisesRegex(ValueError, "账号平台无效"):
                store.create_account("账号", "kuaishou")


class AccountPositioningStoreTest(unittest.TestCase):
    """项目设置的账号定位：复用既有档案、按账号隔离、超长不截断。"""

    def test_positioning_is_saved_per_account_and_blanks_keep_the_placeholder(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            first = store.create_account("账号一", "douyin")
            second = store.create_account("账号二", "channels")

            store.save_account_positioning(first["id"], "卖课程", "新手运营")

            self.assertEqual(store.read_account_positioning(first["id"]), {
                "businessPositioning": "卖课程",
                "targetAudience": "新手运营",
            })
            # 另一个账号不受影响，仍是首次读取时写入的占位档案。
            self.assertTrue(
                store.read_account_positioning(second["id"])["businessPositioning"].startswith("【待完善】")
            )

            # 留空表示回到未完善，而不是保存空字符串。
            store.save_account_positioning(first["id"], "   ", "")
            self.assertTrue(
                store.read_account_positioning(first["id"])["businessPositioning"].startswith("【待完善】")
            )
            self.assertTrue(
                store.read_account_positioning(first["id"])["targetAudience"].startswith("【待完善】")
            )
            # 重新打开工作区后结论不变。
            reloaded = WorkspaceStore(root / "workspace", root / "downloads")
            self.assertTrue(
                reloaded.read_account_positioning(second["id"])["targetAudience"].startswith("【待完善】")
            )

    def test_positioning_rejects_unknown_accounts_and_overlong_text(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "douyin")

            with self.assertRaisesRegex(ValueError, "账号不存在"):
                store.read_account_positioning("missing-account")
            with self.assertRaisesRegex(ValueError, "账号不存在"):
                store.save_account_positioning("missing-account", "卖课", "新手")
            with self.assertRaisesRegex(ValueError, "商业定位不能超过2000个字符"):
                store.save_account_positioning(account["id"], "定" * 2001, "新手")
            with self.assertRaisesRegex(ValueError, "面向人群不能超过2000个字符"):
                store.save_account_positioning(account["id"], "卖课", "人" * 2001)

            # 报错的那次没有留下半截内容。
            self.assertTrue(
                store.read_account_positioning(account["id"])["businessPositioning"].startswith("【待完善】")
            )


class MemoryMarkdownStoreTest(unittest.TestCase):
    def test_append_writes_markdown_and_read_returns_it(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "douyin")

            preferences = store.append_writing_memory(account["id"], "content", "开头先讲具体场景")
            files = list((root / "workspace" / "memories").rglob("*.md"))
            file_text = files[0].read_text(encoding="utf-8") if files else ""
            memory = store.read_account_memory(account["id"])

        self.assertEqual(len(files), 1)
        self.assertIn("开头先讲具体场景", file_text)
        self.assertEqual([item["text"] for item in preferences], ["开头先讲具体场景"])
        self.assertEqual([item["text"] for item in memory["content"]["preferences"]], ["开头先讲具体场景"])
        self.assertEqual([item["text"] for item in memory["structure"]["preferences"]], ["开头先讲具体场景"])
        self.assertEqual(memory["content"]["memoryError"], "")

    def test_same_content_is_not_stored_twice(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "douyin")

            store.append_writing_memory(account["id"], "content", "少用专业词")
            preferences = store.append_writing_memory(account["id"], "content", "少用专业词")
            files = list((root / "workspace" / "memories").rglob("*.md"))

        self.assertEqual(len(files), 1)
        self.assertEqual(len(preferences), 1)

    def test_legacy_json_preferences_are_migrated_once_with_backup(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            store = WorkspaceStore(workspace, root / "downloads")
            owner = store.create_account("账号", "douyin")
            other = store.create_account("另一个账号", "douyin")
            account_id = owner["id"]
            (workspace / "account-memory.json").write_text(json.dumps({
                account_id: {
                    "structure": {
                        "prompt": "我的结构提示词",
                        "antiSimilarity": False,
                        "promptHistory": [{"text": "我的结构提示词", "createdAt": "2026-09-01T00:00:00+00:00"}],
                        "preferences": [{"text": "历史偏好", "createdAt": "2026-09-01T00:00:00+00:00"}],
                    }
                }
            }, ensure_ascii=False), encoding="utf-8")

            first = store.read_account_memory(account_id)
            first_items = store.list_memories(account_id)["items"]
            backup_path = workspace / "account-memory.migrated-backup.json"
            backup_bytes = backup_path.read_bytes()
            backup = json.loads(backup_bytes)
            # 旧正文只保留为停用的参考文案；改旧 JSON 不应重新导入或启用它。
            legacy = json.loads((workspace / "account-memory.json").read_text(encoding="utf-8"))
            legacy[account_id]["structure"]["preferences"].append({"text": "迁移后写进旧文件的内容"})
            (workspace / "account-memory.json").write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
            restored = WorkspaceStore(workspace, root / "downloads")
            second = restored.read_account_memory(account_id)
            second_items = restored.list_memories(account_id)["items"]
            other_items = restored.list_memories(other["id"])["items"]
            other_memory = restored.read_account_memory(other["id"])
            files = list((workspace / "memories").rglob("*.md"))
            self.assertEqual(backup_path.read_bytes(), backup_bytes)

        self.assertEqual(first["structure"]["preferences"], [])
        self.assertEqual(first["structure"]["prompt"], "我的结构提示词")
        self.assertFalse(first["structure"]["antiSimilarity"])
        self.assertEqual(backup[account_id]["structure"]["preferences"][0]["text"], "历史偏好")
        self.assertEqual(len(files), 1)
        self.assertEqual(len(first_items), 1)
        item = first_items[0]
        self.assertEqual(item["accountId"], account_id)
        self.assertEqual(item["content"], "历史偏好")
        self.assertEqual(item["category"], "reference_copy")
        self.assertEqual(item["source"], "migrated")
        self.assertEqual(item["scope"], "content")
        self.assertEqual(item["createdAt"], "2026-09-01T00:00:00+00:00")
        self.assertFalse(item["enabled"])
        self.assertEqual(second_items, first_items)
        self.assertEqual(second, first)
        self.assertEqual(other_items, [])
        self.assertEqual(other_memory["structure"]["preferences"], [])
        self.assertNotEqual(other_memory["structure"]["prompt"], "我的结构提示词")

    def test_memory_selections_are_stored_per_script(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            account = store.create_account("账号", "douyin")
            first = store.create_blank_script(account["id"], "甲")
            second = store.create_blank_script(account["id"], "乙")

            saved = store.save_memory_selections(first["id"], ["exp-1", "exp-1", " exp-2 "])
            untouched = store.get_memory_selections(second["id"])

        self.assertEqual(saved, {"experienceIds": ["exp-1", "exp-2"], "referenceCopyIds": []})
        self.assertEqual(untouched, {"experienceIds": [], "referenceCopyIds": []})

    def test_memory_crud_is_scoped_to_the_account(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            store = WorkspaceStore(root / "workspace", root / "downloads")
            owner = store.create_account("账号", "douyin")
            other = store.create_account("另一个", "douyin")

            created = store.create_memory(owner["id"], {
                "title": "我的经历", "category": "experience",
                "content": "我做过一期效率工具的视频。",
            })
            owner_view = store.list_memories(owner["id"])
            other_view = store.list_memories(other["id"])
            store.set_memory_enabled(owner["id"], created["id"], False)
            after = store.list_memories(owner["id"])

        self.assertEqual(owner_view["counts"], {"total": 1, "enabled": 1})
        self.assertEqual(other_view["counts"], {"total": 0, "enabled": 0})
        self.assertEqual(created["category"], "experience")
        self.assertEqual(after["counts"]["enabled"], 0)
