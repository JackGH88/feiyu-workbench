from __future__ import annotations

import inspect
import json
import logging
import shutil
import threading
import time
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.publisher import (
    ChannelsPublisher,
    DouyinPublisher,
    PublishAssetsStore,
    PublishTask,
    PublisherError,
    PublisherService,
)


class FakeLocator:
    def __init__(
        self,
        page: "FakePage",
        selector: str,
        position: str = "unscoped",
        shadow_card: str | None = None,
    ) -> None:
        self._page = page
        self._selector = selector
        self._position = position
        self._shadow_card = shadow_card
        self._preview_generation = page.preview_generation

    @property
    def first(self) -> "FakeLocator":
        return FakeLocator(self._page, self._selector, "first", self._shadow_card)

    @property
    def last(self) -> "FakeLocator":
        return FakeLocator(self._page, self._selector, "last", self._shadow_card)

    def nth(self, index: int) -> "FakeLocator":
        return self

    def locator(self, selector: str) -> "FakeLocator":
        return FakeLocator(self._page, f"{self._selector} >> {selector}")

    def get_by_text(self, text: str, *, exact: bool = False) -> "FakeLocator":
        return FakeLocator(self._page, f'{self._selector} >> text="{text}"')

    def all(self) -> list["FakeLocator"]:
        if self._selector == 'text="编辑"':
            if self._page.editor_polls < self._page.editors_ready_after_polls:
                return []
            cards = sorted(
                (self._page.cover_slots | self._page.shadow_cover_slots) - self._page.omit_edit_cards,
                key=lambda card: (card != "个人主页卡片", card),
            )
            if self._page.only_one_edit:
                cards = cards[:1]
            return [
                FakeLocator(self._page, self._selector, shadow_card=card)
                for card in [*cards, *self._page.unrelated_edit_cards]
            ]
        if self._selector.startswith('text="') and self._selector.endswith('"'):
            text = self._selector[6:-1]
            if (
                text in self._page.cover_slots | self._page.shadow_cover_slots
                or (self._page.cover_detection_error and text in self._page.shadow_aspects)
            ):
                return [FakeLocator(self._page, self._selector, shadow_card=text)]
        return [self] if self.count() else []

    def count(self) -> int:
        if (
            self._page.material_prompt_visible
            and self._selector in ChannelsPublisher.cover_dialog_selectors
        ):
            return 0
        if "selectArea" in self._selector and ":visible" in self._selector:
            return 1
        return int(self._selector in self._page.visible_selectors)

    def get_attribute(self, name: str) -> None:
        return None

    def evaluate(self, expression: str, arg: object = None) -> object:
        if self._page.cover_detection_error:
            raise RuntimeError("cover card detection failed")
        if isinstance(arg, dict) and isinstance(arg.get("card"), str):
            if (
                self._selector == 'text="编辑"'
                and (self._page.isolated_shadow_edits or self._shadow_card in self._page.isolated_edit_cards)
            ):
                return False
            return self._shadow_card == arg["card"] and arg.get("aspect") == self._page.shadow_aspects.get(self._shadow_card)
        if "getBoundingClientRect" in expression and self._shadow_card is not None:
            if self._page.raise_on_label_measurement and self._selector != 'text="编辑"':
                raise RuntimeError("shadow component re-rendered")
            if self._shadow_card == "无关编辑":
                if self._page.near_share_unrelated:
                    return {"x": 500.0, "y": 250.0}
                return {"x": 200.0, "y": 500.0}
            if self._shadow_card == "无关编辑A":
                return {"x": 450.0, "y": 120.0}
            if self._shadow_card == "无关编辑B":
                return {"x": 550.0, "y": 120.0}
            x = {"个人主页卡片": 200.0, "分享卡片": 500.0}[self._shadow_card]
            y = 120.0 if self._selector == 'text="编辑"' else 200.0
            if self._selector == 'text="编辑"' and self._page.editors_far_from_labels:
                y = 520.0
            if (
                self._selector == 'text="编辑"'
                and self._shadow_card == "分享卡片"
                and self._page.distant_share_edit
            ):
                y = 50.0
            if self._selector == 'text="编辑"':
                x += 10.0
            return {"x": x, "y": y}
        return True

    def is_visible(self) -> bool:
        return self._selector in self._page.visible_selectors or self._shadow_card is not None

    def set_input_files(self, path: str, timeout: float | None = None) -> None:
        self._page.operations.append(("upload", self._selector, path))

    def fill(self, value: str) -> None:
        if self._selector in self._page.duplicate_selectors and self._position == "unscoped":
            raise RuntimeError("strict mode violation: multiple matching fields")
        if any(fragment in self._selector for fragment in self._page.hidden_field_fragments) and ":visible" not in self._selector:
            raise RuntimeError("first matching field is hidden")
        self._page.operations.append(("fill", self._selector, value))

    def click(self, timeout: float | None = None, force: bool = False) -> None:
        if self._selector.endswith(('text="确认"', 'text="确定"', 'text="完成"')) and not self._page.confirmation_available:
            raise RuntimeError("confirmation not available")
        if (
            self._page.rerender_previews_after_dialog_close
            and "cover" in self._selector
            and self._preview_generation < self._page.preview_generation
        ):
            raise RuntimeError("cover preview was detached after rerender")
        if force:
            self._page.forced_clicks.append(self._selector)
        if self._selector == 'text="使用素材"' and self._page.material_prompt_visible:
            self._page.material_prompt_visible = False
        self._page.operations.append(("click", self._selector, self._shadow_card or ""))

    def wait_for(self, **kwargs: object) -> None:
        state = str(kwargs.get("state", ""))
        if self._selector in {'text="使用此素材作为封面?"', 'text="使用素材"'}:
            if state == "visible" and self._page.material_prompt_text_unavailable:
                raise RuntimeError("material prompt is outside the locator tree")
            if state == "visible" and not self._page.material_prompt_visible:
                raise RuntimeError("material prompt is absent")
            if state == "hidden" and self._page.material_prompt_visible:
                raise RuntimeError("material prompt is still visible")
        if (self._selector, str(kwargs.get("state", ""))) in self._page.wait_failures:
            raise RuntimeError("locator did not reach expected state")
        if (
            self._page.generic_dialog_requires_last
            and self._selector in ChannelsPublisher.cover_dialog_selectors[1:]
            and str(kwargs.get("state", "")) == "visible"
            and self._position != "last"
        ):
            raise RuntimeError("older dialog selected")
        if (
            self._page.rerender_previews_after_dialog_close
            and state == "hidden"
            and "dialog" in self._selector
        ):
            self._page.preview_generation += 1
        if (
            self._page.post_cover_material_prompt
            and state == "hidden"
            and "dialog" in self._selector
        ):
            self._page.material_prompt_visible = True
        self._page.operations.append(("wait-for", self._selector, str(kwargs.get("state", ""))))


class FakeMouse:
    def __init__(self, page: "FakePage") -> None:
        self._page = page

    def click(self, x: float, y: float) -> None:
        if self._page.material_prompt_visible:
            if (
                self._page.allow_material_prompt_coordinate
                and abs(float(x) - 165.0) < 0.1
                and abs(float(y) - 206.0) < 0.1
            ):
                self._page.material_prompt_visible = False
                self._page.mouse_clicks.append((float(x), float(y)))
                self._page.operations.append(("mouse-click", str(float(x)), str(float(y))))
                return
            raise RuntimeError("material prompt intercepts the card click")
        self._page.mouse_clicks.append((float(x), float(y)))
        self._page.operations.append(("mouse-click", str(float(x)), str(float(y))))


class FakePage:
    def __init__(
        self,
        *,
        url: str = "about:blank",
        visible_selectors: set[str] | None = None,
        cover_slots: set[str] | None = None,
        wait_failures: set[tuple[str, str]] | None = None,
        confirmation_available: bool = True,
        cover_detection_error: bool = False,
        require_isolated_card_control: bool = False,
        generic_dialog_requires_last: bool = False,
        duplicate_selectors: set[str] | None = None,
        hidden_field_fragments: set[str] | None = None,
        shadow_cover_slots: set[str] | None = None,
        isolated_shadow_edits: bool = False,
        unrelated_edit_cards: set[str] | None = None,
        only_one_edit: bool = False,
        isolated_edit_cards: set[str] | None = None,
        omit_edit_cards: set[str] | None = None,
        near_share_unrelated: bool = False,
        distant_share_edit: bool = False,
        raise_on_label_measurement: bool = False,
        editors_ready_after_polls: int = 0,
        editors_far_from_labels: bool = False,
        rerender_previews_after_dialog_close: bool = False,
        post_cover_material_prompt: bool = False,
        material_prompt_text_unavailable: bool = False,
        allow_material_prompt_coordinate: bool = False,
    ) -> None:
        self.preview_generation = 0
        self.url = url
        self.visible_selectors = visible_selectors or set()
        self.cover_slots = cover_slots or set()
        self.wait_failures = wait_failures or set()
        self.confirmation_available = confirmation_available
        self.cover_detection_error = cover_detection_error
        self.require_isolated_card_control = require_isolated_card_control
        self.generic_dialog_requires_last = generic_dialog_requires_last
        self.duplicate_selectors = duplicate_selectors or set()
        self.hidden_field_fragments = hidden_field_fragments or set()
        self.shadow_cover_slots = shadow_cover_slots or set()
        self.shadow_aspects = {"个人主页卡片": "3:4", "分享卡片": "4:3"}
        self.isolated_shadow_edits = isolated_shadow_edits
        self.unrelated_edit_cards = unrelated_edit_cards or set()
        self.only_one_edit = only_one_edit
        self.isolated_edit_cards = isolated_edit_cards or set()
        self.omit_edit_cards = omit_edit_cards or set()
        self.near_share_unrelated = near_share_unrelated
        self.distant_share_edit = distant_share_edit
        self.raise_on_label_measurement = raise_on_label_measurement
        self.editors_ready_after_polls = editors_ready_after_polls
        self.editors_far_from_labels = editors_far_from_labels
        self.rerender_previews_after_dialog_close = rerender_previews_after_dialog_close
        self.post_cover_material_prompt = post_cover_material_prompt
        self.material_prompt_visible = False
        self.material_prompt_text_unavailable = material_prompt_text_unavailable
        self.allow_material_prompt_coordinate = allow_material_prompt_coordinate
        self.editor_polls = 0
        self.operations: list[tuple[str, str, str]] = []
        self.forced_clicks: list[str] = []
        self.mouse_clicks: list[tuple[float, float]] = []
        self.mouse = FakeMouse(self)
        self.closed = False

    def goto(self, url: str) -> None:
        self.url = url

    def locator(self, selector: str) -> FakeLocator:
        return FakeLocator(self, selector)

    def get_by_text(self, text: str, *, exact: bool = False) -> FakeLocator:
        return FakeLocator(self, f'text="{text}"')

    def wait_for_timeout(self, milliseconds: float) -> None:
        self.operations.append(("wait", str(milliseconds), ""))
        self.editor_polls += 1

    def wait_for_function(self, expression: str, **kwargs: object) -> None:
        self.operations.append(("wait-fn", expression[:60], ""))

    def wait_for_selector(self, selector: str, **kwargs: object) -> None:
        self.operations.append(("wait-selector", selector, ""))

    def evaluate(self, expression: str, arg: object = None) -> bool:
        if "[role='dialog']" in expression:
            self.operations.append(("unexpected-prompt-check", "", ""))
            return False
        if isinstance(arg, str) and arg == DouyinPublisher.cover_sync_banner_text:
            self.operations.append(("cover-sync-banner-check", "", ""))
            return False
        if arg is None and "spin" in expression:
            self.operations.append(("cover-processing-check", "", ""))
            return False
        self.operations.append(("evaluate", expression[:60], str(arg)))
        if isinstance(arg, dict) and isinstance(arg.get("card"), str):
            if self.cover_detection_error:
                raise RuntimeError("cover card detection failed")
            if self.require_isolated_card_control and "editor.click()" in expression and "cardLabels" not in expression:
                return False
            return arg["card"] in self.cover_slots
        return True

    def close(self) -> None:
        self.closed = True


