"""Markdown 记忆库：解析、增改、读取、目录切换与迁移。"""
from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from app.memory_store import (
    CONTENT_HEADING,
    MemoryLibrary,
    MemoryStoreError,
    format_memory_file,
    parse_memory_file,
    safe_segment,
)


def build_library(root: Path) -> MemoryLibrary:
    return MemoryLibrary(root, root / "memory-config.json")


class MemoryFileFormatTest(unittest.TestCase):
    def test_round_trip_keeps_metadata_and_sections(self) -> None:
        memory = {
            "id": "abc123def456",
            "accountId": "acc-1",
            "title": "开头先讲具体场景",
            "category": "preference",
            "scope": "content",
            "enabled": True,
            "source": "manual",
            "createdAt": "2026-09-23T10:00:00+00:00",
            "updatedAt": "2026-09-23T10:00:00+00:00",
            "content": "用具体的使用场景开场，再引出观点。",
            "evidence": "来自第 3 次回传。",
        }
        parsed = parse_memory_file(format_memory_file(memory))

        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["id"], "abc123def456")
        self.assertEqual(parsed["accountId"], "acc-1")
        self.assertEqual(parsed["title"], "开头先讲具体场景")
        self.assertEqual(parsed["scope"], "content")
        self.assertTrue(parsed["enabled"])
        self.assertEqual(parsed["content"], "用具体的使用场景开场，再引出观点。")
        self.assertEqual(parsed["evidence"], "来自第 3 次回传。")

    def test_plain_note_is_not_treated_as_memory(self) -> None:
        self.assertIsNone(parse_memory_file("# 我的笔记\n\n今天看到一条不错的选题。"))
        self.assertIsNone(parse_memory_file("---\ntitle: 别的工具的笔记\n---\n\n正文"))

    def test_invalid_metadata_reports_reason(self) -> None:
        broken = "---\nmemoryFormat: 二\nid: 1\n---\n\n## 记忆内容\n\n正文"
        with self.assertRaises(MemoryStoreError) as captured:
            parse_memory_file(broken)
        self.assertEqual(captured.exception.code, "memory_format_invalid")

        missing_id = "---\nmemoryFormat: 1\naccountId: acc-1\n---\n\n## 记忆内容\n\n正文"
        with self.assertRaises(MemoryStoreError) as captured:
            parse_memory_file(missing_id)
        self.assertEqual(captured.exception.code, "memory_id_missing")

    def test_content_heading_alone_marks_file_as_intended_memory(self) -> None:
        with self.assertRaises(MemoryStoreError) as captured:
            parse_memory_file(f"{CONTENT_HEADING}\n\n手写记忆但没有元信息")
        self.assertEqual(captured.exception.code, "memory_metadata_missing")

    def test_safe_segment_strips_path_characters(self) -> None:
        self.assertEqual(safe_segment("acc/1:2", fallback="account"), "acc-1-2")
        self.assertEqual(safe_segment("   ", fallback="account"), "account")


class MemoryLibraryTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        self.library = build_library(self.root)

    def test_create_writes_one_markdown_file_per_memory(self) -> None:
        first = self.library.create_memory("acc-1", title="标题一", content="正文一")
        second = self.library.create_memory("acc-1", title="标题二", content="正文二")

        files = sorted((self.root / "memories").rglob("*.md"))
        self.assertEqual(len(files), 2)
        self.assertIn("标题一", files[0].name)
        self.assertNotEqual(first["id"], second["id"])

        view = self.library.list_memories("acc-1")
        self.assertEqual(view["counts"], {"total": 2, "enabled": 2})
        self.assertEqual({item["title"] for item in view["items"]}, {"标题一", "标题二"})

    def test_memories_are_isolated_by_account(self) -> None:
        self.library.create_memory("acc-1", title="甲", content="正文")
        self.library.create_memory("acc-2", title="乙", content="正文")

        self.assertEqual([item["title"] for item in self.library.list_memories("acc-1")["items"]], ["甲"])
        self.assertEqual([item["title"] for item in self.library.list_memories("acc-2")["items"]], ["乙"])

    def test_disabled_memory_is_not_used_for_writing(self) -> None:
        memory = self.library.create_memory("acc-1", title="停用我", content="不要用这句")
        self.library.create_memory("acc-1", title="保留我", content="用这句")

        entries = self.library.read_entries("acc-1", scope="content")
        self.assertEqual({item["title"] for item in entries}, {"停用我", "保留我"})

        self.library.set_enabled("acc-1", memory["id"], False)
        entries = self.library.read_entries("acc-1", scope="content")
        self.assertEqual([item["title"] for item in entries], ["保留我"])
        view = self.library.list_memories("acc-1")
        self.assertEqual(view["counts"]["enabled"], 1)
        disabled = next(item for item in view["items"] if item["id"] == memory["id"])
        self.assertFalse(disabled["enabled"])

    def test_legacy_preferences_ignore_scope_but_keep_enabled_and_account(self) -> None:
        from unittest.mock import patch
        items = [dict(id=str(i), title=str(i), content=str(i), scope=scope,
                      category="preference", enabled=True, evidence="", createdAt="", updatedAt="", path="", source="manual")
                 for i, scope in enumerate(("structure", "content", "both"))]
        items.append(dict(items[0], id="disabled", enabled=False))
        items.append(dict(items[0], id="reference", category="reference_copy"))
        with patch.object(self.library, "_account_memories", return_value=items) as read:
            result = self.library.read_entries("acc-1", scope="content")
            self.assertEqual({item["id"] for item in result}, {"0", "1", "2"})
            read.assert_called_once_with("acc-1")

    def test_new_preferences_have_one_scope_and_dedupe_across_old_nodes(self) -> None:
        first = self.library.create_memory("acc-1", content="统一偏好", scope="structure", dedupe=True)
        second = self.library.create_memory("acc-1", content="统一偏好", scope="content", dedupe=True)
        self.assertEqual(first["scope"], "both")
        self.assertEqual(first["id"], second["id"])

    def test_both_scope_is_available_to_structure_and_content(self) -> None:
        self.library.create_memory("acc-1", title="通用", content="通用要求", scope="both")
        self.library.create_memory("acc-1", title="仅结构", content="结构要求", scope="structure")

        structure = {item["title"] for item in self.library.read_entries("acc-1", scope="structure")}
        content = {item["title"] for item in self.library.read_entries("acc-1", scope="content")}

        self.assertEqual(structure, {"通用", "仅结构"})
        self.assertEqual(content, {"通用", "仅结构"})

    def test_experience_is_content_only_and_selected_per_script(self) -> None:
        first = self.library.create_memory(
            "acc-1", title="我的经历", content="我做过一期关于效率工具的视频。", category="experience"
        )
        self.assertEqual(first["scope"], "content")
        self.assertEqual(self.library.read_entries("acc-1", scope="content"), [])

        picked = self.library.read_experiences("acc-1", [first["id"]])
        self.assertEqual([item["title"] for item in picked["items"]], ["我的经历"])

        self.library.set_enabled("acc-1", first["id"], False)
        self.assertEqual(self.library.read_experiences("acc-1", [first["id"]])["disabled"], [first["id"]])
        self.assertEqual(self.library.read_experiences("acc-1", ["missing-id"])["missing"], ["missing-id"])

    def test_moving_or_renaming_a_file_inside_the_directory_keeps_the_memory(self) -> None:
        memory = self.library.create_memory("acc-1", title="可读标题", content="正文")
        path = self.root / "memories" / memory["path"]
        nested = path.parent / "子目录"
        nested.mkdir(parents=True, exist_ok=True)
        moved = nested / "我改过名字.md"
        path.replace(moved)

        entries = self.library.read_entries("acc-1", scope="content")
        self.assertEqual([item["id"] for item in entries], [memory["id"]])

    def test_editing_the_file_externally_is_picked_up(self) -> None:
        memory = self.library.create_memory("acc-1", title="标题", content="旧正文")
        path = self.root / "memories" / memory["path"]
        path.write_text(path.read_text(encoding="utf-8").replace("旧正文", "在 Obsidian 改过的正文"), encoding="utf-8")

        entries = self.library.read_entries("acc-1", scope="content")
        self.assertEqual(entries[0]["text"], "在 Obsidian 改过的正文")

    def test_dedupe_avoids_duplicate_adopted_experience(self) -> None:
        first = self.library.create_memory(
            "acc-1", content="同一句话", source="pending-experience", dedupe=True
        )
        second = self.library.create_memory(
            "acc-1", content="同一句话", source="pending-experience", dedupe=True
        )

        self.assertEqual(first["id"], second["id"])
        self.assertEqual(self.library.list_memories("acc-1")["counts"]["total"], 1)

    def test_invalid_file_is_reported_instead_of_silently_used(self) -> None:
        broken = self.root / "memories" / "acc-1" / "坏文件.md"
        broken.parent.mkdir(parents=True, exist_ok=True)
        broken.write_text("---\nmemoryFormat: 1\naccountId: acc-1\n---\n\n## 记忆内容\n\n正文", encoding="utf-8")

        view = self.library.list_memories("acc-1")
        self.assertEqual(view["items"], [])
        self.assertEqual(len(view["errors"]), 1)
        self.assertIn("ID", view["errors"][0]["reason"])

    def test_long_content_is_rejected_not_truncated(self) -> None:
        with self.assertRaises(MemoryStoreError) as captured:
            self.library.create_memory("acc-1", title="太长", content="字" * 4001)
        self.assertEqual(captured.exception.code, "memory_content_too_long")

    def test_update_keeps_identity_and_can_disable(self) -> None:
        memory = self.library.create_memory("acc-1", title="原标题", content="原正文")
        updated = self.library.update_memory(
            "acc-1", memory["id"], title="新标题", content="新正文", enabled=False
        )

        self.assertEqual(updated["id"], memory["id"])
        self.assertEqual(updated["createdAt"], memory["createdAt"])
        self.assertEqual(updated["title"], "新标题")
        self.assertFalse(updated["enabled"])
        self.assertEqual(self.library.list_memories("acc-1")["counts"]["total"], 1)

    def test_status_view_reports_missing_directory(self) -> None:
        missing = self.root / "not-there"
        with self.assertRaises(MemoryStoreError) as captured:
            self.library.save_settings(str(missing))
        self.assertEqual(captured.exception.code, "memory_directory_invalid")

        view = self.library.settings_view()
        self.assertEqual(view["directory"], str(self.root / "memories"))
        self.assertEqual(view["error"], "")

    def test_switching_directory_copies_memories_and_keeps_source(self) -> None:
        memory = self.library.create_memory("acc-1", title="搬家", content="正文")
        target = self.root / "vault" / "创作记忆"
        target.mkdir(parents=True)

        view = self.library.save_settings(str(target))

        self.assertEqual(Path(view["directory"]).resolve(), target.resolve())
        self.assertEqual(view["migrated"], 1)
        self.assertTrue((target / memory["path"]).is_file())
        self.assertEqual(len(list((self.root / "memories").rglob("*.md"))), 1)
        self.assertEqual(self.library.read_entries("acc-1", scope="content")[0]["text"], "正文")

    def test_conflicting_directory_is_rejected_without_switching(self) -> None:
        memory = self.library.create_memory("acc-1", title="冲突", content="旧正文")
        target = self.root / "vault"
        conflict_path = target / memory["path"]
        conflict_path.parent.mkdir(parents=True, exist_ok=True)
        conflict_path.write_text(
            format_memory_file({**memory, "content": "别的正文", "path": None}), encoding="utf-8"
        )

        with self.assertRaises(MemoryStoreError) as captured:
            self.library.save_settings(str(target))
        self.assertEqual(captured.exception.code, "memory_directory_conflict")
        self.assertEqual(self.library.directory().resolve(), (self.root / "memories").resolve())

    def test_migrate_from_json_is_idempotent(self) -> None:
        payload = {
            "acc-1": {
                "structure": {"preferences": [{"text": "结构偏好", "createdAt": "2026-09-01T00:00:00+00:00"}]},
                "content": {"preferences": [{"text": "内容偏好"}]},
                "prompt": "不要动我",
            }
        }
        first = self.library.migrate_from_json(payload)
        second = self.library.migrate_from_json(payload)

        self.assertEqual(first, {"created": 2, "skipped": 0})
        self.assertEqual(second, {"created": 0, "skipped": 2})
        items = self.library.list_memories("acc-1")["items"]
        self.assertEqual({item["source"] for item in items}, {"migrated"})
        self.assertEqual({item["category"] for item in items}, {"reference_copy"})
        self.assertFalse(any(item["enabled"] for item in items))
        self.assertEqual(self.library.read_entries("acc-1", scope="content"), [])
        structure = next(item for item in items if item["content"] == "结构偏好")
        self.assertEqual(structure["createdAt"], "2026-09-01T00:00:00+00:00")

    def test_scan_ignores_unrelated_notes_in_the_same_directory(self) -> None:
        (self.root / "memories" / "普通笔记.md").parent.mkdir(parents=True, exist_ok=True)
        (self.root / "memories" / "普通笔记.md").write_text("# 我的日常笔记\n\n今天天气不错。", encoding="utf-8")
        self.library.create_memory("acc-1", title="真记忆", content="正文")

        view = self.library.list_memories("acc-1")
        self.assertEqual([item["title"] for item in view["items"]], ["真记忆"])
        self.assertEqual(view["errors"], [])

    def test_config_file_records_directory_and_migration(self) -> None:
        self.library.mark_migrated(source="account-memory.json")
        config = json.loads((self.root / "memory-config.json").read_text(encoding="utf-8"))

        self.assertEqual(config["version"], 1)
        self.assertTrue(config["migratedAt"])
        self.assertEqual(config["migratedFrom"], "account-memory.json")
        self.assertTrue(self.library.migrated_at())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
