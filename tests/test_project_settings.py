"""项目设置接口：接口配置只暴露状态、定位按账号隔离。

这里全程替换 app.main 的 load_settings / save_settings，避免测试写到仓库里的 .env。
"""
from __future__ import annotations

import unittest
import re
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.text_service import TextServiceError
from app.main import app
from app.settings import AppSettings
from app.workspace import DEFAULT_ACCOUNT_PROFILE, WorkspaceStore

INDEX_FILE = Path("static/index.html")
STYLES_FILE = Path("static/styles.css")


class FakeTextClient:
    """记录验证请求用的密钥，并按需抛出失败。"""

    verified: list[str] = []
    error: TextServiceError | None = None

    def __init__(self, api_key: str):
        self.api_key = api_key

    async def verify_api_key(self, **_kwargs) -> None:
        type(self).verified.append(self.api_key)
        if type(self).error is not None:
            raise type(self).error


class ProjectSettingsEndpointTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.store = WorkspaceStore(root / "workspace", root / "downloads")
        self.account = self.store.create_account("杰", "both")
        self.settings = AppSettings()
        FakeTextClient.verified = []
        FakeTextClient.error = None

    def tearDown(self):
        self.temp_dir.cleanup()

    def _patch(self):
        return (
            patch("app.main.workspace_store", self.store),
            patch("app.main.load_settings", lambda *a, **k: self.settings),
            patch("app.main.save_settings", self._save),
            patch("app.main.TextClient", FakeTextClient),
        )

    def _save(self, values, _env_file=None):
        """模拟 save_settings：只覆盖显式提交的字段，并记下来供断言。"""
        self.saved_updates.append(values.model_dump(exclude_unset=True))
        merged = self.settings
        self.settings = merged

    def test_interface_view_reports_status_without_leaking_the_key(self):
        self.saved_updates = []
        self.settings = AppSettings()
        workspace, loads, saves, client = self._patch()

        with workspace, loads, saves, client:
            with TestClient(app) as http:
                response = http.get("/api/project-settings")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertNotIn("text-default", payload)
        self.assertNotIn("creation", payload)
        from app.runtime import PLATFORM_ORIGIN
        self.assertEqual(payload["workbench"]["baseUrl"], PLATFORM_ORIGIN)
        self.assertNotIn("sk-secret-value", response.text)

    def test_empty_supplier_key_is_rejected(self):
        with TestClient(app) as http:
            response = http.put("/api/project-settings", json={"text_serviceApiKey": ""})
        self.assertEqual(response.status_code, 422)

    def test_retired_key_endpoint_never_reveals_stored_key(self):
        self.settings = AppSettings()
        workspace, loads, saves, client = self._patch()
        with workspace, loads, saves, client, TestClient(app) as http:
            response = http.get("/api/project-settings/model/key")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("sk-secret-value", response.text)

    def test_retired_key_endpoint_is_unavailable(self):
        with TestClient(app) as http:
            response = http.get("/api/project-settings/model/key")
            cross = http.get("/api/project-settings/model/key", headers={"origin": "https://example.invalid"})
        self.assertEqual(response.status_code, 404)
        self.assertIn(cross.status_code, (403, 404))


    def test_supplier_key_write_is_rejected_without_saving(self):
        self.saved_updates = []
        workspace, loads, saves, client = self._patch()
        with workspace, loads, saves, client, TestClient(app) as http:
            response = http.put("/api/project-settings", json={"text_serviceApiKey": "sk-new"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.saved_updates, [])

    def test_retired_model_test_never_verifies_or_saves(self):
        self.saved_updates = []
        workspace, loads, saves, client = self._patch()
        with workspace, loads, saves, client, TestClient(app) as http:
            for key in ("sk-typed", ""):
                response = http.post("/api/project-settings/model/test", json={"apiKey": key})
                self.assertEqual(response.status_code, 404)
        self.assertEqual(FakeTextClient.verified, [])
        self.assertEqual(self.saved_updates, [])

    def test_retired_model_test_does_not_contact_unavailable_provider(self):
        workspace, loads, saves, client = self._patch()
        FakeTextClient.error = TextServiceError("model_unavailable", "失败原因")
        with workspace, loads, saves, client, TestClient(app) as http:
            response = http.post("/api/project-settings/model/test", json={"apiKey": "sk-typed"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "Not Found")
        self.assertEqual(FakeTextClient.verified, [])


    def test_legacy_creation_endpoints_are_retired_without_network_or_saving(self):
        self.saved_updates = []
        workspace, loads, saves, client = self._patch()
        with workspace, loads, saves, client, TestClient(app) as http:
            for path in ("key", "status"):
                response = http.get("/api/project-settings/creation/" + path)
                self.assertEqual(response.status_code, 410)
            response = http.post("/api/project-settings/creation/test", json={"apiKey": "legacy"})
            self.assertEqual(response.status_code, 410)
            response = http.put("/api/project-settings", json={"creationApiKey": "legacy"})
            self.assertEqual(response.status_code, 422)
            response = http.put("/api/project-settings", json={})
            self.assertEqual(response.status_code, 410)
        self.assertEqual(self.saved_updates, [])

    def test_positioning_round_trip_is_scoped_to_one_account(self):
        other = self.store.create_account("另一个账号", "douyin")
        with patch("app.main.workspace_store", self.store):
            with TestClient(app) as http:
                initial = http.get(f"/api/accounts/{self.account['id']}/positioning")
                saved = http.put(
                    f"/api/accounts/{self.account['id']}/positioning",
                    json={"businessPositioning": "卖课程", "targetAudience": "新手"},
                )
                reloaded = http.get(f"/api/accounts/{self.account['id']}/positioning")
                untouched = http.get(f"/api/accounts/{other['id']}/positioning")

        # 首次读取返回占位文案，但标记为尚未完善，页面按空展示。
        self.assertFalse(initial.json()["hasPositioning"])
        self.assertIn("待完善", initial.json()["profile"]["businessPositioning"])
        self.assertEqual(saved.status_code, 200)
        self.assertTrue(saved.json()["hasPositioning"])
        self.assertEqual(reloaded.json()["profile"]["businessPositioning"], "卖课程")
        self.assertEqual(reloaded.json()["profile"]["targetAudience"], "新手")
        self.assertFalse(untouched.json()["hasPositioning"], "定位按账号隔离")
        self.assertEqual(reloaded.json()["maxLength"], 2000)

    def test_positioning_rejects_overlong_text_and_unknown_accounts(self):
        with patch("app.main.workspace_store", self.store):
            with TestClient(app) as http:
                too_long = http.put(
                    f"/api/accounts/{self.account['id']}/positioning",
                    json={"businessPositioning": "定" * 2001, "targetAudience": ""},
                )
                unknown = http.put(
                    "/api/accounts/not-a-real-account/positioning",
                    json={"businessPositioning": "x", "targetAudience": ""},
                )

        self.assertEqual(too_long.status_code, 400)
        self.assertIn("2000", too_long.json()["detail"]["message"])
        self.assertEqual(unknown.status_code, 400)
        # 超长不截断：档案保持占位，没有被写入半截内容。
        profile = self.store.read_account_positioning(self.account["id"])
        self.assertEqual(profile["businessPositioning"], DEFAULT_ACCOUNT_PROFILE["businessPositioning"])


class ProjectSettingsPageTest(unittest.TestCase):
    """项目设置页的结构契约：入口位置、占位禁用、Tab 与表单同属一张卡片。"""

    @classmethod
    def setUpClass(cls):
        with TestClient(app) as http:
            cls.page = http.get("/").text
        cls.styles = STYLES_FILE.read_text(encoding="utf-8")

    def test_sidebar_footer_shows_the_signed_in_account_beside_the_collapse_button(self):
        footer = self.page[self.page.index('class="sidebar-footer'):self.page.index("</aside>")]
        self.assertIn('id="accountIdentity"', footer)
        self.assertIn('id="toggleAccountSidebar"', footer)
        self.assertLess(
            footer.index('id="accountIdentity"'),
            footer.index('id="toggleAccountSidebar"'),
            "账号入口在左、收起按钮在右",
        )
        # 收起态两个入口仍在：外层留一份居中排布，账户入口不随折叠消失。
        self.assertIn(".tool-layout.is-account-collapsed .account-sidebar .sidebar-footer", self.styles)
        self.assertIn(".sidebar-footer #toggleAccountSidebar { display: none; }", self.styles)

    def test_project_settings_moved_into_the_account_card(self):
        start = self.page.index('id="accountPopover"')
        card = self.page[start:self.page.index("</dialog>", start)]
        self.assertIn('data-sub-action="open-account"', card)
        gear = re.search(r'<button id="projectSettingsButton"[^>]*>', card).group(0)
        self.assertIn('data-workspace-module="settings"', gear)
        self.assertIn('aria-label="记忆管理"', gear)
        self.assertIn('title="记忆管理"', gear)
        # 侧栏底部不再保留第二个设置齿轮。
        sidebar = self.page[self.page.index('class="sidebar-footer'):self.page.index("</aside>")]
        self.assertNotIn("projectSettingsButton", sidebar)

    def test_account_page_and_its_scripts_are_wired(self):
        self.assertIn('id="accountContent"', self.page)
        self.assertIn('class="account-page"', self.page)
        self.assertRegex(self.page, r'/static/standalone-shell\.js\?v=[^"\']+')
        self.assertRegex(self.page, r'/static/subscription\.css\?v=[^"\']+')
        self.assertIn('id="subscriptionModal"', self.page)
        styles = Path("static/subscription.css").read_text(encoding="utf-8")
        self.assertIn("#accountPopover", styles)
        self.assertIn("#subscriptionModal", styles)
        navigation = Path("static/workspace-navigation.js").read_text(encoding="utf-8")
        self.assertIn("account: '账户与订阅'", navigation)
        self.assertIn("accountContent.hidden = !isAccount", navigation)

    def test_ledger_release_label_reads_as_refunded(self):
        """积分明细按任务显示一行：全额解冻的文案是「已退还」，不能退回「已释放」。"""
        script = Path("static/subscription.js").read_text(encoding="utf-8")
        self.assertIn('release: ["已退还"', script)
        self.assertNotIn("已释放", script)

    def test_demo_hints_are_off_until_the_mode_is_confirmed(self):
        """通路未知时不能假定是 mock，否则真实环境（例如会话过期）下会误显示
        「当前为模拟环境」这类演示文案。默认必须是空，且不得回退成 mock。"""
        script = Path("static/subscription.js").read_text(encoding="utf-8")
        self.assertIn('mode: "",', script)
        self.assertNotIn('mode: "mock",', script)
        self.assertNotIn('overview.mode || "mock"', script)

    def test_plan_cards_are_independent_modules(self):
        """套餐移入全屏弹窗后继续继承独立白卡样式。"""
        script = Path("static/subscription.js").read_text(encoding="utf-8")
        self.assertIn("(plans ? ' plans-body' : '')", script)
        styles = Path("static/subscription.css").read_text(encoding="utf-8")
        self.assertIn(".plans-body .plan-card { background:var(--am-panel); }", styles)
        self.assertIn("#accountListModal.account-plans-modal", styles)

    def test_purchase_modal_follows_the_confirmed_design(self):
        """确认版的购买弹框是 摘要卡 + 支付方式 + 实付栏；
        退回成通用四格明细网格就不对了。"""
        script = Path("static/subscription.js").read_text(encoding="utf-8")
        start = script.index("function purchaseModal")
        block = script[start:script.index("function paymentSuccessModal", start)]
        for token in ['class="buy-summary"', 'class="payment-methods"', 'class="pay-total"',
                      'id="subPayAgree"', "data-sub-action=\"pay-submit\""]:
            self.assertIn(token, block)
        self.assertNotIn("detail-grid", block)
        styles = Path("static/subscription.css").read_text(encoding="utf-8")
        for token in [".buy-summary", ".payment-methods", ".pay-total", ".success-icon", ".center"]:
            self.assertIn(token, styles)

    def test_settings_module_is_registered_and_its_scripts_are_loaded(self):
        self.assertIn('id="settingsContent"', self.page)
        self.assertRegex(self.page, r'/static/settings\.js\?v=[^"\']+')
        self.assertRegex(self.page, r'/static/workspace-navigation\.js\?v=[^"\']+')
        self.assertRegex(self.page, r'/static/styles\.css\?v=[^"\']+')

    def test_memory_landing_and_positioning_dialog(self):
        self.assertNotIn('data-project-settings-tab=', self.page)
        self.assertIn('id="projectSettingsOpenPositioning"', self.page)
        self.assertIn('<dialog id="positioningModal"', self.page)
        self.assertIn('id="positioningModalScope"', self.page)
        panel = re.search(r'<div id="projectSettingsPanelMemory"[^>]*>', self.page).group(0)
        self.assertNotIn('hidden', panel)
        self.assertNotIn('role="tabpanel"', panel)

    def test_key_configuration_is_gone_from_the_settings_page(self):
        """四类能力都改走创作服务平台：页面不再出现任何密钥或接口配置入口。"""
        for removed in (
            "projectSettingsTabServices", "projectSettingsPanelServices", "projectSettingsScope",
            "projectSettingsCreationKey", "projectSettingsModelKey", "projectSettingsSaveServices",
        ):
            self.assertNotIn(removed, self.page, removed)
        self.assertNotIn("接口配置", self.page)
        self.assertNotIn("API Key", self.page)
        # 前端脚本也不再读写这些入口。
        script = Path("static/settings.js").read_text(encoding="utf-8")
        for removed in ("/api/project-settings", "projectSettingsCreationKey", "projectSettingsModelKey"):
            self.assertNotIn(removed, script, removed)

    def test_memory_tab_sits_right_of_positioning_and_owns_its_panel(self):
        """记忆管理直接展示，无需栏目切换。"""
        self.assertIn("管理当前工作台的记忆存储与写作记忆", self.page)
        panel = re.search(r'<div id="projectSettingsPanelMemory"[^>]*>(?P<body>.*?)\n              </div>', self.page, re.DOTALL)
        assert panel is not None
        body = panel.group("body")
        for element_id in (
            "projectSettingsMemoryPath", "projectSettingsMemoryChoose", "projectSettingsMemoryStatus",
            "projectSettingsMemoryOpenFolder", "projectSettingsMemoryWorkspace", "projectSettingsMemorySave",
            "projectSettingsMemoryCounts", "projectSettingsMemoryFilters", "projectSettingsMemoryList",
            "projectSettingsMemoryEmpty", "projectSettingsMemoryRefresh",
        ):
            self.assertIn(f'id="{element_id}"', body, element_id)
        self.assertIn("记忆存储", body)
        self.assertIn("我的记忆", body)
        self.assertIn("记忆以 Markdown 文件保存，可用任意文本编辑器修改；下次生成时会读取最新内容。", body)
        self.assertIn("已启用的写作偏好自动用于生成，爆款文案按篇选择参考。", body)
        # 记忆管理默认显示，不再依赖栏目切换。
        self.assertNotIn("hidden", re.search(r'<div id="projectSettingsPanelMemory"[^>]*>', self.page).group(0))
        # 记忆只来自采纳待确认经验，页面上不提供手工新增入口。
        self.assertNotIn("新增记忆", body)
        self.assertNotIn("projectSettingsMemoryAdd", self.page)

    def test_memory_subtitle_matches_the_store_section_spacing(self):
        """「我的记忆」的计数行与「记忆存储」的说明文字同级同款，间距由同一套规则控制。"""
        store = re.search(r'<section class="project-settings-service project-settings-memory-storage"[^>]*aria-labelledby="projectSettingsMemoryStoreTitle"[^>]*>(?P<body>.*?)</section>', self.page, re.DOTALL)
        listing = re.search(r'<section class="project-settings-service"[^>]*aria-labelledby="projectSettingsMemoryListTitle"[^>]*>(?P<body>.*?)</section>', self.page, re.DOTALL)
        assert store is not None and listing is not None

        # 两个副标题都是紧跟在 service-head 之后的直接子节点：
        # 计数行不能藏在筛选行里，否则会被更高的筛选胶囊撑出额外空白。
        self.assertRegex(
            store.group("body"),
            r'</div>\s*<p class="project-settings-service-note">每个工作台独立保存记忆',
        )
        self.assertRegex(
            listing.group("body"),
            r'</div>\s*<p id="projectSettingsMemoryCounts" class="project-settings-service-note">',
        )
        self.assertIn('class="project-settings-memory-bar"', listing.group("body"))
        # 筛选行在计数行之后，两者不能同处一个 flex 行。
        self.assertLess(
            listing.group("body").index("projectSettingsMemoryCounts"),
            listing.group("body").index("project-settings-memory-bar"),
        )

        self.assertIn(".project-settings-memory-bar {", self.styles)
        self.assertNotIn(".project-settings-memory-summary", self.styles)

    def test_memory_toggle_is_a_sliding_switch(self):
        """启停用滑动开关：checkbox 仍是状态载体，轨道负责视觉。"""
        self.assertIn(".project-settings-memory-switch {", self.styles)
        self.assertIn(
            ".project-settings-memory-toggle > input:checked + .project-settings-memory-switch::after { transform: translateX(14px); }",
            self.styles,
        )
        settings_script = Path("static/settings.js").read_text(encoding="utf-8")
        self.assertIn('toggleTrack.className = "project-settings-memory-switch"', settings_script)
        # 弹窗里的启用项也用同一套开关，不再出现原生勾选框样式。
        modal = re.search(r'<div id="memoryModal"[^>]*>(?P<body>.*?)\n      </div>', self.page, re.DOTALL)
        assert modal is not None
        self.assertIn('class="project-settings-memory-switch"', modal.group("body"))
        self.assertNotIn("monitor-check", modal.group("body"))

    def test_memory_save_button_sits_at_the_end_of_its_row(self):
        """「保存目录」单独靠右：状态与打开入口在左组，按钮在行尾。"""
        row = re.search(r'<div class="project-settings-actions project-settings-memory-actions-row">(?P<body>.*?)</div>\s*<p class="project-settings-hint project-settings-memory-note">记忆以 Markdown', self.page, re.DOTALL)
        assert row is not None
        body = row.group("body")
        self.assertIn('class="project-settings-memory-links"', body)
        links = re.search(r'<div class="project-settings-memory-links">(?P<body>.*?)</div>', body, re.DOTALL)
        assert links is not None
        for element_id in (
            "projectSettingsMemoryStatus", "projectSettingsMemoryOpenFolder",
        ):
            self.assertIn(f'id="{element_id}"', links.group("body"), element_id)
        # 保存按钮留在左组之外，由它自己占住行尾。
        self.assertNotIn("projectSettingsMemorySave", links.group("body"))
        self.assertIn('id="projectSettingsMemorySave"', body)

        self.assertIn(".project-settings-memory-actions-row { justify-content: space-between; }", self.styles)
        self.assertIn(
            ".project-settings-memory-actions-row > .am-primary-action { margin-left: auto; }",
            self.styles,
        )
        links_rule = re.search(r"\.project-settings-memory-links \{(?P<body>.*?)\n\}", self.styles, re.DOTALL)
        assert links_rule is not None
        self.assertIn("flex-wrap: wrap;" , links_rule.group("body"))
        self.assertIn("min-width: 0;", links_rule.group("body"))

    def test_memory_editor_avoids_native_select_and_keeps_draft_guard(self):
        """编辑弹窗保留内容与启停字段，不修改分类，并保护未保存的目录草稿。"""
        modal = re.search(r'<div id="memoryModal"[^>]*>(?P<body>.*?)\n      </div>', self.page, re.DOTALL)
        assert modal is not None
        body = modal.group("body")
        for element_id in (
            "memoryModalName",
            "memoryModalBody", "memoryModalEnabled", "memoryModalSave", "memoryModalCancel",
        ):
            self.assertIn(f'id="{element_id}"', body, element_id)
        self.assertNotIn("<select", body)
        for removed in ("memoryModalCategoryPreference", "memoryModalCategoryExperience",
                        "memoryModalCategoryReferenceCopy", "memoryModalScopeStructure",
                        "memoryModalScopeContent", "memoryModalScopeBoth"):
            self.assertNotIn(f'id="{removed}"', body)

        settings_script = Path("static/settings.js").read_text(encoding="utf-8")
        self.assertIn("memoryDirectoryDirty()", settings_script)
        self.assertIn("记忆文件夹路径还有未保存的修改", settings_script)
        self.assertIn('api("/api/memory-settings/choose"', settings_script)
        self.assertIn('api("/api/memory-settings/open"', settings_script)

    def test_service_blocks_use_hairlines_instead_of_nested_boxes(self):
        self.assertIn(
            ".project-settings-service + .project-settings-service {\n  border-top: 1px solid var(--am-line);\n}",
            self.styles,
        )
        service_rule = re.search(r"\.project-settings-service,\n\.project-settings-field \{(?P<body>.*?)\n\}", self.styles, re.DOTALL)
        self.assertIsNotNone(service_rule)
        self.assertNotIn("border", service_rule.group("body"))
        self.assertNotIn("box-shadow", service_rule.group("body"))

    def test_positioning_fields_and_footer_have_no_separator_lines(self):
        """账号定位的「商业定位 / 面向人群」之间和底栏上方都不画 1px 横线，只靠留白分隔。"""
        self.assertNotIn(".project-settings-field + .project-settings-field", self.styles)
        footer = re.search(r"\.project-settings-footer \{(?P<body>.*?)\n\}", self.styles, re.DOTALL)
        assert footer is not None
        self.assertNotIn("border", footer.group("body"))

    def test_configured_badge_uses_the_success_color(self):
        self.assertIn(".project-settings-badge.is-configured {\n  background: rgba(36, 138, 90, 0.1);\n  color: var(--am-green, #248a5a);\n}", self.styles)
        # 未配置与占位徽标仍是中性灰，不能一起变绿。
        badge = re.search(r"\.project-settings-badge \{(?P<body>.*?)\n\}", self.styles, re.DOTALL)
        self.assertIn("color: var(--am-muted);", badge.group("body"))

    def test_result_messages_use_success_and_warning_semantic_colors(self):
        # 通过用设计系统的绿色，连接受阻用橙色，避免两种结果看起来一样。
        self.assertIn(".project-settings-message.is-success { color: var(--am-green, #248a5a); }", self.styles)
        self.assertIn(".project-settings-message.is-warning { color: var(--am-orange, #a8641f); }", self.styles)

    def test_settings_typography_scales_without_touching_shared_tokens(self):
        # 主标题只在设置页头部放大，共享的 .am-section-title 保持原样。
        self.assertIn(".project-settings-head > .am-section-title { font-size: 20px; }", self.styles)
        shared = Path("ui-design-standard/apple-minimal.css").read_text(encoding="utf-8")
        self.assertIn(".am-section-title {\n  margin: 0;\n  color: var(--am-text);\n  font-size: 1.08rem;", shared)
        # 服务标题与定位标签放大；接口配置的「API Key」标签维持小号，避免和服务名抢层级。
        self.assertIn(".project-settings-service-title {\n  margin: 0;\n  font-size: 17px;", self.styles)
        self.assertIn(".project-settings-field > .project-settings-field-label { font-size: 17px; }", self.styles)
        self.assertIn(".project-settings-field-label {\n  color: var(--am-text);\n  font-size: 13px;", self.styles)

    def test_positioning_textareas_remain_borderless_without_a_focus_shadow(self):
        rule = re.search(r"\.project-settings-textarea \{(?P<body>.*?)\n\}", self.styles, re.DOTALL)
        self.assertIsNotNone(rule)
        self.assertIn("border: 0;", rule.group("body"))
        self.assertNotIn("border: 1px", rule.group("body"))
        focus = re.search(r"\.project-settings-textarea:focus-visible \{(?P<body>.*?)\n\}", self.styles, re.DOTALL)
        self.assertIn("box-shadow: none;", focus.group("body"))

    def test_positioning_fields_carry_the_documented_hints(self):
        self.assertIn("你提供什么、解决什么问题、如何变现", self.page)
        self.assertIn("内容讲给谁听，他们需要什么", self.page)
        for element_id in ("projectSettingsBusinessPositioning", "projectSettingsAudience"):
            tag = re.search(rf'<textarea id="{element_id}"[^>]*>', self.page).group(0)
            self.assertIn('class="project-settings-textarea"', tag)


class SubscriptionStyleContractTest(unittest.TestCase):
    """确认版的样式不能被静默丢在抽取环节。

    抽取 static/subscription.css 时用了类名白名单，白名单没覆盖到的规则不会报错，
    只会在页面上悄悄消失——额度标签的三档配色和表格横向滚动都这样丢过一次。
    这里直接拿确认版对照正式样式表：确认版出现的每个 class，正式表里都得有定义，
    除非在下方的显式清单里登记过。
    """

    # 有意不在正式页面出现的 class，每条都写清楚原因。
    ALLOWED_DROPS = {
        "account-user",  # 右上角账号与退出入口已移入左下角账号卡片
        "status",        # 状态标签改用共享组件 am-status
        "pending",       # 同上，.status 的修饰类
        "processing",    # 同上
        "closed",        # 同上
        "pagination",    # 分页改用监控模块的 monitor-pager
        "collapsed",     # 预览外壳的收起态，正式页用 is-account-collapsed
        "account-switcher-chevron",  # 工作台切换入口已移除右侧箭头，保留 Logo 和账号名称
        # 以下为预览页专用外壳
        "subscription-preview",
        "preview-bar",
        "preview-shell",
        "preview-toast",
        "bar-note",
    }

    @staticmethod
    def _class_tokens(css: str) -> set[str]:
        """取样式表里的 class 名。

        直接扫描整个文件而不切选择器：媒体查询里嵌套的规则同样要算进来，
        否则会把只在断点里定义的 class 误判成缺失。
        """
        return set(re.findall(r"\.([A-Za-z][A-Za-z0-9_-]*)", css))

    def test_every_confirmed_class_still_has_a_style(self):
        preview = Path("tests/fixtures/subscription/preview.css").read_text(encoding="utf-8")
        confirmed = self._class_tokens(preview)
        self.assertIn("tier-0", confirmed, "确认版应当有额度标签配色")

        # 正式页面加载的三张样式表，任一有定义即可。
        real = set()
        for path in ("static/subscription.css", "static/styles.css",
                     "ui-design-standard/apple-minimal.css"):
            real |= self._class_tokens(Path(path).read_text(encoding="utf-8"))

        missing = sorted(name for name in confirmed - real if name not in self.ALLOWED_DROPS)
        self.assertEqual(missing, [], f"确认版有这些 class，正式样式表里没有定义：{missing}")

    def test_removed_switcher_chevron_is_not_used_by_the_live_page(self):
        page = Path("static/index.html").read_text(encoding="utf-8")
        self.assertNotIn("account-switcher-chevron", page)


if __name__ == "__main__":
    unittest.main()