class CoverWorkflowLocator(FakeLocator):
    def count(self) -> int:
        if "selectArea" in self._selector:
            return 1
        return super().count()

    def set_input_files(self, path: str, timeout: float | None = None) -> None:
        super().set_input_files(path, timeout)
        if "selectArea" not in self._selector:
            return
        aspect = self._page.active_cover_aspect if ":visible" in self._selector else "4:3"
        self._page.cover_uploads.append((aspect, path))
        if len(self._page.cover_uploads) == 1:
            self._page.known_prompts.append("我知道了")


class CoverWorkflowPage(FakePage):
    """Models prompts and the two independent cover upload panels."""

    def __init__(self) -> None:
        super().__init__()
        self.active_cover_aspect = "4:3"
        self.cover_uploads: list[tuple[str, str]] = []
        self.known_prompts = ["暂不设置"]

    def locator(self, selector: str) -> CoverWorkflowLocator:
        return CoverWorkflowLocator(self, selector)

    def evaluate(self, expression: str, arg: object = None) -> object:
        if "[role='dialog']" in expression:
            self.operations.append(("unexpected-prompt-check", "", ""))
            return False
        if isinstance(arg, str) and arg == DouyinPublisher.cover_sync_banner_text:
            self.operations.append(("cover-sync-banner-check", "", ""))
            return False
        if arg is None and "spin" in expression:
            self.operations.append(("cover-processing-check", "", ""))
            return False
        if isinstance(arg, str) and arg in {"暂不设置", "我知道了"}:
            self.operations.append(("dismiss", arg, ""))
            if self.known_prompts and self.known_prompts[0] == arg:
                self.known_prompts.pop(0)
                return True
            return False
        if isinstance(arg, str) and arg in {"选择封面", "设置竖封面", "设置横封面", "完成"}:
            self.operations.append(("evaluate", expression[:60], arg))
            if arg == "设置竖封面":
                self.active_cover_aspect = "3:4"
            elif arg == "设置横封面":
                self.active_cover_aspect = "4:3"
            return True
        if arg is None and "startsWith('data:')" in expression:
            self.operations.append(("evaluate", expression[:60], ""))
            return []
        return super().evaluate(expression, arg)


class UnexpectedPromptCoverWorkflowPage(CoverWorkflowPage):
    def evaluate(self, expression: str, arg: object = None) -> object:
        if "[role='dialog']" in expression:
            self.operations.append(("unexpected-prompt-check", "", ""))
            return True
        return super().evaluate(expression, arg)


class PromptDuringPreviewCoverWorkflowPage(CoverWorkflowPage):
    def wait_for_function(self, expression: str, **kwargs: object) -> None:
        if "some(i => !before.includes(i.src))" in expression and self.known_prompts:
            raise RuntimeError("preview is blocked by a prompt")
        super().wait_for_function(expression, **kwargs)


class UnexpectedPromptBeforeCoverConfirmPage(CoverWorkflowPage):
    def __init__(self) -> None:
        super().__init__()
        self.block_confirm = False

    def evaluate(self, expression: str, arg: object = None) -> object:
        if "[role='dialog']" in expression:
            self.operations.append(("unexpected-prompt-check", "", ""))
            return self.block_confirm
        return super().evaluate(expression, arg)

    def wait_for_function(self, expression: str, **kwargs: object) -> None:
        super().wait_for_function(expression, **kwargs)
        if "some(i => !before.includes(i.src))" in expression:
            self.block_confirm = True


class CoverEditorWithModalMaskPage(CoverWorkflowPage):
    def evaluate(self, expression: str, arg: object = None) -> object:
        if "[role='dialog']" in expression:
            self.operations.append(("unexpected-prompt-check", "", ""))
            # The visible mask is not a dialog; broad [class*='modal'] matching mistakes it for one.
            return "[class*='modal']" in expression
        return super().evaluate(expression, arg)


class CoverSyncBannerLocator(CoverWorkflowLocator):
    def set_input_files(self, path: str, timeout: float | None = None) -> None:
        super().set_input_files(path, timeout)
        if "selectArea" in self._selector and len(self._page.cover_uploads) == 2:
            self._page.sync_banner_visible = True


class CoverSyncBannerWorkflowPage(CoverWorkflowPage):
    """4:3 封面上传后抖音出现"已优先同步竖封面底图和素材"提示条，
    必须先关闭该提示条并等处理结束，才能点"完成"确认弹窗。"""

    def __init__(self, *, processing_forever: bool = False) -> None:
        super().__init__()
        self.sync_banner_visible = False
        self.sync_banner_dismissals = 0
        self.processing_forever = processing_forever

    def locator(self, selector: str) -> CoverSyncBannerLocator:
        return CoverSyncBannerLocator(self, selector)

    def evaluate(self, expression: str, arg: object = None) -> object:
        if (
            isinstance(arg, str)
            and arg == DouyinPublisher.cover_sync_banner_text
            and "aria-label" in expression
        ):
            # _dismiss_cover_sync_banner：点提示条上的 X 关闭按钮
            self.operations.append(("dismiss-cover-sync-banner", "", ""))
            if self.sync_banner_visible and not self.processing_forever:
                self.sync_banner_visible = False
                self.sync_banner_dismissals += 1
                return True
            return False
        if isinstance(arg, str) and arg == DouyinPublisher.cover_sync_banner_text:
            self.operations.append(("cover-sync-banner-check", "", ""))
            return self.sync_banner_visible
        return super().evaluate(expression, arg)


class FakeClock:
    def __init__(self) -> None:
        self.value = 0.0
        self.on_sleep = None

    def __call__(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += seconds
        if self.on_sleep is not None:
            self.on_sleep(self.value)

    def advance(self, seconds: float) -> None:
        self.value += seconds


class FakeSession:
    def __init__(self, page: FakePage) -> None:
        self.page = page
        self.review_pages: list[FakePage] = []
        self.closed = False

    def new_page(self) -> FakePage:
        page = FakePage()
        self.review_pages.append(page)
        return page

    def close(self) -> None:
        self.closed = True


class RecordingBrowserFactory:
    def __init__(self, pages: list[FakePage] | None = None) -> None:
        self.pages = list(pages or [])
        self.calls: list[tuple[Path, bool]] = []
        self.sessions: list[FakeSession] = []

    def __call__(self, profile_path: Path, *, headless: bool) -> FakeSession:
        self.calls.append((profile_path, headless))
        page = self.pages.pop(0) if self.pages else FakePage()
        session = FakeSession(page)
        self.sessions.append(session)
        return session


class PublishAssetsStoreTest(unittest.TestCase):
    def test_copies_accepted_video_and_image_types_into_script_local_directory(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_dir = root / "selected"
            source_dir.mkdir()
            video = source_dir / "Launch.MP4"
            portrait = source_dir / "Portrait.JPEG"
            landscape = source_dir / "Landscape.webp"
            video.write_bytes(b"video")
            portrait.write_bytes(b"portrait")
            landscape.write_bytes(b"landscape")

            assets = PublishAssetsStore(root / "workspace", root / "downloads").save(
                "script-1", video, portrait, landscape, {}
            )

            self.assertEqual(
                assets,
                {
                    "video": {
                        "name": "Launch.MP4",
                        "path": "scripts/script-1/publish-assets/video.mp4",
                    },
                    "covers": {
                        "3:4": {
                            "name": "Portrait.JPEG",
                            "path": "scripts/script-1/publish-assets/cover-3x4.jpeg",
                        },
                        "4:3": {
                            "name": "Landscape.webp",
                            "path": "scripts/script-1/publish-assets/cover-4x3.webp",
                        },
                    },
                },
            )
            self.assertEqual((root / "workspace" / assets["video"]["path"]).read_bytes(), b"video")
            self.assertEqual((root / "workspace" / assets["covers"]["3:4"]["path"]).read_bytes(), b"portrait")
            self.assertFalse(any(str(root) in item["path"] for item in [assets["video"], *assets["covers"].values()]))

    def test_rejects_missing_files_unsupported_types_and_unsafe_script_ids(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            video = root / "clip.mp4"
            bad_image = root / "cover.svg"
            video.write_bytes(b"video")
            bad_image.write_text("<svg/>", encoding="utf-8")
            store = PublishAssetsStore(root / "workspace", root / "downloads")

            with self.assertRaisesRegex(PublisherError, "不存在"):
                store.save("script-1", root / "missing.mp4", None, None, {})
            with self.assertRaisesRegex(PublisherError, "图片格式"):
                store.save("script-1", video, bad_image, None, {})
            with self.assertRaisesRegex(PublisherError, "脚本"):
                store.save("../escape", video, None, None, {})

    def test_uses_successful_generated_covers_when_replacements_are_absent(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            downloads = root / "downloads"
            (downloads / "covers").mkdir(parents=True)
            video = root / "clip.mov"
            generated_portrait = downloads / "covers" / "portrait.png"
            generated_landscape = downloads / "covers" / "landscape.jpg"
            video.write_bytes(b"video")
            generated_portrait.write_bytes(b"generated portrait")
            generated_landscape.write_bytes(b"generated landscape")
            cover_state = {
                "results": [
                    {"aspect": "3:4", "imageUrl": "/api/files/covers/portrait.png", "status": "success"},
                    {"aspect": "4:3", "imageUrl": "/api/files/covers/landscape.jpg", "status": "success"},
                    {"aspect": "1:1", "imageUrl": "/api/files/covers/ignored.png", "status": "success"},
                ]
            }

            assets = PublishAssetsStore(root / "workspace", downloads).save(
                "script-generated", video, None, None, cover_state
            )

            self.assertEqual(assets["covers"]["3:4"]["name"], "portrait.png")
            self.assertEqual(assets["covers"]["4:3"]["name"], "landscape.jpg")
            self.assertEqual(
                (root / "workspace" / assets["covers"]["3:4"]["path"]).read_bytes(),
                b"generated portrait",
            )

    def test_rejects_symlinked_asset_directory_that_escapes_workspace(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            script_dir = workspace / "scripts" / "script-1"
            outside = root / "outside"
            script_dir.mkdir(parents=True)
            outside.mkdir()
            (script_dir / "publish-assets").symlink_to(outside, target_is_directory=True)
            video = root / "clip.mp4"
            video.write_bytes(b"video")

            with self.assertRaisesRegex(PublisherError, "路径不安全"):
                PublishAssetsStore(workspace, root / "downloads").save(
                    "script-1", video, None, None, {}
                )

            self.assertEqual(list(outside.iterdir()), [])


class PlatformAdapterTest(unittest.TestCase):
    def test_adapters_have_distinct_login_urls_and_map_login_pages(self):
        douyin = DouyinPublisher()
        channels = ChannelsPublisher()

        self.assertNotEqual(douyin.login_url, channels.login_url)
        self.assertEqual(douyin.login_state(FakePage(url=douyin.login_url)), "login_required")
        self.assertEqual(channels.login_state(FakePage(url=channels.login_url)), "login_required")
        self.assertEqual(
            douyin.login_state(FakePage(url=douyin.publish_url, visible_selectors={douyin.logged_in_selector})),
            "logged_in",
        )
        self.assertEqual(
            channels.login_state(FakePage(url=channels.publish_url, visible_selectors={channels.logged_in_selector})),
            "logged_in",
        )

    def test_adapters_upload_assets_and_fill_only_editable_fields(self):
        assets = {
            "video": {"path": "/safe/video.mp4"},
            "covers": {
                "3:4": {"path": "/safe/portrait.png"},
                "4:3": {"path": "/safe/landscape.png"},
            },
        }
        cases = [
            (DouyinPublisher(), {"title": "抖音标题", "description": "抖音描述", "topics": ["夏日", "穿搭"]}),
            (ChannelsPublisher(), {"shortTitle": "视频号标题", "description": "视频号描述", "topics": ["夏日"]}),
        ]

        for adapter, draft in cases:
            with self.subTest(platform=adapter.platform):
                page = FakePage(
                    visible_selectors={ChannelsPublisher.cover_dialog_selectors[1]},
                    cover_slots={"个人主页卡片", "分享卡片"},
                    wait_failures={(ChannelsPublisher().cover_dialog_selector, "visible")},
                ) if adapter.platform == "channels" else FakePage()
                adapter.fill(page, draft, assets)
                operation_kinds = [item[0] for item in page.operations]
                uploaded_paths = [item[2] for item in page.operations if item[0] == "upload"]
                filled_values = [item[2] for item in page.operations if item[0] == "fill"]
                evaluated_texts = [item[2] for item in page.operations if item[0] == "evaluate"]

                self.assertIn(draft.get("title") or draft["shortTitle"], filled_values)
                self.assertTrue(any(draft["description"] in value for value in filled_values))
                if adapter.platform == "douyin":
                    self.assertEqual(operation_kinds.count("upload"), 3)
                    self.assertEqual(uploaded_paths, ["/safe/video.mp4", "/safe/portrait.png", "/safe/landscape.png"])
                    # 封面改为单次弹窗流程：打开弹窗→上传竖/横封面→完成
                    self.assertEqual(evaluated_texts.count("选择封面"), 1)
                    self.assertEqual(evaluated_texts.count("设置竖封面"), 1)
                    self.assertEqual(evaluated_texts.count("设置横封面"), 1)
                    self.assertEqual(evaluated_texts.count("完成"), 1)
                else:
                    # 新版视频号需为个人主页卡片与分享卡片分别上传封面。
                    self.assertEqual(operation_kinds.count("upload"), 3)
                    self.assertEqual(uploaded_paths, ["/safe/video.mp4", "/safe/portrait.png", "/safe/landscape.png"])
                    self.assertEqual(
                        [item[2] for item in page.operations if item[0] == "click" and item[1] == 'text="编辑"'],
                        ["个人主页卡片"],
                    )
                    self.assertEqual(page.mouse_clicks, [(500.0, 120.0)])
                    self.assertTrue(
                        any("发表视频" in selector for _kind, selector, _value in page.operations)
                    )
                # 绝不点击最终发布按钮
                self.assertNotIn("发布", evaluated_texts)

    def test_channels_new_cards_upload_only_the_available_landscape_cover(self):
        """缺少 3:4 时，4:3 仍应填入新版分享卡片，而非走旧版单封面兜底。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector},
            cover_slots={"个人主页卡片", "分享卡片"},
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {"4:3": {"path": "/safe/landscape.png"}},
            },
        )

        uploaded_paths = [item[2] for item in page.operations if item[0] == "upload"]
        self.assertEqual(uploaded_paths, ["/safe/video.mp4", "/safe/landscape.png"])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "click" and item[1] == 'text="编辑"'],
            [],
        )
        self.assertEqual(page.mouse_clicks, [(500.0, 120.0)])
        self.assertEqual(warnings, ["个人主页卡片封面待补齐"])

    def test_channels_fills_visible_first_title_and_description_when_page_has_duplicates(self):
        """上传视频后页面残留隐藏字段时，不能因严格模式中断整条自动填充。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            duplicate_selectors={adapter.title_selector, adapter.description_selector},
            hidden_field_fragments={
                'input[placeholder*="短标题"]',
                '[contenteditable][data-placeholder*="描述"]',
            },
            cover_slots={"个人主页卡片", "分享卡片"},
            visible_selectors={adapter.cover_dialog_selector},
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, [])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "fill"],
            ["视频号标题", "视频号描述"],
        )
        first_cover_operation = next(
            index
            for index, operation in enumerate(page.operations)
            if operation[0] == "click" and operation[2] == "个人主页卡片"
        )
        fill_operations = [
            index for index, operation in enumerate(page.operations) if operation[0] == "fill"
        ]
        self.assertTrue(all(index < first_cover_operation for index in fill_operations))

    def test_channels_uploads_both_cards_found_only_through_shadow_piercing_locators(self):
        """新版封面卡片在 Shadow DOM 内时，不能退回旧版单封面流程。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector},
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, [])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/portrait.png", "/safe/landscape.png"],
        )
        self.assertEqual(
            [item[1] for item in page.operations if item[0] == "click" and item[1] == 'text="编辑"'],
            ['text="编辑"'],
        )
        self.assertEqual(page.mouse_clicks, [(500.0, 120.0)])

    def test_channels_waits_for_both_cover_editors_before_clicking_either_card(self):
        """视频处理期间编辑入口晚于标题出现时，必须等入口稳定再开始两张上传。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector},
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
            isolated_shadow_edits=True,
            editors_ready_after_polls=2,
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, [])
        self.assertGreaterEqual(page.editor_polls, 2)
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/portrait.png", "/safe/landscape.png"],
        )
        first_click = next(
            index
            for index, operation in enumerate(page.operations)
            if operation[0] == "click" and operation[1] == 'text="编辑"'
        )
        self.assertGreaterEqual(
            sum(1 for operation in page.operations[:first_click] if operation[0] == "wait"),
            2,
        )

    def test_channels_pairs_visible_editors_by_left_to_right_card_order(self):
        """按钮已出现但与比例标签相距较远时，按页面中两个卡片的从左到右顺序上传。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector},
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
            isolated_shadow_edits=True,
            editors_far_from_labels=True,
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, [])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/portrait.png", "/safe/landscape.png"],
        )
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "click" and item[1] == 'text="编辑"'],
            ["个人主页卡片"],
        )
        self.assertEqual(page.mouse_clicks, [(500.0, 120.0)])

    def test_channels_reuses_preview_click_path_when_edit_text_is_not_in_dom(self):
        """横屏卡片的“编辑”是组件绘制文字时，复用竖屏成功的封面预览点击入口。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={
                adapter.cover_dialog_selector,
                ".cover-img-vertical:visible",
                ".cover-img-horizontal:visible",
            },
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
            omit_edit_cards={"个人主页卡片", "分享卡片"},
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, [])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/portrait.png", "/safe/landscape.png"],
        )
        self.assertIn(("click", ".cover-img-vertical:visible", ""), page.operations)
        self.assertEqual(page.mouse_clicks, [(500.0, 120.0)])

    def test_channels_waits_for_generated_preview_before_uploading_both_covers(self):
        """缩略图已出现但后台仍生成预览时，首张封面必须重试到编辑就绪。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={".vertical-cover-wrap:visible", ".cover-img-horizontal:visible"},
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
            omit_edit_cards={"个人主页卡片", "分享卡片"},
        )
        attempts = []
        uploads = []
        active = {"aspect": None}
        prompt = 'text="预览图生成中，请等待完成后再编辑"'
        original_click = FakeLocator.click

        def click_preview(locator, **kwargs):
            original_click(locator, **kwargs)
            if locator._selector == ".vertical-cover-wrap:visible":
                attempts.append("3:4")
                if len(attempts) < 4:
                    page.visible_selectors.add(prompt)
                else:
                    page.visible_selectors.discard(prompt)
                    active["aspect"] = "3:4"
                    page.visible_selectors.add(adapter.cover_dialog_selector)

        def click_share(x, y):
            active["aspect"] = "4:3"
            page.visible_selectors.add(adapter.cover_dialog_selector)

        def wait_dialog(page, **kwargs):
            return page.locator(adapter.cover_dialog_selector) if active["aspect"] else None

        def upload(page, dialog, path, **kwargs):
            uploads.append((active["aspect"], path))
            active["aspect"] = None
            page.visible_selectors.discard(adapter.cover_dialog_selector)
            return True

        with patch.object(FakeLocator, "click", click_preview), \
             patch.object(page.mouse, "click", side_effect=click_share), \
             patch.object(ChannelsPublisher, "_wait_for_cover_dialog", side_effect=wait_dialog), \
             patch.object(ChannelsPublisher, "_upload_cover_dialog", side_effect=upload):
            found, warnings = adapter._upload_new_cover_cards(page, {
                "3:4": {"path": "/safe/portrait.png"},
                "4:3": {"path": "/safe/landscape.png"},
            })
        self.assertTrue(found)
        self.assertEqual(warnings, [])
        self.assertEqual(len(attempts), 4)
        self.assertEqual(uploads, [
            ("3:4", "/safe/portrait.png"), ("4:3", "/safe/landscape.png"),
        ])

    def test_channels_redetects_cards_after_video_preview_finishes_rendering(self):
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector, ".vertical-cover-wrap:visible", ".cover-img-horizontal:visible"},
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
        )
        with patch.object(ChannelsPublisher, "_new_cover_card_present", side_effect=[False, True, True, True]):
            found, warnings = adapter._upload_new_cover_cards(page, {
                "3:4": {"path": "/safe/portrait.png"},
                "4:3": {"path": "/safe/landscape.png"},
            })
        self.assertTrue(found)
        self.assertEqual(warnings, [])
        self.assertEqual([item[2] for item in page.operations if item[0] == "upload"],
                         ["/safe/portrait.png", "/safe/landscape.png"])

    def test_channels_does_not_upload_when_cover_generation_never_finishes(self):
        adapter = ChannelsPublisher()
        page = FakePage(visible_selectors={
            ".vertical-cover-wrap:visible",
            'text="预览图生成中，请等待完成后再编辑"',
        })
        dialog = adapter._open_new_cover_card(
            page, "个人主页卡片", "3:4", page.locator(".vertical-cover-wrap:visible"),
        )
        self.assertIsNone(dialog)
        self.assertFalse(any(item[0] == "upload" for item in page.operations))
        self.assertEqual(len(page.forced_clicks), 121)

    def test_channels_force_clicks_portrait_preview_and_coordinates_share_card(self):
        """3:4 复用竖屏强制点击，4:3 则按分享卡片语义坐标点击。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={
                adapter.cover_dialog_selector,
                ".vertical-cover-wrap:visible",
                ".cover-img-horizontal-center:visible",
            },
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
            omit_edit_cards={"个人主页卡片", "分享卡片"},
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, [])
        self.assertIn(".vertical-cover-wrap:visible", page.forced_clicks)
        self.assertNotIn(".cover-img-horizontal-center:visible", page.forced_clicks)
        self.assertEqual(page.mouse_clicks, [(500.0, 120.0)])

    def test_channels_reacquires_landscape_preview_after_portrait_confirm_rerenders_cards(self):
        """3:4 确认后封面区重渲染时，4:3 必须使用重新定位的元素。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={
                adapter.cover_dialog_selector,
                ".vertical-cover-wrap:visible",
                ".cover-img-horizontal-center:visible",
            },
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
            omit_edit_cards={"个人主页卡片", "分享卡片"},
            rerender_previews_after_dialog_close=True,
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, [])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/portrait.png", "/safe/landscape.png"],
        )

    def test_channels_clicks_share_card_above_its_label_instead_of_reusing_portrait_image_class(self):
        """第二次上传必须点击右侧分享卡片，不能把横图重新写入左侧 3:4 卡片。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={
                adapter.cover_dialog_selector,
                ".vertical-cover-wrap:visible",
                "img.cover-img-horizontal:visible",
            },
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
            omit_edit_cards={"个人主页卡片", "分享卡片"},
            rerender_previews_after_dialog_close=True,
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, [])
        self.assertEqual(page.mouse_clicks, [(500.0, 120.0)])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/portrait.png", "/safe/landscape.png"],
        )

    def test_channels_confirms_material_prompt_before_clicking_share_card(self):
        """3:4 后置“使用素材”提示必须先关闭，否则遮罩会拦截 4:3 卡片点击。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={
                adapter.cover_dialog_selector,
                ".vertical-cover-wrap:visible",
                ".cover-img-horizontal-center:visible",
            },
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
            omit_edit_cards={"个人主页卡片", "分享卡片"},
            post_cover_material_prompt=True,
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, [])
        material_clicks = [
            index
            for index, operation in enumerate(page.operations)
            if operation[0] == "click" and operation[1] == 'text="使用素材"'
        ]
        share_click = next(
            index for index, operation in enumerate(page.operations) if operation[0] == "mouse-click"
        )
        self.assertGreaterEqual(len(material_clicks), 1)
        self.assertLess(material_clicks[0], share_click)
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/portrait.png", "/safe/landscape.png"],
        )

    def test_channels_handles_material_prompt_opened_by_share_click(self):
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector},
            cover_slots={"个人主页卡片", "分享卡片"},
        )
        click = page.mouse.click

        def show_prompt_on_first_share_click(x, y):
            page.mouse.click = click
            page.material_prompt_visible = True

        page.mouse.click = show_prompt_on_first_share_click
        warnings = adapter.fill(
            page, {"shortTitle": "标题", "description": "描述"},
            {"video": {"path": "/safe/video.mp4"}, "covers": {
                "3:4": {"path": "/safe/portrait.png"},
                "4:3": {"path": "/safe/landscape.png"},
            }},
        )
        self.assertEqual(warnings, [])
        self.assertEqual(page.mouse_clicks, [(500.0, 120.0)])
        self.assertEqual([op[2] for op in page.operations if op[0] == "upload"],
                         ["/safe/video.mp4", "/safe/portrait.png", "/safe/landscape.png"])

    def test_channels_coordinates_material_prompt_when_its_text_is_outside_locator_tree(self):
        """真实页面无法定位“使用素材”文字时，也要先按 3:4 卡片位置关闭遮罩。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={
                adapter.cover_dialog_selector,
                ".vertical-cover-wrap:visible",
                ".cover-img-horizontal-center:visible",
            },
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
            omit_edit_cards={"个人主页卡片", "分享卡片"},
            post_cover_material_prompt=True,
            material_prompt_text_unavailable=True,
            allow_material_prompt_coordinate=True,
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, [])
        self.assertEqual(page.mouse_clicks[:2], [(165.0, 206.0), (500.0, 120.0)])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/portrait.png", "/safe/landscape.png"],
        )

    def test_channels_pairs_isolated_shadow_edit_controls_to_cards_by_position(self):
        """编辑按钮与标签分属嵌套组件时，仍应各自上传对应比例的封面。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector},
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
            isolated_shadow_edits=True,
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, [])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/portrait.png", "/safe/landscape.png"],
        )
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "click" and item[1] == 'text="编辑"'],
            ["个人主页卡片"],
        )
        self.assertEqual(page.mouse_clicks, [(500.0, 120.0)])

    def test_channels_still_targets_share_card_when_unrelated_edit_control_is_visible(self):
        """额外编辑按钮不能影响按“分享卡片”语义坐标上传 4:3。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector},
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
            isolated_shadow_edits=True,
            unrelated_edit_cards={"无关编辑"},
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, ["个人主页卡片封面未完成"])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "click" and item[1] == 'text="编辑"'],
            [],
        )
        self.assertEqual(page.mouse_clicks, [(500.0, 120.0)])

    def test_channels_still_targets_share_card_when_text_edit_control_is_missing(self):
        """文本编辑入口缺失时，4:3 仍通过分享卡片语义坐标上传。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector},
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
            isolated_shadow_edits=True,
            only_one_edit=True,
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, ["个人主页卡片封面未完成"])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/landscape.png"],
        )
        self.assertEqual(page.mouse_clicks, [(500.0, 120.0)])

    def test_channels_still_targets_share_card_in_partially_matched_layout(self):
        """局部文本匹配存在歧义时，4:3 仍只按分享卡片语义坐标处理。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector},
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
            isolated_edit_cards={"分享卡片"},
            unrelated_edit_cards={"无关编辑"},
            near_share_unrelated=True,
            distant_share_edit=True,
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, ["个人主页卡片封面未完成"])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "click" and item[1] == 'text="编辑"'],
            [],
        )
        self.assertEqual(page.mouse_clicks, [(500.0, 120.0)])

    def test_channels_single_share_card_uses_semantic_coordinate_despite_ambiguous_editors(self):
        """仅有分享卡片时，忽略歧义编辑元素并按其语义坐标上传。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector},
            shadow_cover_slots={"分享卡片"},
            isolated_shadow_edits=True,
            omit_edit_cards={"分享卡片"},
            unrelated_edit_cards={"无关编辑A", "无关编辑B"},
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {"4:3": {"path": "/safe/landscape.png"}},
            },
        )

        self.assertEqual(warnings, [])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/landscape.png"],
        )
        self.assertEqual(page.mouse_clicks, [(500.0, 120.0)])

    def test_channels_degrades_to_card_warnings_when_shadow_components_rerender_during_measurement(self):
        """封面组件短暂重渲染不能让标题、描述和整项发布任务失败。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector},
            shadow_cover_slots={"个人主页卡片", "分享卡片"},
            isolated_shadow_edits=True,
            raise_on_label_measurement=True,
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, ["个人主页卡片封面未完成", "分享卡片封面未完成"])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "fill"],
            ["视频号标题", "视频号描述"],
        )

    def test_channels_opens_each_horizontal_card_through_an_isolated_control(self):
        """共享祖先含两个“编辑”时，横屏两次操作仍必须分别命中各自卡片。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector},
            cover_slots={"个人主页卡片", "分享卡片"},
            require_isolated_card_control=True,
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, [])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/portrait.png", "/safe/landscape.png"],
        )

    def test_channels_uses_the_newest_generic_dialog_after_opening_a_card(self):
        """已有通用微信弹窗时，封面上传必须绑定新打开的编辑面板。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={ChannelsPublisher.cover_dialog_selectors[1]},
            cover_slots={"个人主页卡片"},
            wait_failures={(adapter.cover_dialog_selector, "visible")},
            generic_dialog_requires_last=True,
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {"3:4": {"path": "/safe/portrait.png"}},
            },
        )

        self.assertEqual(warnings, [])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/portrait.png"],
        )

    def test_channels_single_portrait_card_ignores_landscape_cover_without_warning(self):
        """竖屏发布页只有 3:4 卡片时，4:3 素材不应被误判为失败。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={ChannelsPublisher.cover_dialog_selectors[1]},
            cover_slots={"个人主页卡片"},
            wait_failures={(adapter.cover_dialog_selector, "visible")},
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(warnings, [])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/portrait.png"],
        )

    def test_channels_legacy_single_cover_prefers_portrait(self):
        """新版语义卡片不存在时，旧弹窗仍只使用优先级更高的 3:4 封面。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector, adapter.cover_trigger_selector},
        )

        adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        uploaded_paths = [item[2] for item in page.operations if item[0] == "upload"]
        self.assertEqual(uploaded_paths, ["/safe/video.mp4", "/safe/portrait.png"])

    def test_channels_legacy_single_cover_accepts_a_generic_wechat_dialog(self):
        """没有新卡片时，旧版单封面流程也应识别新版微信通用弹窗容器。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_trigger_selector, ChannelsPublisher.cover_dialog_selectors[1]},
            wait_failures={(adapter.cover_dialog_selector, "visible")},
            generic_dialog_requires_last=True,
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {"3:4": {"path": "/safe/portrait.png"}},
            },
        )

        self.assertEqual(warnings, [])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/portrait.png"],
        )

    def test_channels_reports_a_warning_when_new_card_confirmation_is_unavailable(self):
        """图片上传后无法确认时，适配器必须把未完成卡片交给人工审核。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector},
            cover_slots={"分享卡片"},
            confirmation_available=False,
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {"4:3": {"path": "/safe/landscape.png"}},
            },
        )

        self.assertEqual(warnings, ["分享卡片封面未完成"])
        self.assertEqual(
            [item[2] for item in page.operations if item[0] == "upload"],
            ["/safe/video.mp4", "/safe/landscape.png"],
        )

    def test_channels_does_not_use_legacy_cover_when_an_unrequested_new_card_exists(self):
        """新版任一卡片存在时，另一张卡片定位失败不能退回旧版单封面上传。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector, adapter.cover_trigger_selector},
            cover_slots={"分享卡片"},
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {"3:4": {"path": "/safe/portrait.png"}},
            },
        )

        self.assertEqual(warnings, ["个人主页卡片封面未找到", "分享卡片封面待补齐"])
        self.assertEqual([item[2] for item in page.operations if item[0] == "upload"], ["/safe/video.mp4"])

    def test_channels_reports_a_warning_when_new_card_dialog_never_opens(self):
        """点击新版卡片后未出现编辑弹窗时，不能向页面全局 file input 上传。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            cover_slots={"个人主页卡片"},
            wait_failures={
                (adapter.cover_dialog_selector, "visible"),
                (ChannelsPublisher.cover_dialog_selectors[1], "visible"),
                (ChannelsPublisher.cover_dialog_selectors[2], "visible"),
            },
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {"3:4": {"path": "/safe/portrait.png"}},
            },
        )

        self.assertEqual(warnings, ["个人主页卡片封面未完成"])
        self.assertEqual([item[2] for item in page.operations if item[0] == "upload"], ["/safe/video.mp4"])

    def test_channels_reports_a_warning_when_confirmation_does_not_close_the_dialog(self):
        """确认按钮无效时，不能把仍打开的编辑弹窗当作已应用。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector},
            cover_slots={"个人主页卡片"},
            wait_failures={(adapter.cover_dialog_selector, "hidden")},
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {"3:4": {"path": "/safe/portrait.png"}},
            },
        )

        self.assertEqual(warnings, ["个人主页卡片封面未完成"])

    def test_channels_does_not_fall_back_to_legacy_cover_when_card_detection_fails(self):
        """无法检测新版卡片不等于已确认旧版页面，必须保留人工审核提示。"""
        adapter = ChannelsPublisher()
        page = FakePage(
            visible_selectors={adapter.cover_dialog_selector, adapter.cover_trigger_selector},
            cover_detection_error=True,
        )

        warnings = adapter.fill(
            page,
            {"shortTitle": "视频号标题", "description": "视频号描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {"3:4": {"path": "/safe/portrait.png"}},
            },
        )

        self.assertEqual(warnings, ["封面卡片检测失败"])
        self.assertEqual([item[2] for item in page.operations if item[0] == "upload"], ["/safe/video.mp4"])

    def test_douyin_cover_dialog_skipped_when_no_covers_selected(self):
        adapter = DouyinPublisher()
        page = FakePage()
        adapter.fill(
            page,
            {"title": "标题", "description": "描述"},
            {"video": {"path": "/safe/video.mp4"}, "covers": {}},
        )
        evaluated_texts = [item[2] for item in page.operations if item[0] == "evaluate"]
        uploaded = [item[2] for item in page.operations if item[0] == "upload"]
        self.assertEqual(uploaded, ["/safe/video.mp4"])
        # 仅有关闭推广/新手提示的点击，不应出现封面弹窗操作
        self.assertNotIn("选择封面", evaluated_texts)
        self.assertNotIn("完成", evaluated_texts)
        self.assertTrue(all(text in {"暂不设置", "我知道了"} for text in evaluated_texts))

    def test_douyin_cover_dialog_handles_portrait_only(self):
        adapter = DouyinPublisher()
        page = FakePage()
        adapter.fill(
            page,
            {"title": "标题", "description": "描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {"3:4": {"path": "/safe/portrait.png"}},
            },
        )
        evaluated_texts = [item[2] for item in page.operations if item[0] == "evaluate"]
        uploaded = [item[2] for item in page.operations if item[0] == "upload"]
        self.assertEqual(uploaded, ["/safe/video.mp4", "/safe/portrait.png"])
        self.assertIn("选择封面", evaluated_texts)
        self.assertIn("设置竖封面", evaluated_texts)
        self.assertIn("完成", evaluated_texts)
        # 仅竖封面：不应点击"设置横封面"
        self.assertNotIn("设置横封面", evaluated_texts)

    def test_douyin_uploads_each_cover_to_its_confirmed_ratio_panel_after_dismissing_known_prompts(self):
        """A global first upload input would route the 3:4 image into the 4:3 panel."""
        adapter = DouyinPublisher()
        page = CoverWorkflowPage()

        adapter.fill(
            page,
            {"title": "标题", "description": "描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(
            page.cover_uploads,
            [("3:4", "/safe/portrait.png"), ("4:3", "/safe/landscape.png")],
        )
        first_cover_upload = next(
            index for index, operation in enumerate(page.operations)
            if operation[0] == "upload" and "selectArea" in operation[1]
        )
        second_cover_upload = next(
            index for index, operation in enumerate(page.operations)
            if index > first_cover_upload and operation[0] == "upload" and "selectArea" in operation[1]
        )
        dismissed_before_first_upload = [
            operation for operation in page.operations[:first_cover_upload] if operation[0] == "dismiss"
        ]
        dismissed_between_uploads = [
            operation for operation in page.operations[first_cover_upload:second_cover_upload]
            if operation[0] == "dismiss"
        ]
        self.assertIn(("dismiss", "暂不设置", ""), dismissed_before_first_upload)
        self.assertIn(("dismiss", "我知道了", ""), dismissed_between_uploads)

    def test_douyin_does_not_upload_when_an_unknown_prompt_keeps_the_cover_panel_unconfirmed(self):
        """Unknown dialogs are never clicked and must prevent an unverified cover upload."""
        adapter = DouyinPublisher()
        page = UnexpectedPromptCoverWorkflowPage()

        with patch("app.publisher.time.monotonic", side_effect=iter(range(100))):
            with self.assertRaisesRegex(PublisherError, "提示遮挡"):
                adapter.fill(
                    page,
                    {"title": "标题", "description": "描述"},
                    {
                        "video": {"path": "/safe/video.mp4"},
                        "covers": {"3:4": {"path": "/safe/portrait.png"}},
                    },
                )

        self.assertEqual(page.cover_uploads, [])
        evaluated_texts = [operation[2] for operation in page.operations if operation[0] == "evaluate"]
        self.assertNotIn("选择封面", evaluated_texts)

    def test_douyin_does_not_confirm_cover_dialog_behind_an_unknown_prompt(self):
        """An unknown prompt appearing after upload must block the final "完成" click."""
        adapter = DouyinPublisher()
        page = UnexpectedPromptBeforeCoverConfirmPage()

        with patch("app.publisher.time.monotonic", side_effect=iter(range(400))):
            with self.assertRaisesRegex(PublisherError, "提示遮挡"):
                adapter.fill(
                    page,
                    {"title": "标题", "description": "描述"},
                    {
                        "video": {"path": "/safe/video.mp4"},
                        "covers": {"3:4": {"path": "/safe/portrait.png"}},
                    },
                )

        evaluated_texts = [operation[2] for operation in page.operations if operation[0] == "evaluate"]
        self.assertNotIn("完成", evaluated_texts)

    def test_douyin_does_not_treat_the_cover_editor_modal_mask_as_an_unknown_prompt(self):
        """A visible modal mask is decoration, not a blocking dialog separate from the cover editor."""
        adapter = DouyinPublisher()
        page = CoverEditorWithModalMaskPage()

        with patch("app.publisher.time.monotonic", side_effect=iter(range(100))):
            adapter.fill(
                page,
                {"title": "标题", "description": "描述"},
                {
                    "video": {"path": "/safe/video.mp4"},
                    "covers": {"3:4": {"path": "/safe/portrait.png"}},
                },
            )

        self.assertEqual(page.cover_uploads, [("3:4", "/safe/portrait.png")])

    def test_douyin_dismisses_known_prompt_that_appears_while_waiting_for_cover_preview(self):
        """A post-upload prompt must be cleared before preview readiness is checked."""
        adapter = DouyinPublisher()
        page = PromptDuringPreviewCoverWorkflowPage()

        adapter.fill(
            page,
            {"title": "标题", "description": "描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {"3:4": {"path": "/safe/portrait.png"}},
            },
        )

        self.assertEqual(page.cover_uploads, [("3:4", "/safe/portrait.png")])
        self.assertEqual(page.known_prompts, [])

    def test_douyin_dismisses_cover_sync_banner_before_confirming_cover_dialog(self):
        """4:3 封面上传后的"已优先同步竖封面底图和素材"提示条会在确认阶段被关闭。"""
        adapter = DouyinPublisher()
        page = CoverSyncBannerWorkflowPage()

        adapter.fill(
            page,
            {"title": "标题", "description": "描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        self.assertEqual(
            page.cover_uploads,
            [("3:4", "/safe/portrait.png"), ("4:3", "/safe/landscape.png")],
        )
        self.assertGreaterEqual(page.sync_banner_dismissals, 1)
        evaluated_texts = [operation[2] for operation in page.operations if operation[0] == "evaluate"]
        self.assertIn("完成", evaluated_texts)

    def test_douyin_confirms_cover_dialog_even_when_sync_banner_persists(self):
        """提示条无法关闭时，确认循环仍会直接点"完成"，不被误判的处理中状态卡死。"""
        adapter = DouyinPublisher()
        page = CoverSyncBannerWorkflowPage(processing_forever=True)

        adapter.fill(
            page,
            {"title": "标题", "description": "描述"},
            {
                "video": {"path": "/safe/video.mp4"},
                "covers": {
                    "3:4": {"path": "/safe/portrait.png"},
                    "4:3": {"path": "/safe/landscape.png"},
                },
            },
        )

        evaluated_texts = [operation[2] for operation in page.operations if operation[0] == "evaluate"]
        self.assertIn("完成", evaluated_texts)

    def test_adapters_expose_no_final_publish_method(self):
        forbidden = {"publish", "submit", "click_publish", "final_publish"}
        for adapter_type in (DouyinPublisher, ChannelsPublisher):
            public_methods = {
                name
                for name, member in inspect.getmembers(adapter_type, predicate=inspect.isfunction)
                if not name.startswith("_")
            }
            self.assertTrue(forbidden.isdisjoint(public_methods))

    def test_douyin_waits_for_slow_dashboard_redirect(self):
        clock = FakeClock()
        adapter = DouyinPublisher(monotonic=clock, sleep=clock.sleep)
        page = FakePage(url=adapter.login_url, visible_selectors={adapter.login_selector})
        def redirect(now):
            if now >= 0.6:
                page.url = "https://creator.douyin.com/creator-micro/home"
                page.visible_selectors.clear()
        clock.on_sleep = redirect
        self.assertEqual(adapter.login_state(page), "logged_in")
        self.assertGreaterEqual(clock.value, 0.6)

    def test_douyin_login_route_without_form_is_not_authenticated(self):
        clock = FakeClock()
        adapter = DouyinPublisher(login_timeout_seconds=1, monotonic=clock, sleep=clock.sleep)
        page = FakePage(url="https://creator.douyin.com/creator-micro/login")
        self.assertEqual(adapter.login_state(page), "login_required")

    def test_transient_login_shell_waits_for_delayed_authenticated_selector(self):
        """A transient QR shell must not win before authenticated UI hydrates."""
        clock = FakeClock()
        adapter = DouyinPublisher(
            login_timeout_seconds=2,
            monotonic=clock,
            sleep=clock.sleep,
        )
        page = FakePage(
            url=adapter.login_url,
            visible_selectors={adapter.login_selector},
        )

        def hydrate(now: float) -> None:
            if now >= 0.2:
                page.visible_selectors.add(adapter.logged_in_selector)

        clock.on_sleep = hydrate

        self.assertEqual(adapter.login_state(page), "logged_in")
        self.assertGreaterEqual(clock.value, 0.2)
        self.assertLessEqual(clock.value, 2)

    def test_transient_login_shell_waits_through_redirect_and_hydration(self):
        """Redirecting away from a QR shell can authenticate after another render tick."""
        clock = FakeClock()
        adapter = ChannelsPublisher(
            login_timeout_seconds=2,
            monotonic=clock,
            sleep=clock.sleep,
        )
        page = FakePage(
            url=adapter.login_url,
            visible_selectors={adapter.login_selector},
        )

        def redirect_then_hydrate(now: float) -> None:
            if now >= 0.2:
                page.url = adapter.publish_url
            if now >= 0.4:
                page.visible_selectors.add(adapter.logged_in_selector)

        clock.on_sleep = redirect_then_hydrate

        self.assertEqual(adapter.login_state(page), "logged_in")
        self.assertGreaterEqual(clock.value, 0.4)
        self.assertLessEqual(clock.value, 2)

    def test_douyin_detects_logged_in_dashboard_url_without_legacy_selector(self):
        """Current creator.douyin.com drops data-e2e attributes; the /creator-micro/ URL is the stable login signal."""
        adapter = DouyinPublisher()
        page = FakePage(url="https://creator.douyin.com/creator-micro/home")
        self.assertEqual(adapter.login_state(page), "logged_in")

    def test_douyin_micro_path_with_visible_login_form_still_requires_login(self):
        """A /creator-micro/ URL that shows the login form must not be treated as authenticated."""
        clock = FakeClock()
        adapter = DouyinPublisher(
            login_timeout_seconds=2,
            monotonic=clock,
            sleep=clock.sleep,
        )
        page = FakePage(
            url="https://creator.douyin.com/creator-micro/login",
            visible_selectors={adapter.login_selector},
        )
        self.assertEqual(adapter.login_state(page), "login_required")
        self.assertLessEqual(clock.value, 2)

    def test_douyin_returns_unknown_when_neither_login_nor_logged_in_evidence(self):
        clock = FakeClock()
        adapter = DouyinPublisher(
            login_timeout_seconds=1,
            monotonic=clock,
            sleep=clock.sleep,
        )
        page = FakePage(url="https://example.com/interstitial")
        self.assertEqual(adapter.login_state(page), "unknown")
        self.assertLessEqual(clock.value, 1)


class PublisherServiceTest(unittest.TestCase):
    def _assets(self, root: Path, script_id: str = "script-1") -> dict:
        asset_dir = root / "workspace" / "scripts" / script_id / "publish-assets"
        asset_dir.mkdir(parents=True)
        (asset_dir / "video.mp4").write_bytes(b"video")
        return {
            "video": {"name": "video.mp4", "path": f"scripts/{script_id}/publish-assets/video.mp4"},
            "covers": {},
        }

    def test_close_account_browser_only_closes_target_session_on_its_worker(self):
        with TemporaryDirectory() as temp_dir:
            factory = RecordingBrowserFactory()
            service = PublisherService(Path(temp_dir) / "workspace", browser_factory=factory)
            try:
                service.run_on_account_page("account-one", "douyin", lambda page: None)
                service.run_on_account_page("account-two", "douyin", lambda page: None)
                self.assertTrue(service.close_account_browser("account-one"))
                self.assertTrue(factory.sessions[0].closed)
                self.assertFalse(factory.sessions[1].closed)
                self.assertNotIn("account-one", service._account_sessions)
                service.run_on_account_page("account-one", "douyin", lambda page: None)
                self.assertEqual(len(factory.sessions), 3)
            finally:
                service.close()

    def test_close_account_browser_keeps_pending_publish(self):
        from types import SimpleNamespace
        with TemporaryDirectory() as temp_dir:
            factory = RecordingBrowserFactory()
            service = PublisherService(Path(temp_dir) / "workspace", browser_factory=factory)
            try:
                service.run_on_account_page("account-one", "douyin", lambda page: None)
                for status in ("queued", "running", "waiting_for_review"):
                    service._tasks["test"] = SimpleNamespace(account_id="account-one", status=status)
                    self.assertFalse(service.close_account_browser("account-one"))
                    self.assertFalse(factory.sessions[0].closed)
            finally:
                service._tasks.clear()
                service.close()

    def test_restart_marks_persisted_publish_task_interrupted_and_keeps_it_visible(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            task_id = "publish-restart-1"
            journal_dir = root / "workspace" / "publisher-tasks"
            journal_dir.mkdir(parents=True)
            (journal_dir / f"{task_id}.json").write_text(json.dumps({
                "taskId": task_id,
                "accountId": "account-1",
                "scriptId": "script-1",
                "platform": "douyin",
                "status": "running",
                "message": "正在打开平台并填充素材。",
                "manualReviewUrl": "",
                "createdAt": "2026-08-18T10:00:00+00:00",
                "updatedAt": "2026-08-18T10:00:01+00:00",
            }, ensure_ascii=False), encoding="utf-8")

            service = PublisherService(root / "workspace", browser_factory=RecordingBrowserFactory())
            restored = service.get_task(task_id)
            service.dismiss_task(task_id)
            service.close()

            self.assertEqual(restored["status"], "failed")
            self.assertEqual(restored["message"], "服务重启，发布填充已中断，请重新发起。")
            self.assertFalse((journal_dir / f"{task_id}.json").exists())

    def test_accounts_use_independent_persistent_profile_paths(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            factory = RecordingBrowserFactory(
                [
                    FakePage(url=DouyinPublisher().login_url),
                    FakePage(url=ChannelsPublisher().login_url),
                ]
            )
            service = PublisherService(root / "workspace", browser_factory=factory)

            first = service.check_login("account-one", "douyin")
            second = service.check_login("account-two", "channels")

            self.assertEqual(first["status"], "login_required")
            # 检测登录现在导航到平台首页（check_url）；FakePage 不模拟
            # 未登录时的 login.html 重定向，因此报告 unknown；
            # 真实重定向行为由 test_channels_check_login_follows_login_redirect 覆盖。
            self.assertEqual(second["status"], "unknown")
            self.assertEqual(
                factory.calls,
                [
                    (root / "workspace" / "publisher-profiles" / "account-one", True),
                    (root / "workspace" / "publisher-profiles" / "account-two", True),
                ],
            )
            self.assertTrue(all(profile.is_dir() for profile, _headless in factory.calls))
            self.assertTrue(all(session.closed for session in factory.sessions))
            self.assertNotIn("cookie", repr(first).lower() + repr(second).lower())

    def test_channels_check_login_follows_login_redirect_to_login_page(self):
        """未登录访问视频号首页会被重定向到 login.html，应报告需要登录。"""

        class RedirectingPage(FakePage):
            redirects = {
                ChannelsPublisher().check_url: ChannelsPublisher().login_url,
            }

            def goto(self, url: str) -> None:
                self.url = self.redirects.get(url, url)

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            factory = RecordingBrowserFactory([RedirectingPage()])
            service = PublisherService(root / "workspace", browser_factory=factory)

            result = service.check_login("account-one", "channels")

            self.assertEqual(result["status"], "login_required")
            self.assertEqual(factory.calls[0][1], True)
            self.assertTrue(factory.sessions[0].closed)

    def test_open_login_is_headful_and_returns_safe_status(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            factory = RecordingBrowserFactory()
            service = PublisherService(root / "workspace", browser_factory=factory)

            result = service.open_login("account-one", "douyin")

            self.assertEqual(result["status"], "login_opened")
            self.assertEqual(factory.calls[0][1], False)
            self.assertEqual(factory.sessions[0].page.url, DouyinPublisher().login_url)
            self.assertFalse(factory.sessions[0].closed)
            self.assertNotIn("cookie", repr(result).lower())

    def test_login_status_and_fill_reuse_the_open_account_profile_session(self):
        class LoggedInSession(FakeSession):
            def new_page(self) -> FakePage:
                page = FakePage(visible_selectors={DouyinPublisher().logged_in_selector})
                self.review_pages.append(page)
                return page

        class LoggedInFactory(RecordingBrowserFactory):
            def __call__(self, profile_path: Path, *, headless: bool) -> FakeSession:
                self.calls.append((profile_path, headless))
                session = LoggedInSession(FakePage())
                self.sessions.append(session)
                return session

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            assets = self._assets(root)
            factory = LoggedInFactory()
            service = PublisherService(root / "workspace", browser_factory=factory)

            service.open_login("account-one", "douyin")
            status = service.check_login("account-one", "douyin")
            created = service.start_fill("account-one", "script-1", "douyin", {"title": "标题"}, assets)
            task = self._wait_for_terminal(service, created["taskId"])
            service.close()

            self.assertEqual(status["status"], "logged_in")
            self.assertEqual(task["status"], "waiting_for_review")
            self.assertEqual(len(factory.calls), 1)
            self.assertTrue(factory.sessions[0].closed)

    def test_login_check_uses_a_separate_tab_and_never_touches_the_current_page(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            assets = self._assets(root)
            factory = RecordingBrowserFactory()
            service = PublisherService(root / "workspace", browser_factory=factory)

            service.open_login("account-one", "douyin")
            main_page = factory.sessions[0].page
            main_page.url = DouyinPublisher().publish_url
            main_page.visible_selectors.add(DouyinPublisher().logged_in_selector)
            status = service.check_login("account-one", "douyin")

            # 检测登录开独立标签页，不动用户当前页面
            self.assertEqual(status["status"], "login_required")
            self.assertEqual(main_page.url, DouyinPublisher().publish_url)
            check_page = factory.sessions[0].review_pages[0]
            self.assertEqual(check_page.url, DouyinPublisher().login_url)
            self.assertTrue(check_page.closed)
            service.close()

    def test_open_login_closes_new_session_when_navigation_fails(self):
        class BrokenPage(FakePage):
            def goto(self, url: str) -> None:
                raise RuntimeError("navigation failed")

        with TemporaryDirectory() as temp_dir:
            factory = RecordingBrowserFactory([BrokenPage()])
            service = PublisherService(Path(temp_dir) / "workspace", browser_factory=factory)

            with self.assertRaisesRegex(PublisherError, "无法打开"):
                service.open_login("account-one", "douyin")

            self.assertTrue(factory.sessions[0].closed)

    def test_start_fill_reports_executor_submission_failure_without_orphan_task(self):
        class RejectingExecutor:
            def submit(self, fn, *args, **kwargs):
                raise RuntimeError("executor stopped")

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            assets = self._assets(root)
            service = PublisherService(
                root / "workspace",
                browser_factory=RecordingBrowserFactory(),
                executor=RejectingExecutor(),
            )

            with self.assertRaisesRegex(PublisherError, "无法启动"):
                service.start_fill("account-one", "script-1", "douyin", {}, assets)

    def test_same_account_script_platform_dedupes_active_fill(self):
        """A repeated request must not create a second upload or review page."""
        class PausedExecutor:
            def __init__(self) -> None:
                self.call = None
                self.future = Future()

            def submit(self, fn, *args, **kwargs):
                self.call = (fn, args, kwargs)
                return self.future

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            assets = self._assets(root)
            executor = PausedExecutor()
            service = PublisherService(
                root / "workspace",
                browser_factory=RecordingBrowserFactory(),
                executor=executor,
            )

            first = service.start_fill("account-one", "script-1", "douyin", {}, assets)
            duplicate = service.start_fill("account-one", "script-1", "douyin", {}, assets)

            self.assertEqual(duplicate["taskId"], first["taskId"])
            self.assertEqual(len(service._tasks), 1)
            self.assertIsNotNone(executor.call)

    def test_completed_fill_does_not_block_a_new_fill_for_the_same_script(self):
        """waiting_for_review 是终态；再次点击"打开并自动填充"必须启动新任务，而不是返回旧任务。"""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            assets = self._assets(root)
            factory = RecordingBrowserFactory()
            service = PublisherService(root / "workspace", browser_factory=factory)

            first = service.start_fill("account-one", "script-1", "douyin", {}, assets)
            first_done = self._wait_for_terminal(service, first["taskId"])
            self.assertEqual(first_done["status"], "waiting_for_review")

            second = service.start_fill("account-one", "script-1", "douyin", {}, assets)
            second_done = self._wait_for_terminal(service, second["taskId"])

            self.assertNotEqual(second["taskId"], first["taskId"])
            self.assertEqual(second_done["status"], "waiting_for_review")
            # 同一脚本再次填充：旧任务终态，新任务应创建并完成
            self.assertEqual(len(factory.sessions[0].review_pages), 2)
            service.close()

    def test_account_browser_objects_stay_on_their_owning_thread(self):
        class ThreadAffinePage(FakePage):
            def __init__(self) -> None:
                super().__init__()
                self.owner = threading.get_ident()

            def goto(self, url: str) -> None:
                if threading.get_ident() != self.owner:
                    raise RuntimeError("Playwright object used from another thread")
                super().goto(url)

            def locator(self, selector: str) -> FakeLocator:
                if threading.get_ident() != self.owner:
                    raise RuntimeError("Playwright object used from another thread")
                return super().locator(selector)

        class ThreadAffineSession(FakeSession):
            def new_page(self) -> FakePage:
                page = ThreadAffinePage()
                self.review_pages.append(page)
                return page

        class ThreadAffineFactory(RecordingBrowserFactory):
            def __call__(self, profile_path: Path, *, headless: bool) -> FakeSession:
                self.calls.append((profile_path, headless))
                session = ThreadAffineSession(ThreadAffinePage())
                self.sessions.append(session)
                return session

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            assets = self._assets(root)
            factory = ThreadAffineFactory()
            service = PublisherService(root / "workspace", browser_factory=factory)

            service.open_login("account-one", "douyin")
            created = service.start_fill("account-one", "script-1", "douyin", {"title": "标题"}, assets)
            task = self._wait_for_terminal(service, created["taskId"])
            service.close()

            self.assertEqual(task["status"], "waiting_for_review")

    def test_same_account_fill_tasks_keep_independent_manual_review_pages(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first_assets = self._assets(root, "script-1")
            second_assets = self._assets(root, "script-2")
            factory = RecordingBrowserFactory()
            service = PublisherService(root / "workspace", browser_factory=factory)

            first = service.start_fill("account-one", "script-1", "douyin", {}, first_assets)
            first_done = self._wait_for_terminal(service, first["taskId"])
            second = service.start_fill("account-one", "script-2", "douyin", {}, second_assets)
            second_done = self._wait_for_terminal(service, second["taskId"])

            self.assertEqual(first_done["status"], "waiting_for_review")
            self.assertEqual(second_done["status"], "waiting_for_review")
            self.assertEqual(len(factory.sessions), 1)
            self.assertEqual(len(factory.sessions[0].review_pages), 2)
            self.assertTrue(all(page.url == DouyinPublisher().publish_url for page in factory.sessions[0].review_pages))
            service.close()

    def test_login_check_after_fill_uses_status_page_without_replacing_review_page(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            assets = self._assets(root)
            factory = RecordingBrowserFactory()
            service = PublisherService(root / "workspace", browser_factory=factory)

            created = service.start_fill("account-one", "script-1", "douyin", {}, assets)
            task = self._wait_for_terminal(service, created["taskId"])
            review_page = factory.sessions[0].review_pages[0]
            status = service.check_login("account-one", "douyin")

            self.assertEqual(task["status"], "waiting_for_review")
            self.assertEqual(status["status"], "login_required")
            # 检测登录走独立标签页，主页面与审核页都不被替换
            self.assertEqual(factory.sessions[0].page.url, "about:blank")
            self.assertEqual(review_page.url, DouyinPublisher().publish_url)
            check_page = factory.sessions[0].review_pages[1]
            self.assertEqual(check_page.url, DouyinPublisher().login_url)
            self.assertTrue(check_page.closed)
            service.close()

    def test_dead_retained_session_is_evicted_before_next_login_attempt(self):
        class DeadNewPageSession(FakeSession):
            def new_page(self) -> FakePage:
                raise RuntimeError("browser was closed")

        class DeadNewPageFactory(RecordingBrowserFactory):
            def __call__(self, profile_path: Path, *, headless: bool) -> FakeSession:
                self.calls.append((profile_path, headless))
                session = DeadNewPageSession(FakePage())
                self.sessions.append(session)
                return session

        with TemporaryDirectory() as temp_dir:
            factory = DeadNewPageFactory()
            service = PublisherService(Path(temp_dir) / "workspace", browser_factory=factory)

            service.open_login("account-one", "douyin")
            service.open_login("account-one", "douyin")

            self.assertEqual(len(factory.calls), 2)
            self.assertTrue(factory.sessions[0].closed)
            service.close()

    def test_rejects_symlinked_account_profile(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            profiles = root / "workspace" / "publisher-profiles"
            outside = root / "outside-profile"
            profiles.mkdir(parents=True)
            outside.mkdir()
            (profiles / "account-one").symlink_to(outside, target_is_directory=True)
            service = PublisherService(root / "workspace", browser_factory=RecordingBrowserFactory())

            with self.assertRaisesRegex(PublisherError, "账号资料路径不安全"):
                service.open_login("account-one", "douyin")

    def test_fill_task_calls_selected_adapter_and_stops_for_manual_review(self):
        class RecordingAdapter:
            platform = "douyin"
            login_url = "https://login.example/"
            publish_url = "https://publish.example/editor"

            def __init__(self) -> None:
                self.calls: list[tuple[dict, dict]] = []

            def login_state(self, page: FakePage) -> str:
                return "logged_in"

            def fill(self, page: FakePage, draft: dict, assets: dict) -> None:
                self.calls.append((draft, assets))

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            assets = self._assets(root)
            adapter = RecordingAdapter()
            factory = RecordingBrowserFactory()
            service = PublisherService(
                root / "workspace",
                browser_factory=factory,
                adapters={"douyin": adapter},
            )

            created = service.start_fill(
                "account-one", "script-1", "douyin", {"title": "一个标题"}, assets
            )
            task = self._wait_for_terminal(service, created["taskId"])

            self.assertEqual(task["status"], "waiting_for_review")
            self.assertEqual(task["manualReviewUrl"], adapter.publish_url)
            self.assertEqual(adapter.calls[0][0], {"title": "一个标题"})
            self.assertEqual(
                Path(adapter.calls[0][1]["video"]["path"]).parent,
                (root / "workspace" / "publisher-task-assets" / created["taskId"]).resolve(),
            )
            self.assertEqual(Path(adapter.calls[0][1]["video"]["path"]).name, "video.mp4")
            self.assertFalse(factory.sessions[0].closed)
            self.assertNotIn("cookie", repr(task).lower())

    def test_fill_task_keeps_manual_review_when_an_adapter_reports_cover_warnings(self):
        """某张封面未完成时保留审核页，并把缺失槽位告知用户。"""
        class WarningAdapter:
            platform = "channels"
            login_url = "https://login.example/"
            publish_url = "https://publish.example/editor"

            def login_state(self, page: FakePage) -> str:
                return "logged_in"

            def fill(self, page: FakePage, draft: dict, assets: dict) -> list[str]:
                return ["分享卡片封面未完成"]

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            assets = self._assets(root)
            service = PublisherService(
                root / "workspace",
                browser_factory=RecordingBrowserFactory(),
                adapters={"channels": WarningAdapter()},
            )

            created = service.start_fill("account-one", "script-1", "channels", {}, assets)
            task = self._wait_for_terminal(service, created["taskId"])
            service.close()

            self.assertEqual(task["status"], "waiting_for_review")
            self.assertEqual(task["manualReviewUrl"], "https://publish.example/editor")
            self.assertIn("分享卡片封面未完成", task["message"])
            self.assertIn("检查并手动发布", task["message"])

    def test_fill_tasks_can_run_concurrently(self):
        class BlockingAdapter:
            platform = "douyin"
            login_url = "https://login.example/"
            publish_url = "https://publish.example/editor"

            def __init__(self) -> None:
                self.barrier = threading.Barrier(2, timeout=2)
                self.completed = 0

            def login_state(self, page: FakePage) -> str:
                return "logged_in"

            def fill(self, page: FakePage, draft: dict, assets: dict) -> None:
                self.barrier.wait()
                self.completed += 1

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first_assets = self._assets(root, "script-1")
            second_assets = self._assets(root, "script-2")
            adapter = BlockingAdapter()
            executor = ThreadPoolExecutor(max_workers=2)
            service = PublisherService(
                root / "workspace",
                browser_factory=RecordingBrowserFactory(),
                adapters={"douyin": adapter},
                executor=executor,
            )
            try:
                first = service.start_fill("account-one", "script-1", "douyin", {}, first_assets)
                second = service.start_fill("account-two", "script-2", "douyin", {}, second_assets)
                first_done = self._wait_for_terminal(service, first["taskId"])
                second_done = self._wait_for_terminal(service, second["taskId"])
            finally:
                executor.shutdown(wait=True)

            self.assertEqual(adapter.completed, 2)
            self.assertEqual({first_done["status"], second_done["status"]}, {"waiting_for_review"})
            self.assertNotEqual(first["taskId"], second["taskId"])

    def test_queued_fill_uses_snapshot_when_same_script_assets_are_resaved(self):
        class PausedExecutor:
            def __init__(self) -> None:
                self.call = None
                self.future = Future()

            def submit(self, fn, *args, **kwargs):
                self.call = (fn, args, kwargs)
                return self.future

            def run(self) -> None:
                fn, args, kwargs = self.call
                try:
                    self.future.set_result(fn(*args, **kwargs))
                except Exception as exc:
                    self.future.set_exception(exc)

        class ReadingAdapter:
            platform = "douyin"
            login_url = "https://login.example/"
            publish_url = "https://publish.example/editor"

            def __init__(self) -> None:
                self.uploaded_video = b""

            def fill(self, page: FakePage, draft: dict, assets: dict) -> None:
                self.uploaded_video = Path(assets["video"]["path"]).read_bytes()

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            first_source = root / "first.mp4"
            second_source = root / "second.mp4"
            first_source.write_bytes(b"first version")
            second_source.write_bytes(b"second version")
            store = PublishAssetsStore(workspace, root / "downloads")
            first_assets = store.save("script-1", first_source, None, None, {})
            executor = PausedExecutor()
            adapter = ReadingAdapter()
            service = PublisherService(
                workspace,
                browser_factory=RecordingBrowserFactory(),
                adapters={"douyin": adapter},
                executor=executor,
            )

            created = service.start_fill("account-one", "script-1", "douyin", {}, first_assets)
            second_assets = store.save("script-1", second_source, None, None, {})
            executor.run()
            task = self._wait_for_terminal(service, created["taskId"])

            self.assertEqual(task["status"], "waiting_for_review")
            self.assertEqual(adapter.uploaded_video, b"first version")
            self.assertEqual((workspace / second_assets["video"]["path"]).read_bytes(), b"second version")
            service.close()

    def test_waiting_for_review_retains_snapshot_until_dismissal(self):
        class PathRecordingAdapter:
            platform = "douyin"
            login_url = "https://login.example/"
            publish_url = "https://publish.example/editor"

            def __init__(self) -> None:
                self.video_path = Path()

            def fill(self, page: FakePage, draft: dict, assets: dict) -> None:
                self.video_path = Path(assets["video"]["path"])

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            assets = self._assets(root)
            adapter = PathRecordingAdapter()
            service = PublisherService(
                root / "workspace",
                browser_factory=RecordingBrowserFactory(),
                adapters={"douyin": adapter},
            )

            created = service.start_fill("account-one", "script-1", "douyin", {}, assets)
            task = self._wait_for_terminal(service, created["taskId"])

            self.assertEqual(task["status"], "waiting_for_review")
            self.assertEqual(adapter.video_path.read_bytes(), b"video")
            service.dismiss_task(created["taskId"])
            self.assertFalse(adapter.video_path.exists())
            service.close()

    def test_prepare_script_deletion_blocks_active_fill_and_discards_terminal_snapshot(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            service = PublisherService(root / "workspace")
            active = PublishTask(task_id="active-task", account_id="account", script_id="script-1", platform="douyin", status="running")
            terminal = PublishTask(
                task_id="terminal-task", account_id="account", script_id="script-1", platform="douyin",
                status="waiting_for_review", terminal_at=service._monotonic(),
            )
            snapshot = service._task_asset_dir(terminal.task_id, create=True)
            (snapshot / "video.mp4").write_bytes(b"video")
            service._snapshot_task_ids.add(terminal.task_id)
            service._tasks[active.task_id] = active
            service._tasks[terminal.task_id] = terminal

            with self.assertRaisesRegex(PublisherError, "仍在进行"):
                service.prepare_script_deletion("script-1")
            self.assertTrue(snapshot.exists())

            service._tasks.pop(active.task_id)
            service.prepare_script_deletion("script-1")

            self.assertNotIn(terminal.task_id, service._tasks)
            self.assertFalse(snapshot.exists())
            service.close()

    def test_prepare_script_move_blocks_manual_review_without_cleaning_task_assets(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            service = PublisherService(root / "workspace")
            review = PublishTask(
                task_id="review-task", account_id="account", script_id="script-1", platform="douyin",
                status="waiting_for_review", terminal_at=service._monotonic(),
            )
            snapshot = service._task_asset_dir(review.task_id, create=True)
            (snapshot / "video.mp4").write_bytes(b"video")
            service._snapshot_task_ids.add(review.task_id)
            service._tasks[review.task_id] = review

            with self.assertRaisesRegex(PublisherError, "完成或取消"):
                service.prepare_script_move("script-1")

            self.assertIn(review.task_id, service._tasks)
            self.assertTrue(snapshot.exists())
            service.close()

    def test_prepare_script_move_blocks_queued_and_running_fills(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for status in ("queued", "running"):
                with self.subTest(status=status):
                    service = PublisherService(root / f"workspace-{status}")
                    active = PublishTask(
                        task_id=f"{status}-task", account_id="account", script_id="script-1", platform="douyin", status=status
                    )
                    service._tasks[active.task_id] = active

                    with self.assertRaisesRegex(PublisherError, "完成或取消"):
                        service.prepare_script_move("script-1")

                    self.assertIn(active.task_id, service._tasks)
                    service.close()

    def test_snapshot_is_not_reclaimed_while_platform_upload_may_still_be_underway(self):
        """The task owns its upload input until the review is explicitly dismissed."""
        class BlockingAdapter:
            platform = "douyin"
            login_url = "https://login.example/"
            publish_url = "https://publish.example/editor"

            def __init__(self) -> None:
                self.started = threading.Event()
                self.release = threading.Event()
                self.video_path = Path()

            def fill(self, page: FakePage, draft: dict, assets: dict) -> None:
                self.video_path = Path(assets["video"]["path"])
                self.started.set()
                self.release.wait(2)
                self.video_path.read_bytes()

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            assets = self._assets(root)
            adapter = BlockingAdapter()
            service = PublisherService(
                root / "workspace",
                browser_factory=RecordingBrowserFactory(),
                adapters={"douyin": adapter},
            )

            created = service.start_fill("account-one", "script-1", "douyin", {}, assets)
            self.assertTrue(adapter.started.wait(1))
            self.assertTrue(adapter.video_path.is_file())
            adapter.release.set()
            task = self._wait_for_terminal(service, created["taskId"])

            self.assertEqual(task["status"], "waiting_for_review")
            self.assertTrue(adapter.video_path.is_file())
            service.dismiss_task(created["taskId"])
            self.assertFalse(adapter.video_path.exists())
            service.close()

    def test_expired_terminal_task_closes_review_page_and_removes_record(self):
        """Terminal review pages and task records cannot grow without a finite bound."""
        clock = FakeClock()
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            assets = self._assets(root)
            factory = RecordingBrowserFactory()
            service = PublisherService(
                root / "workspace",
                browser_factory=factory,
                monotonic=clock,
                task_retention_seconds=30,
            )
            created = service.start_fill("account-one", "script-1", "douyin", {}, assets)
            task = self._wait_for_terminal(service, created["taskId"])
            review_page = factory.sessions[0].review_pages[0]
            snapshot_path = (
                root
                / "workspace"
                / "publisher-task-assets"
                / created["taskId"]
                / "video.mp4"
            )

            self.assertEqual(task["status"], "waiting_for_review")
            self.assertFalse(review_page.closed)
            self.assertEqual(snapshot_path.read_bytes(), b"video")
            clock.advance(31)
            with self.assertRaisesRegex(PublisherError, "不存在"):
                service.get_task(created["taskId"])

            self.assertTrue(review_page.closed)
            self.assertFalse(snapshot_path.exists())
            self.assertNotIn(created["taskId"], service._tasks)
            service.close()

    def test_dismiss_terminal_task_closes_review_page_and_removes_record(self):
        """Explicit review completion must release the page and task immediately."""
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            assets = self._assets(root)
            factory = RecordingBrowserFactory()
            service = PublisherService(root / "workspace", browser_factory=factory)
            created = service.start_fill("account-one", "script-1", "douyin", {}, assets)
            self._wait_for_terminal(service, created["taskId"])
            review_page = factory.sessions[0].review_pages[0]

            dismissed = service.dismiss_task(created["taskId"])

            self.assertEqual(dismissed, {"taskId": created["taskId"], "status": "dismissed"})
            self.assertTrue(review_page.closed)
            with self.assertRaisesRegex(PublisherError, "不存在"):
                service.get_task(created["taskId"])
            service.close()

    def test_terminal_task_cleanup_is_atomically_claimed(self):
        """Dismissal and TTL cleanup must not both own the same retained snapshot."""
        first_cleanup_started = threading.Event()
        second_cleanup_started = threading.Event()
        call_lock = threading.Lock()
        cleanup_calls = 0
        real_rmtree = shutil.rmtree

        def controlled_rmtree(path):
            nonlocal cleanup_calls
            with call_lock:
                cleanup_calls += 1
                call_number = cleanup_calls
            if call_number == 1:
                first_cleanup_started.set()
                second_cleanup_started.wait(0.25)
                return real_rmtree(path)
            second_cleanup_started.set()
            raise RuntimeError("snapshot cleanup had two concurrent owners")

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            assets = self._assets(root)
            service = PublisherService(root / "workspace", browser_factory=RecordingBrowserFactory())
            created = service.start_fill("account-one", "script-1", "douyin", {}, assets)
            self._wait_for_terminal(service, created["taskId"])
            snapshot_path = (
                root
                / "workspace"
                / "publisher-task-assets"
                / created["taskId"]
                / "video.mp4"
            )

            errors = []
            with patch("app.publisher.shutil.rmtree", side_effect=controlled_rmtree):
                with ThreadPoolExecutor(max_workers=2) as executor:
                    first = executor.submit(service._discard_terminal_task, created["taskId"])
                    self.assertTrue(first_cleanup_started.wait(1))
                    second = executor.submit(service._discard_terminal_task, created["taskId"])
                    for future in (first, second):
                        try:
                            future.result(timeout=1)
                        except Exception as exc:
                            errors.append(exc)

            self.assertEqual(errors, [])
            self.assertFalse(snapshot_path.exists())
            self.assertNotIn(created["taskId"], service._tasks)
            service.close()

    def test_fill_exception_is_sanitized_in_logs_and_public_task(self):
        """Adapter diagnostics belong in logs, while secrets and details stay private."""
        class FailingAdapter:
            platform = "douyin"
            login_url = "https://login.example/"
            publish_url = "https://publish.example/editor"

            def fill(self, page: FakePage, draft: dict, assets: dict) -> None:
                raise RuntimeError("upload exploded cookie=session-secret token=token-secret")

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            assets = self._assets(root)
            service = PublisherService(
                root / "workspace",
                browser_factory=RecordingBrowserFactory(),
                adapters={"douyin": FailingAdapter()},
            )

            with self.assertLogs("app.publisher", level=logging.ERROR) as captured:
                created = service.start_fill("account-one", "script-1", "douyin", {}, assets)
                task = self._wait_for_terminal(service, created["taskId"])
            snapshot_path = (
                root
                / "workspace"
                / "publisher-task-assets"
                / created["taskId"]
                / "video.mp4"
            )

            logs = "\n".join(captured.output)
            self.assertEqual(task["status"], "failed")
            self.assertFalse(snapshot_path.exists())
            self.assertEqual(task["message"], "自动填充失败，请重试。")
            self.assertIn(created["taskId"], logs)
            self.assertIn("platform=douyin", logs)
            self.assertIn("RuntimeError", logs)
            self.assertNotIn("session-secret", logs)
            self.assertNotIn("token-secret", logs)
            self.assertNotIn("exploded", task["message"])
            service.close()

    @staticmethod
    def _wait_for_terminal(service: PublisherService, task_id: str) -> dict:
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            task = service.get_task(task_id)
            if task["status"] in {"waiting_for_review", "failed"}:
                return task
            time.sleep(0.01)
        raise AssertionError("publish task did not finish")


if __name__ == "__main__":
    unittest.main()
