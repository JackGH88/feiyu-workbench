import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

from app.main import app


class ElementCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.elements = {}
        self.text_by_id = {}

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        self.stack.append(attributes)
        element_id = attributes.get("id")
        if element_id:
            self.elements[element_id] = {
                "tag": tag,
                "attributes": attributes,
                "parent_class": self.stack[-2].get("class", "") if len(self.stack) > 1 else "",
                "ancestor_ids": [item["id"] for item in self.stack[:-1] if item.get("id")],
            }

    def handle_startendtag(self, tag, attrs):
        attributes = dict(attrs)
        element_id = attributes.get("id")
        if element_id:
            self.elements[element_id] = {
                "tag": tag,
                "attributes": attributes,
                "parent_class": self.stack[-1].get("class", "") if self.stack else "",
                "ancestor_ids": [item["id"] for item in self.stack if item.get("id")],
            }

    def handle_endtag(self, tag):
        if self.stack:
            self.stack.pop()

    def handle_data(self, data):
        for attributes in reversed(self.stack):
            element_id = attributes.get("id")
            if element_id:
                self.text_by_id[element_id] = self.text_by_id.get(element_id, "") + data
                break


class DownloadPageLayoutTest(unittest.TestCase):
    def test_publish_asset_status_is_available_for_temporary_messages(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        self.assertIn("hidden", page.elements["publishAssetsStatus"]["attributes"])
        self.assertEqual(page.elements["publishAssetsStatus"]["attributes"]["aria-live"], "polite")
        self.assertNotIn('<header class="publish-assets-heading">', response.text)

    def test_workspace_stays_hidden_until_bootstrap_finishes(self):
        page = Path("static/index.html").read_text(encoding="utf-8")
        script = Path("static/app.js").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn('<body class="is-app-loading">', page)
        self.assertIn("body.is-app-loading .tool-layout", stylesheet)
        self.assertIn("visibility: hidden", stylesheet)
        self.assertIn("async function bootstrapWorkspace()", script)
        self.assertIn('document.body?.classList?.remove?.("is-app-loading")', script)

    def test_title_stage_sits_between_split_and_cover_with_dual_platform_publish_draft_controls(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)
        html = response.text
        script = Path("static/app.js").read_text(encoding="utf-8")
        styles = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertLess(html.index('data-stage="split"'), html.index('data-stage="title"'))
        self.assertLess(html.index('data-stage="title"'), html.index('data-stage="cover"'))
        self.assertIn("titleStage", page.elements)
        self.assertIn("douyinTitleCandidateList", page.elements)
        self.assertIn("channelsTitleCandidateList", page.elements)
        self.assertIn("titlePromptModal", page.elements)
        for element_id in (
            "publishDouyinTitleInput", "publishDouyinDescriptionInput",
            "publishChannelsShortTitleInput", "publishChannelsDescriptionInput",
            "publishDouyinTitleCount", "publishChannelsShortTitleCount",
            "restoreDouyinSelectedTitleButton", "restoreChannelsSelectedTitleButton",
        ):
            self.assertIn(element_id, page.elements)
        self.assertNotIn("publishDouyinDraftHint", page.elements)
        self.assertNotIn("publishChannelsDraftHint", page.elements)
        self.assertEqual(page.elements["publishDouyinTitleInput"]["attributes"]["maxlength"], "30")
        self.assertEqual(page.elements["publishChannelsShortTitleInput"]["attributes"]["maxlength"], "16")
        self.assertEqual(page.elements["publishDouyinTitleCount"]["attributes"]["aria-hidden"], "true")
        self.assertEqual(page.elements["publishChannelsShortTitleCount"]["attributes"]["aria-hidden"], "true")
        self.assertEqual(page.elements["publishDouyinTitleCount"]["parent_class"], "publish-title-input-shell")
        self.assertEqual(page.elements["publishChannelsShortTitleCount"]["parent_class"], "publish-title-input-shell")
        self.assertNotIn("publishDouyinTopicsInput", page.elements)
        self.assertNotIn("publishChannelsTopicsInput", page.elements)
        self.assertIn("/title-state", script)
        self.assertIn("/title-generate", script)
        self.assertIn("/title-selection", script)
        self.assertIn("/publish-draft", script)
        self.assertIn("restore-selected-title", script)
        self.assertIn(".title-platform-groups", styles)
        self.assertIn(".publish-workbench", styles)
        self.assertIn(".title-candidate-card", styles)

    def test_title_stage_actions_use_compact_borderless_buttons(self):
        with TestClient(app) as client:
            response = client.get("/")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        actions_rule = re.search(
            r"\.title-stage-actions \.am-secondary-action,\n"
            r"\.title-stage-actions \.am-primary-action \{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )

        self.assertIn('id="titlePromptSettingsButton" class="workspace-text-action" type="button" hidden>配置提示词</button>', response.text)
        self.assertIn('id="titlePromptModalTitle" class="modal-title">配置标题提示词</h2>', response.text)
        self.assertIsNotNone(actions_rule)
        self.assertIn("min-height: 36px", actions_rule.group("body"))
        self.assertIn("padding: 0 14px", actions_rule.group("body"))
        self.assertIn("border-width: 0", actions_rule.group("body"))
        self.assertIn("font-size: 0.82rem", actions_rule.group("body"))

    def test_title_stage_keeps_source_details_separate_from_both_platform_candidate_groups(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)
        html = response.text

        self.assertEqual(html.count('id="titleContentPanel" class="title-source-panel"'), 1)
        self.assertIn("titleSourceDetails", page.elements)
        self.assertNotIn('class="title-candidates-panel"', html)
        self.assertNotIn('id="titleCandidatesHeading"', html)
        self.assertLess(html.index('id="titleSourceName"'), html.index('id="douyinTitleCandidateList"'))
        self.assertLess(html.index('id="douyinTitleCandidateList"'), html.index('id="channelsTitleCandidateList"'))
        self.assertIn("titleSourceDetails", page.elements["titleSourceName"]["ancestor_ids"])
        self.assertIn("titleSourceDetails", page.elements["titleSourceTopics"]["ancestor_ids"])
        self.assertIn("titleContentPanel", page.elements["douyinTitleCandidateList"]["ancestor_ids"])
        self.assertIn("titleContentPanel", page.elements["channelsTitleCandidateList"]["ancestor_ids"])
        self.assertEqual(page.elements["douyinTitleCandidateList"]["attributes"]["aria-label"], "选择抖音标题候选")
        self.assertEqual(page.elements["channelsTitleCandidateList"]["attributes"]["aria-label"], "选择视频号标题候选")
        self.assertIn('id="douyinTitleCandidatesHeading">抖音', html)
        self.assertIn('id="channelsTitleCandidatesHeading">视频号', html)
        self.assertIn('id="douyinTitleGroup" class="title-platform-group"', html)
        self.assertIn('id="channelsTitleGroup" class="title-platform-group"', html)

    def test_title_content_panel_uses_the_requested_flat_white_surface(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        panel_rule = re.search(r"\.title-source-panel \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(panel_rule)
        self.assertIn("border: 0", panel_rule.group("body"))
        self.assertIn("border-radius: 0", panel_rule.group("body"))
        self.assertIn("padding: 0", panel_rule.group("body"))
        self.assertIn("background: #fff", panel_rule.group("body"))

    def test_selected_title_candidate_remains_borderless(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        selected_rule = re.search(r"\.title-candidate-card\.is-selected \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(selected_rule)
        self.assertIn("border: 0", selected_rule.group("body"))
        self.assertIn("background: transparent", selected_rule.group("body"))
        self.assertNotIn("box-shadow", selected_rule.group("body"))

    def test_account_delete_modal_card_is_borderless_without_changing_other_modal_cards(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        delete_modal_rule = re.search(r"\.account-delete-modal \.modal-card \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(delete_modal_rule)
        self.assertIn("border: 0", delete_modal_rule.group("body"))

    def test_title_prompt_modal_card_is_borderless_without_changing_other_modal_cards(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        title_modal_rule = re.search(r"#titlePromptModal \.modal-card \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(title_modal_rule)
        self.assertIn("border: 0", title_modal_rule.group("body"))

    def test_account_hold_hides_the_card_and_evenly_fills_the_row_with_actions(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        edit_rule = re.search(r"\.account-record-edit \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        delete_rule = re.search(r"\.account-record-delete \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        record_rule = re.search(r"\.account-record-row\.is-delete-revealed \.account-record \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        reveal_rule = re.search(r"\.account-record-row\.is-delete-revealed \.account-record-edit,\n\.account-record-row\.is-delete-revealed \.account-record-delete \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(edit_rule)
        self.assertIsNotNone(delete_rule)
        self.assertIsNotNone(record_rule)
        self.assertIsNotNone(reveal_rule)
        self.assertIn("height: 60px", delete_rule.group("body"))
        # The edit affordance rests on the shared control fill and darkens on hover,
        # so it no longer needs the hover token as its resting fill.
        self.assertIn("background: var(--am-control)", edit_rule.group("body"))
        edit_hover_rule = re.search(
            r"\.account-record-edit:hover,\n\.account-record-edit:focus-visible \{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )
        self.assertIsNotNone(edit_hover_rule)
        self.assertIn("background: var(--am-soft-2)", edit_hover_rule.group("body"))
        self.assertIn(".account-record-delete {\n  background: #c84b4b;", stylesheet)
        self.assertIn("width: 0", record_rule.group("body"))
        self.assertIn("opacity: 0", record_rule.group("body"))
        self.assertIn("pointer-events: none", record_rule.group("body"))
        self.assertIn("flex: 1 1 0", reveal_rule.group("body"))
        self.assertIn(".account-record-row.is-delete-revealed .account-record-edit {\n  margin-left: 0;", stylesheet)
        self.assertIn(".account-record-row.is-delete-revealed .account-record-delete {\n  margin-left: 8px;", stylesheet)
        self.assertIn("account-delete-hold-ring", stylesheet)
        self.assertNotIn(".account-action-menu", stylesheet)

    def test_title_candidates_scroll_inside_the_single_desktop_panel_without_changing_mobile_flow(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        source_panel_rule = re.search(r"\.title-source-panel \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        candidate_groups_rule = re.search(r"\.title-platform-groups \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        mobile_blocks = []
        for media in re.finditer(r"@media \(max-width: 760px\) \{", stylesheet):
            depth = 1
            end = media.end()
            while depth and end < len(stylesheet):
                depth += (stylesheet[end] == "{") - (stylesheet[end] == "}")
                end += 1
            mobile_blocks.append(stylesheet[media.end():end - 1])
        mobile_css = "\n".join(mobile_blocks)

        self.assertNotIn(".title-stage-grid", stylesheet)
        self.assertNotIn(".title-candidates-panel", stylesheet)
        self.assertIsNotNone(source_panel_rule)
        self.assertIn("display: grid", source_panel_rule.group("body"))
        self.assertIn("grid-template-rows: auto minmax(0, 1fr)", source_panel_rule.group("body"))
        self.assertIn("min-height: 0", source_panel_rule.group("body"))
        self.assertIsNotNone(candidate_groups_rule)
        self.assertNotIn("grid-row", candidate_groups_rule.group("body"))
        self.assertIn("overflow-y: auto", candidate_groups_rule.group("body"))
        self.assertIn("min-height: 0", candidate_groups_rule.group("body"))
        self.assertIn(".title-platform-groups {\n    overflow: visible", mobile_css)

    def test_title_source_spacing_and_platform_heading_divider(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        topics_rule = re.search(r"\.title-source-topics \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        heading_divider = re.search(r"\.title-platform-heading::after \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(topics_rule)
        self.assertIn("margin: 3px 0 20px", topics_rule.group("body"))
        self.assertIsNotNone(heading_divider)
        self.assertIn("height: 1px", heading_divider.group("body"))

    def test_inline_title_editor_keeps_the_heading_metrics_so_editing_does_not_shift_layout(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        input_rule = re.search(r"\.workspace-title-input \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(input_rule)
        self.assertIn("font-size: 1.08rem", input_rule.group("body"))
        self.assertIn("line-height: 1.2", input_rule.group("body"))

    def test_inline_title_editor_matches_heading_height_and_spans_available_width(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        input_rule = re.search(r"\.workspace-title-input \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        editor_rule = re.search(r"\.workspace-title-editor \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(input_rule)
        self.assertIn("width: 100%", input_rule.group("body"))
        self.assertNotIn("420px", input_rule.group("body"))
        self.assertIn("height: 1.296rem", input_rule.group("body"))
        self.assertIn("min-height: 0", input_rule.group("body"))
        self.assertIsNotNone(editor_rule)
        self.assertIn("flex: 1", editor_rule.group("body"))

    def test_publish_draft_editor_uses_a_borderless_surface(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        editor_rule = re.search(r"\.publish-draft-editor \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(editor_rule)
        self.assertIn("padding: 0", editor_rule.group("body"))
        self.assertIn("border: 0", editor_rule.group("body"))
        self.assertIn("background: #fff", editor_rule.group("body"))

    def test_publish_file_actions_do_not_draw_a_focus_border(self):
        """The video and cover file pickers must not add a one-pixel frame while their hidden file input is focused."""
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        file_action_rule = re.search(r"\.publish-file-action:focus-within \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(file_action_rule)
        self.assertIn("outline: none", file_action_rule.group("body"))
        self.assertNotIn("outline-offset", file_action_rule.group("body"))

    def test_publish_stage_uses_compact_content_height_and_keeps_mobile_flow_natural(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        publish_stage_rule = re.search(r"\.publish-stage \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        workbench_rule = re.search(r"\.publish-workbench \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        publish_description_rule = re.search(r"\.publish-draft-editor \.am-textarea \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        container_rule = re.search(
            r"@container publish-stage \(max-width: 860px\) \{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )
        mobile_blocks = []
        for media in re.finditer(r"@media \(max-width: 760px\) \{", stylesheet):
            depth = 1
            end = media.end()
            while depth and end < len(stylesheet):
                depth += (stylesheet[end] == "{") - (stylesheet[end] == "}")
                end += 1
            mobile_blocks.append(stylesheet[media.end():end - 1])
        mobile_css = "\n".join(mobile_blocks)

        self.assertIsNotNone(publish_stage_rule)
        self.assertIn("grid-template-rows: auto auto;", publish_stage_rule.group("body"))
        self.assertIn("align-self: start", publish_stage_rule.group("body"))
        self.assertIn("height: auto", publish_stage_rule.group("body"))
        self.assertIn("overflow: visible", publish_stage_rule.group("body"))
        # The rail collapses on the stage's own width, not the viewport's, because the
        # account rail can be collapsed independently.
        self.assertIn("container-name: publish-stage", publish_stage_rule.group("body"))
        self.assertIn("container-type: inline-size", publish_stage_rule.group("body"))
        self.assertIsNotNone(workbench_rule)
        self.assertIn("align-items: start", workbench_rule.group("body"))
        self.assertIn("grid-template-columns: minmax(0, 1fr) minmax(282px, 324px)", workbench_rule.group("body"))
        # Tabs and the draft occupy separate rows; the asset rail spans both.
        self.assertIn("grid-template-rows: auto auto;", workbench_rule.group("body"))
        workbench_child_rows = {
            ".publish-workbench > .publish-draft-tabs": "grid-row: 1;",
            ".publish-workbench > .publish-assets-panel": "grid-row: 1 / 3;",
            ".publish-workbench > .publish-draft-panels": "grid-row: 2;",
        }
        for selector, expected_row in workbench_child_rows.items():
            rule = re.search(re.escape(selector) + r" \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
            self.assertIsNotNone(rule, selector)
            self.assertIn(expected_row, rule.group("body"), selector)
        self.assertIsNotNone(container_rule)
        self.assertIn("grid-template-columns: minmax(0, 1fr);", container_rule.group("body"))
        self.assertIn("grid-column: 1;", container_rule.group("body"))
        self.assertIn("grid-row: auto;", container_rule.group("body"))
        self.assertIsNotNone(publish_description_rule)
        # Matches the 创作设置 要点 field height.
        self.assertIn("height: 120px", publish_description_rule.group("body"))
        self.assertIn("min-height: 120px", publish_description_rule.group("body"))
        mobile_publish_stage_rule = re.search(r"\.publish-stage \{(?P<body>.*?)\n  \}", mobile_css, re.DOTALL)
        self.assertIsNotNone(mobile_publish_stage_rule)
        self.assertIn("height: auto", mobile_publish_stage_rule.group("body"))
        self.assertIn("overflow: visible", mobile_publish_stage_rule.group("body"))

    def test_publish_description_fields_match_the_backend_2000_character_limit(self):
        with TestClient(app) as client:
            response = client.get("/")

        self.assertIn('id="publishDouyinDescriptionInput" class="am-textarea" maxlength="2000"', response.text)
        self.assertIn('id="publishChannelsDescriptionInput" class="am-textarea" maxlength="2000"', response.text)

    def test_publish_draft_platform_tabs_own_the_two_draft_panels(self):
        """The two 文案 panels share one slot, so each tab must control its own panel."""
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        for tab_id, panel_id in (
            ("publishDouyinDraftTab", "publishDouyinDraftPanel"),
            ("publishChannelsDraftTab", "publishChannelsDraftPanel"),
        ):
            self.assertIn(tab_id, page.elements)
            self.assertIn(panel_id, page.elements)
            tab = page.elements[tab_id]
            panel = page.elements[panel_id]
            self.assertIn("draft-mode-tab", tab["attributes"]["class"])
            self.assertEqual(tab["attributes"]["role"], "tab")
            self.assertEqual(tab["attributes"]["aria-controls"], panel_id)
            self.assertIn("publish-draft-editor", panel["attributes"]["class"])
            self.assertEqual(panel["attributes"]["role"], "tabpanel")
            self.assertEqual(panel["attributes"]["aria-labelledby"], tab_id)
        self.assertIn("publish-draft-tabs", page.elements["publishDouyinDraftTab"]["parent_class"])
        # Only one panel shows at a time; the 抖音 one is the default.
        self.assertIn("hidden", page.elements["publishChannelsDraftPanel"]["attributes"])
        self.assertNotIn("hidden", page.elements["publishDouyinDraftPanel"]["attributes"])
        # The tabs replace the old per-card headings, so the label is not printed twice.
        self.assertNotIn("publishDouyinHeading", page.elements)
        self.assertNotIn("publishChannelsHeading", page.elements)

    def test_title_stage_hides_the_empty_persistent_hint(self):
        script = Path("static/app.js").read_text(encoding="utf-8")

        self.assertIn("const titleHint = titleGenerationHintText();", script)
        self.assertIn("titleGenerationHint.hidden = !titleHint;", script)
        self.assertNotIn("选择一个候选标题后，可在发布阶段继续编辑。", script)

    def test_title_stage_uses_a_compact_hidden_hint_slot(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        stage_rule = re.search(r"\.title-stage \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        hint_rule = re.search(r"\.title-generation-hint \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        hidden_hint_rule = re.search(r"\.title-generation-hint\[hidden\] \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(stage_rule)
        self.assertIsNotNone(hint_rule)
        self.assertIsNotNone(hidden_hint_rule)
        self.assertIn("row-gap: 7px", stage_rule.group("body"))
        self.assertIn("min-height: 1.5em", hint_rule.group("body"))
        self.assertIn("display: block !important", hidden_hint_rule.group("body"))
        self.assertIn("min-height: 11px", hidden_hint_rule.group("body"))
        self.assertIn("visibility: hidden", hidden_hint_rule.group("body"))

    def test_split_v10_video_keeps_the_requested_equal_height_portrait_dimensions(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        editor_rule = re.search(r"\.editor \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        workbench_rule = re.search(r"\.workbench \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        video_rule = re.search(r"\.video \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(editor_rule)
        self.assertIsNotNone(workbench_rule)
        self.assertIsNotNone(video_rule)
        self.assertIn("display: flex", editor_rule.group("body"))
        self.assertIn("flex-direction: column", editor_rule.group("body"))
        self.assertIn("height: 100%", editor_rule.group("body"))
        self.assertIn("flex: 1 1 auto", workbench_rule.group("body"))
        self.assertIn("width: var(--split-video-width)", video_rule.group("body"))
        self.assertIn("height: var(--split-video-height)", video_rule.group("body"))
        self.assertIn("aspect-ratio: 9 / 16", video_rule.group("body"))
        self.assertNotIn("--split-body-height", stylesheet)
        self.assertIn("--split-video-width", workbench_rule.group("body"))

    def test_split_v10_horizontal_scrolling_is_not_global_and_supports_narrow_screens(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        workbench_rule = re.search(r"\.workbench \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        mobile_css = stylesheet.split("@media (max-width: 760px) {", maxsplit=1)[1]

        self.assertIsNotNone(workbench_rule)
        self.assertNotIn("overflow-x", workbench_rule.group("body"))
        self.assertNotIn("overscroll-behavior-inline", workbench_rule.group("body"))
        self.assertIn(".workbench {\n    overflow-x: auto", mobile_css)

    def test_split_v10_medium_editor_width_uses_stage_scoped_overflow(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        workspace_rule = re.search(r"\.workspace-content \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        split_stage_rule = re.search(r"#splitStage \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        container_marker = "@container split-editor (max-width: 940px) {"

        self.assertIsNotNone(workspace_rule)
        self.assertNotIn("container-name", workspace_rule.group("body"))
        self.assertNotIn("container-type", workspace_rule.group("body"))
        self.assertIsNotNone(split_stage_rule)
        self.assertIn("container-name: split-editor", split_stage_rule.group("body"))
        self.assertIn("container-type: inline-size", split_stage_rule.group("body"))
        self.assertIn(container_marker, stylesheet)
        container_css = stylesheet.split(container_marker, maxsplit=1)[1].split(
            "@media (max-width: 760px) {", maxsplit=1
        )[0]
        self.assertIn(".workbench {", container_css)
        self.assertIn("overflow-x: auto", container_css)
        self.assertIn("overscroll-behavior-inline: contain", container_css)

    def test_split_workbench_uses_the_approved_v10_structure_and_styles(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)
        styles = Path("static/styles.css").read_text(encoding="utf-8")
        script = Path("static/app.js").read_text(encoding="utf-8")

        self.assertIn("editor", page.elements["splitStage"]["attributes"]["class"])
        self.assertEqual(page.elements["splitWorkbench"]["attributes"]["class"], "workbench")
        self.assertEqual(page.elements["splitWorkbenchControls"]["attributes"]["class"], "visibility-controls")
        self.assertEqual(page.elements["splitVideoPanel"]["attributes"]["class"], "panel video-panel")
        self.assertEqual(page.elements["splitTranscriptPanel"]["attributes"]["class"], "panel source-panel")
        self.assertEqual(page.elements["splitTrack"]["parent_class"], "timeline")
        for expected in (
            "--split-editor-inset: 20px",
            ".editor",
            ".workbench",
            ".panel",
            ".caption time",
            ".caption.is-active",
            ".wave",
            "justify-content: space-between",
        ):
            self.assertIn(expected, styles)
        self.assertNotIn("split-v10-", response.text)
        self.assertNotIn("split-v10-", styles)
        self.assertNotIn("split-v10-", script)
        for demo_token in ("demoPlay", "demoPosition", "renderDemo"):
            self.assertNotIn(demo_token, script)
        self.assertNotRegex(
            styles,
            r"\.split-workbench-grid\s*\{[^}]*border:\s*1px solid #ebebeb",
        )

    def test_split_workbench_exposes_stable_empty_panels_and_motion_safe_styles(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        for element_id in (
            "splitStageButton", "splitWorkbench", "splitVideoPanel", "splitTranscriptPanel",
            "splitVideo", "splitTranscript",
            "splitTrack", "splitWaveform", "splitPlayhead", "splitPlaybackToggle",
            "toggleSplitVideo", "toggleSplitTranscript",
        ):
            self.assertIn(element_id, page.elements)
        self.assertIn("stageNavigator", page.elements["splitStageButton"]["ancestor_ids"])
        self.assertEqual(page.elements["splitPlaybackToggle"]["tag"], "button")
        self.assertEqual(page.elements["splitPlaybackToggle"]["attributes"]["aria-label"], "播放视频")
        self.assertEqual(page.elements["splitWorkbench"]["attributes"]["tabindex"], "0")

        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        for token in (
            "--split-editor-inset: 20px",
            ".playhead",
            "[hidden]",
            "@media (prefers-reduced-motion: reduce)",
        ):
            self.assertIn(token, stylesheet)

        script = Path("static/app.js").read_text(encoding="utf-8")
        for token in (
            "function renderSplitWorkbench",
            "function setSplitActiveTime",
            "function setSplitPanelVisible",
            "splitVideo.addEventListener(\"play\"",
            "splitTrack.addEventListener(\"pointerdown\"",
        ):
            self.assertIn(token, script)

    def test_split_runtime_binds_panels_through_the_v10_stable_ids(self):
        """Retired pre-v10 class lookups resolve to null in a real browser."""
        script = Path("static/app.js").read_text(encoding="utf-8")

        for panel_id in ("splitVideoPanel", "splitTranscriptPanel"):
            self.assertIn(f'document.querySelector("#{panel_id}")', script)
        for retired_selector in (".split-video-panel", ".split-transcript-panel", ".split-rewrite-panel"):
            self.assertNotIn(f'document.querySelector("{retired_selector}")', script)

    def test_selected_split_srt_uses_text_only_emphasis(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        caption_rule = re.search(
            r"\.caption p,\n"
            r"\.caption \.split-caption \{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )
        self.assertIsNotNone(caption_rule)
        for declaration in (
            "width: 100%", "border: 0", "color: #47474c",
            "text-align: left", "background: transparent",
        ):
            self.assertIn(declaration, caption_rule.group("body"))

        active_rule = re.search(
            r"\.caption\.is-active time,\n"
            r"\.caption\.is-active \.split-caption \{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )
        self.assertIsNotNone(active_rule)
        self.assertIn("color: #171719", active_rule.group("body"))
        self.assertIn("font-weight: 750", active_rule.group("body"))
        self.assertIn("background: transparent", active_rule.group("body"))

    def test_split_workbench_uses_scrollable_mobile_panels_and_a_real_waveform(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        mobile_css = stylesheet.split("@media (max-width: 760px) {", maxsplit=1)[1]

        self.assertIn("overflow-x: auto", mobile_css)
        self.assertIn("scroll-snap-type: inline proximity", mobile_css)
        self.assertIn(".wave", stylesheet)
        self.assertIn(".split-waveform-bar", stylesheet)
        self.assertNotIn("repeating-linear-gradient(90deg", stylesheet)

    def test_split_waveform_distributes_bars_across_the_full_track_width(self):
        """Without distributed free space, capped waveform bars collapse into a left-aligned cluster."""
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        waveform_rule = re.search(r"\.wave \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(waveform_rule)
        self.assertIn("right: 5px", waveform_rule.group("body"))
        self.assertIn("left: 76px", waveform_rule.group("body"))
        self.assertIn("display: flex", waveform_rule.group("body"))
        self.assertIn("justify-content: space-between", waveform_rule.group("body"))
        self.assertIn("flex: 1 1 0", stylesheet)

    def test_split_cards_keep_the_v10_card_treatment_without_changing_all_panels(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        transcript_card = re.search(r"#splitTranscriptPanel \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(transcript_card)
        for declaration in ("padding: 15px", "border: 1px solid #f5f5f5", "border-radius: 16px"):
            self.assertIn(declaration, transcript_card.group("body"))
        self.assertNotIn("#splitRewritePanel", stylesheet)
        self.assertIn("margin-top: 18px", stylesheet)

    def test_split_cards_keep_the_grid_alignment_without_negative_offsets(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertNotIn("@container split-editor (min-width: 941px)", stylesheet)
        self.assertNotIn("margin-left: -15px", stylesheet)
        self.assertNotIn("margin-left: -12px", stylesheet)

    def test_split_video_removes_its_empty_heading_row_and_matches_card_height(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn(".video-panel .panel-head {", stylesheet)
        self.assertIn("display: none", stylesheet.split(".video-panel .panel-head {", maxsplit=1)[1].split("}", maxsplit=1)[0])
        video_rule = re.search(r"\.video \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(video_rule)
        self.assertIn("height: var(--split-video-height)", video_rule.group("body"))
        self.assertIn("width: var(--split-video-width)", video_rule.group("body"))

    def test_split_transcript_is_manually_scrollable_without_changing_its_column(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        transcript_rule = re.search(r"(?m)^\.transcript \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(transcript_rule)
        self.assertIn("overflow-y: auto", transcript_rule.group("body"))
        self.assertIn("overflow-x: hidden", transcript_rule.group("body"))
        self.assertNotIn("overflow: hidden", transcript_rule.group("body"))
        self.assertIn("--split-video-width", stylesheet)
        self.assertIn(
            "grid-template-columns: var(--split-video-width) minmax(220px, 0.88fr) minmax(315px, 1.2fr)",
            stylesheet,
        )

    def test_split_stage_separator_starts_hidden_with_its_optional_button(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        self.assertIn("splitStageSeparator", page.elements)
        self.assertIn("hidden", page.elements["splitStageButton"]["attributes"])
        self.assertIn("hidden", page.elements["splitStageSeparator"]["attributes"])

    def test_split_panel_controls_stay_in_the_workbench_header_when_panels_are_hidden(self):
        """Putting a toggle inside its target panel makes a hidden panel impossible to restore."""
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        self.assertIn("splitWorkbenchControls", page.elements)
        for control_id in ("toggleSplitVideo", "toggleSplitTranscript"):
            self.assertIn("splitWorkbenchControls", page.elements[control_id]["ancestor_ids"])

        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        self.assertIn(".visibility-toggle {", stylesheet)
        self.assertIn("border: 0;", stylesheet)
        self.assertIn(".visibility-toggle[aria-pressed=\"false\"]", stylesheet)

    def test_split_right_panel_switches_between_the_srt_list_and_the_shared_structure(self):
        """A structure copy parked in the split stage must reuse the writing surface and stay switchable."""
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        script = Path("static/app.js").read_text(encoding="utf-8")

        self.assertEqual(page.elements["splitPanelTabs"]["attributes"]["role"], "tablist")
        for tab_id, panel_name in (("splitTranscriptTab", "transcript"), ("splitStructureTab", "structure")):
            tab = page.elements[tab_id]
            self.assertEqual(tab["tag"], "button")
            self.assertEqual(tab["attributes"]["role"], "tab")
            self.assertEqual(tab["attributes"]["data-split-panel-tab"], panel_name)
            self.assertIn("splitPanelTabs", tab["ancestor_ids"])
            self.assertIn("splitTranscriptPanel", tab["ancestor_ids"])
        self.assertEqual(page.elements["splitTranscriptTab"]["attributes"]["aria-selected"], "true")
        self.assertEqual(page.elements["splitStructureTab"]["attributes"]["aria-selected"], "false")

        for element_id in (
            "splitStructureActions", "splitStructureBody", "splitStructureEmpty",
            "splitStructurePromptButton",
            "splitStructureMemoryButton", "splitStructureGenerateButton",
        ):
            self.assertIn("splitTranscriptPanel", page.elements[element_id]["ancestor_ids"])
        self.assertIn("hidden", page.elements["splitStructureActions"]["attributes"])
        self.assertIn("hidden", page.elements["splitStructureBody"]["attributes"])
        self.assertIn("hidden", page.elements["splitStructureEmpty"]["attributes"])
        self.assertIn("disabled", page.elements["splitStructureMemoryButton"]["attributes"])
        self.assertEqual(page.elements["splitStructureBody"]["attributes"]["class"], "transcript write-structure")
        for button_id in (
            "splitStructurePromptButton",
            "splitStructureMemoryButton", "splitStructureGenerateButton",
        ):
            self.assertEqual(page.elements[button_id]["tag"], "button")
            self.assertIn("draft-action", page.elements[button_id]["attributes"]["class"])
        self.assertEqual(page.elements["splitStructureEmpty"]["attributes"]["class"], "write-panel-hint")
        # The structure is edited straight in the panel, so no edit-mode entry point remains.
        self.assertNotIn("splitStructureEditButton", page.elements)
        self.assertNotIn("writeStructureEditButton", page.elements)

        head_rule = re.search(r"(?m)^\.split-panel-head \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(head_rule)
        self.assertIn("flex-wrap: wrap", head_rule.group("body"))
        self.assertIn("min-height: 34px", head_rule.group("body"))
        tabs_rule = re.search(r"(?m)^\.split-panel-tabs \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(tabs_rule)
        self.assertIn("display: flex", tabs_rule.group("body"))
        shared_tab_rule = re.search(
            r"\.rewrite-prompt-template-tab,\n\.split-panel-tab \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL
        )
        self.assertIsNotNone(shared_tab_rule)
        for declaration in ("border: 0;", "border-radius: 8px;", "background: var(--am-soft-2);"):
            self.assertIn(declaration, shared_tab_rule.group("body"))
        self.assertIn('.split-panel-tab[aria-selected="true"]', stylesheet)
        self.assertIn("background: #1d1d1f;", stylesheet)
        # Pick the standalone pill rule, not the shared selector list above it.
        pill_rule = next(
            rule for rule in re.finditer(r"\.split-panel-tab \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
            if "border-radius: 999px" in rule.group("body")
        ) if "border-radius: 999px" in stylesheet else None
        self.assertIsNotNone(pill_rule)
        for declaration in ("display: inline-flex", "align-items: center", "justify-content: center", "border-radius: 999px"):
            self.assertIn(declaration, pill_rule.group("body"))
        self.assertIn("#writeStructure,\n#splitStructureBody {", stylesheet)
        # The structure renders as editable plain text instead of boxed modules
        # that need a separate edit mode.
        self.assertIn(".write-structure-input {", stylesheet)
        self.assertIn(".write-structure-input.is-name {", stylesheet)
        self.assertIn(".write-structure-status {", stylesheet)
        # The section number and the plain dash share one marker column, so the
        # title, purpose and key point lines all start on the same left edge.
        self.assertIn(".write-structure-marker {", stylesheet)
        self.assertIn(".write-structure-marker.is-bullet {", stylesheet)
        marker_rule = re.search(r"(?m)^\.write-structure-marker \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(marker_rule)
        for declaration in ("flex: 0 0 auto;", "width: 22px;", "text-align: center;"):
            self.assertIn(declaration, marker_rule.group("body"))
        self.assertNotIn("write-structure-prefix", stylesheet)
        script = Path("static/app.js").read_text(encoding="utf-8")
        self.assertNotIn("要点：", script)
        # A dash typed into the saved text is cleaned up once on load, because
        # the panel draws the dash itself.
        self.assertIn("function stripStructureDash(", script)
        self.assertIn("function structureMarkerNode(", script)
        self.assertNotIn(".write-structure-editor", stylesheet)

        for token in (
            "function renderSplitRightPanel(",
            "function applySplitRightPanel(",
            "function selectSplitPanelTab(",
            'visible: () => !splitStage.hidden && splitPanelTab === "structure"',
            "function renderWriteStructure(",
            "function flushStructureDraft(",
            "function scheduleStructureSave(",
            "function structureStatusText(",
            'splitStructureGenerateButton.addEventListener("click", () => openWritePromptModal("structure"))',
            'splitStructureMemoryButton.addEventListener("click", () => sinkWritingMemory("structure"))',
            'splitStructurePromptButton.addEventListener("click", () => openWritePromptSettings("structure"))',
        ):
            self.assertIn(token, script)

    def test_split_workbench_reflows_every_panel_combination_without_moving_the_track(self):
        """Removing a panel layout or track spanning rule leaves blank space or shifts the timeline."""
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn(
            "grid-template-columns: var(--split-video-width) minmax(220px, 0.88fr) minmax(315px, 1.2fr)",
            stylesheet,
        )
        for visible_panels in (
            "video transcript",
            "video",
            "transcript",
        ):
            self.assertIn(f'.workbench[data-visible-panels="{visible_panels}"]', stylesheet)
        for removed_panels in ("video rewrite", "transcript rewrite", "rewrite", "video transcript rewrite"):
            self.assertNotIn(f'.workbench[data-visible-panels="{removed_panels}"]', stylesheet)
        self.assertNotIn("splitWorkbench", page.elements["splitTrack"]["ancestor_ids"])
        self.assertEqual(page.elements["splitTrack"]["parent_class"], "timeline")

    def test_primary_actions_use_the_local_black_theme_override(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn("--am-accent: #1d1d1f", stylesheet)
        self.assertIn("--am-accent-rgb: 29, 29, 31", stylesheet)
        self.assertIn("--am-accent-soft: rgba(29, 29, 31, 0.11)", stylesheet)

    def test_page_uses_the_writing_agent_stylesheet_revision(self):
        page = Path("static/index.html").read_text(encoding="utf-8")

        # 监控模块带来了新的面板、选择器和分页样式，样式表版本随之提升。
        # 作品动态的日期按钮改成和「立即同步」同一套字重，样式表再提一次版本。
        # 编辑阶段的脚本标题改成按列宽换行，样式表再提一次版本。
        # 雷达模块带来了关注方向、分段控件和作品行样式，样式表再提一次版本。
        # 作品动态带来「数据监控」标签和点赞迷你曲线，样式表再提一次版本。
        # 拆解视频的结果卡片把文案与分析合并成一列，样式表随之提一次版本。
        # 同一个样式表有别的并行改动也在提版本号，所以这里只断言「带日期前缀的版本串」，
        # 免得两处改动互相覆盖同一个字符串。
        self.assertRegex(page, r"/static/styles\.css\?v=\d{8}-[a-z0-9-]+")

    def test_page_loads_versioned_scripts_before_navigation(self):
        from urllib.parse import urlsplit, parse_qs
        page = Path("static/index.html").read_text(encoding="utf-8")
        sources = re.findall(r'<script[^>]+src="([^"]+)"', page)
        paths = [urlsplit(src).path for src in sources]
        for name in ("app", "topics", "breakdown", "home", "monitor", "radar", "workspace-navigation"):
            path = f"/static/{name}.js"
            self.assertIn(path, paths)
            self.assertTrue(parse_qs(urlsplit(sources[paths.index(path)]).query).get("v"))
            self.assertTrue(Path(path.lstrip("/")).is_file())
        self.assertLess(paths.index("/static/radar.js"), paths.index("/static/workspace-navigation.js"))

    def test_page_uses_toast_instead_of_inline_failure_panels(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        self.assertEqual(response.status_code, 200)
        self.assertIn("toast", page.elements)
        self.assertNotIn("processingStatus", page.elements)
        self.assertNotIn("errorPanel", page.elements)

    def test_toast_renders_in_the_top_layer_above_modals(self):
        # 登录、订阅弹框由浏览器放进 top layer，提示文案必须同样进入 top layer，
        # 否则会被 ::backdrop 的模糊压暗（2026-09-28 反馈：登录框打开时的报错提示看不清）。
        page = Path("static/index.html").read_text(encoding="utf-8")
        self.assertIn('id="toast" class="am-toast" popover="manual"', page)

        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        rule = re.search(r"#toast\[popover\],\s*\n#previewToast\[popover\] \{(?P<body>[^}]*)\}", stylesheet)
        self.assertIsNotNone(rule, "提示文案需要补回被 UA 样式改写的浮层定位")
        self.assertIn("inset: auto;", rule.group("body"))
        self.assertIn("left: 50%;", rule.group("body"))

        script = Path("static/app.js").read_text(encoding="utf-8")
        self.assertIn("toast.showPopover()", script)
        self.assertIn('document.addEventListener("toggle"', script)

        preview_page = Path("tests/fixtures/subscription/index.html").read_text(encoding="utf-8")
        self.assertIn('id="previewToast" class="am-toast is-success" popover="manual"', preview_page)
        preview_script = Path("tests/fixtures/subscription/preview.js").read_text(encoding="utf-8")
        self.assertIn("el.showPopover()", preview_script)

    def test_share_input_relies_on_its_placeholder_without_a_field_label(self):
        with TestClient(app) as client:
            response = client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("粘贴内容", response.text)
        # 链接仿写 moved out of 新建脚本, so the link field now lives in 拆解视频 only.
        self.assertNotIn('id="shareText"', response.text)
        self.assertIn('id="breakdownShareInput"', response.text)

    def test_share_input_uses_a_transparent_surface_without_focus_ring(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn(".share-field .am-textarea:focus", stylesheet)
        self.assertIn("border-color: #ebebeb", stylesheet)
        self.assertIn("background: transparent", stylesheet)
        self.assertIn("box-shadow: none", stylesheet)

    def test_global_form_controls_keep_their_resting_surface_on_focus(self):
        """Focusing an input must not introduce a border, fill, or outer shadow."""
        stylesheet = Path("ui-design-standard/apple-minimal.css").read_text(encoding="utf-8")
        focus_rule = re.search(
            r"\.am-input:focus,\s*\.am-select:focus,\s*\.am-textarea:focus,\s*"
            r"\.am-field input:focus,\s*\.am-field select:focus,\s*"
            r"\.am-field textarea:focus \{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )

        self.assertIsNotNone(focus_rule)
        self.assertIn("border-color: transparent", focus_rule.group("body"))
        self.assertIn("background: var(--am-control)", focus_rule.group("body"))
        self.assertIn("outline: none", focus_rule.group("body"))
        self.assertIn("box-shadow: none", focus_rule.group("body"))

    def test_native_form_controls_do_not_show_a_focus_visible_outline(self):
        """The shared keyboard-focus treatment must not add a ring to form controls."""
        stylesheet = Path("ui-design-standard/apple-minimal.css").read_text(encoding="utf-8")
        page = Path("static/index.html").read_text(encoding="utf-8")
        focus_visible_rule = re.search(
            r"input:focus-visible,\s*select:focus-visible,\s*textarea:focus-visible "
            r"\{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )

        self.assertIsNotNone(focus_visible_rule)
        self.assertIn("outline: none", focus_visible_rule.group("body"))
        self.assertRegex(page, r'/ui-design-standard/apple-minimal\.css\?v=[^" ]+')

    def test_page_includes_separate_account_and_script_cards(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("saveRewriteDraft", page.elements)
        for element_id in (
            "accountSidebar", "accountList", "toggleAccountSidebar", "newAccountButton",
            "scriptSidebar", "scriptList", "newScriptButton",
        ):
            self.assertIn(element_id, page.elements)
        self.assertEqual(page.elements["accountSidebar"]["tag"], "aside")
        self.assertEqual(page.elements["scriptSidebar"]["tag"], "aside")
        self.assertNotIn("downloadForm", page.elements["accountList"]["ancestor_ids"])
        self.assertNotIn("downloadForm", page.elements["scriptList"]["ancestor_ids"])

    def test_script_workflow_status_controls_keep_cards_compact_and_accessible(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)
        script = Path("static/app.js").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        for element_id in ("scriptStatusFilterButton", "scriptStatusFilterMenu", "scriptWorkflowStatusButton", "scriptWorkflowStatusMenu"):
            self.assertIn(element_id, page.elements)
        self.assertLess(response.text.index('id="scriptWorkflowStatusButton"'), response.text.index('id="deleteScriptButton"'))
        self.assertIn("workflowStatus", script)
        self.assertIn("/workflow-status", script)
        self.assertIn("script-workflow-status-dot", script)
        self.assertIn(".script-workflow-status-dot", stylesheet)
        self.assertIn("width: 7px", stylesheet)
        self.assertIn('id="scriptStatusFilterMenu" class="script-status-menu cover-ratio-menu"', response.text)
        self.assertIn('id="scriptWorkflowStatusMenu" class="script-status-menu script-workflow-status-menu cover-ratio-menu"', response.text)
        self.assertEqual(response.text.count('class="script-status-option cover-ratio-option"'), 9)
        self.assertIn('id="scriptStatusFilterLabel"', response.text)
        self.assertIn('id="scriptWorkflowStatusLabel"', response.text)
        self.assertEqual(response.text.count('class="cover-ratio-chevron"'), 6)
        self.assertIn('option.setAttribute("aria-checked", String(option.dataset.scriptStatusFilter === scriptStatusFilter))', script)
        self.assertIn('option.setAttribute("aria-checked", String(option.dataset.workflowStatus === status))', script)
        self.assertIn('scriptStatusFilterLabel.textContent', script)
        self.assertIn('scriptWorkflowStatusLabel.textContent', script)
        self.assertEqual(response.text.count('class="script-status-option-dot'), 8)
        self.assertNotIn('data-script-status-filter="all" aria-checked="true"><span class="script-status-option-dot', response.text)
        self.assertIn("function wireScriptStatusMenuDismissal(control, menu)", script)
        self.assertIn('control.addEventListener("pointerleave", schedulePendingClose)', script)
        self.assertIn('menu.addEventListener("pointerenter", cancelPendingClose)', script)
        self.assertIn('window.setTimeout(() => {', script)
        self.assertIn('control.addEventListener("focusout"', script)
        self.assertIn(".script-status-option-dot", stylesheet)
        self.assertIn("--script-workflow-status-color", stylesheet)
        self.assertIn(".script-status-control.is-open::after", stylesheet)
        self.assertIn("top: 100%", stylesheet)
        self.assertIn("height: 8px", stylesheet)
        self.assertIn("width: 124px", stylesheet)
        self.assertIn("#scriptWorkflowStatusControl.is-open::after", stylesheet)
        workflow_button_rule = re.search(
            r"\.workspace-script-actions \{.*?\n\}\n\n"
            r"\.script-workflow-status-button \{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )
        self.assertIsNotNone(workflow_button_rule)
        self.assertIn("background: var(--am-control)", workflow_button_rule.group("body"))
        workflow_hover_rule = re.search(
            r"\.script-workflow-status-button:hover:not\(:disabled\),\n"
            r"\.script-workflow-status-button:focus-visible \{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )
        self.assertIsNotNone(workflow_hover_rule)
        self.assertIn("background: var(--am-soft-2)", workflow_hover_rule.group("body"))

    def test_workspace_script_move_control_lists_accounts_and_marks_the_current_owner(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)
        script = Path("static/app.js").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        for element_id in ("scriptMoveControl", "scriptMoveButton", "scriptMoveMenu"):
            self.assertIn(element_id, page.elements)
        self.assertLess(response.text.index('id="scriptWorkflowStatusButton"'), response.text.index('id="scriptMoveButton"'))
        self.assertLess(response.text.index('id="scriptMoveButton"'), response.text.index('id="deleteScriptButton"'))
        self.assertIn("function renderMoveScriptControl()", script)
        self.assertIn('data-move-account-id', script)
        self.assertIn("targetAccountId", script)
        self.assertIn('method: "PUT"', script)
        self.assertIn("function moveCurrentScript(targetAccountId)", script)
        self.assertIn(".script-move-button", stylesheet)
        self.assertIn(".script-move-option.is-current", stylesheet)
        move_button_rule = re.search(
            r"\.script-move-button \{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )
        self.assertIsNotNone(move_button_rule)
        self.assertIn("border: 0", move_button_rule.group("body"))
        self.assertNotIn("script-move-current-label", script)
        self.assertNotIn("script-move-current-label", stylesheet)

    def test_workspace_header_includes_the_six_stage_navigator(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        self.assertEqual(page.elements["stageNavigator"]["tag"], "nav")
        self.assertEqual(page.elements["stageNavigator"]["attributes"]["aria-label"], "脚本创作阶段")
        navigator = re.search(r'<nav id="stageNavigator".*?</nav>', response.text, re.DOTALL)
        self.assertIsNotNone(navigator)
        self.assertEqual(len(re.findall(r"<button\b", navigator.group(0))), 6)
        for element_id, stage in (
            ("editStageButton", "edit"),
            ("splitStageButton", "split"),
            ("writeStageButton", "write"),
            ("titleStageButton", "title"),
            ("coverStageButton", "cover"),
            ("publishStageButton", "publish"),
        ):
            self.assertEqual(page.elements[element_id]["tag"], "button")
            self.assertEqual(page.elements[element_id]["attributes"]["data-stage"], stage)
            self.assertIn("stageNavigator", page.elements[element_id]["ancestor_ids"])
        self.assertIn("coverStage", page.elements)
        self.assertIn("publishStage", page.elements)
        for element_id in (
            "scrollSyncButton", "saveRewriteDraftStatus", "generateRewritesButton",
        ):
            self.assertIn(element_id, page.elements)
        self.assertNotIn("GPT Image 2 已接入", response.text)
        self.assertNotIn("最终发布请在平台页面确认", response.text)
        self.assertNotIn("平台发布即将接入", response.text)

    def test_write_stage_exposes_structure_and_content_panels(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        navigator = re.search(r'<nav id="stageNavigator".*?</nav>', response.text, re.DOTALL).group(0)
        self.assertLess(navigator.index('data-stage="split"'), navigator.index('data-stage="write"'))
        self.assertLess(navigator.index('data-stage="write"'), navigator.index('data-stage="title"'))
        self.assertIn('>编写</button>', navigator)

        for element_id in (
            "writeStage", "writeWorkbench", "writeStructurePanel", "writeContentPanel",
            "writeStructure", "writeStructureEmpty", "writeStructureGenerateButton", "writeStructureMemoryButton",
            "writeContentDraft", "writeContentGenerating", "writeContentSaveState",
            "writeContentGenerateButton", "writeContentMemoryButton",
            "writeStructurePromptButton", "writeContentPromptButton",
            "writePromptModal", "writePromptModalTitle", "writePromptModalInput",
            "writePromptContextList",
            "writePromptAntiSimilarityRow", "writePromptAntiSimilarityInput",
            "saveWritePromptButton", "cancelWritePromptButton",
        ):
            self.assertIn(element_id, page.elements)

        self.assertEqual(page.elements["writeStructurePanel"]["attributes"]["data-id"], "structure")
        self.assertEqual(page.elements["writeContentPanel"]["attributes"]["data-id"], "content")
        self.assertIn("source-panel", page.elements["writeStructurePanel"]["attributes"]["class"])
        self.assertIn("draft-panel", page.elements["writeContentPanel"]["attributes"]["class"])
        self.assertEqual(page.elements["writeContentDraft"]["tag"], "textarea")
        self.assertEqual(page.elements["writePromptModalInput"]["tag"], "textarea")
        for element_id in (
            "writeStructureGenerateButton", "writeStructureMemoryButton",
            "writeContentGenerateButton", "writeContentMemoryButton",
            "writeStructurePromptButton", "writeContentPromptButton",
            "saveWritePromptButton", "cancelWritePromptButton",
        ):
            self.assertEqual(page.elements[element_id]["tag"], "button")
        self.assertIn("hidden", page.elements["writeStage"]["attributes"])
        self.assertIn("hidden", page.elements["writePromptModal"]["attributes"])

    def test_write_stage_wires_text_service_flash_endpoints_and_reuses_split_card_classes(self):
        page = Path("static/index.html").read_text(encoding="utf-8")
        script = Path("static/app.js").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn('const STAGE_ORDER = ["edit", "split", "write", "title", "cover", "publish"];', script)
        self.assertIn("function setWriteStageAvailable(", script)
        self.assertIn("function resetWritingStateForScript(", script)
        self.assertIn("function loadWritingStateForScript(", script)
        self.assertIn("function generateWritingNode(", script)
        self.assertIn("function sinkWritingMemory(", script)
        self.assertIn("function openWritePromptModal(", script)
        self.assertIn("/writing-state`", script)
        self.assertIn("/writing-generate`", script)
        self.assertIn("/writing-content`", script)
        self.assertIn("/writing-memory`", script)
        self.assertIn("writeStructureGenerateButton.addEventListener(\"click\", () => openWritePromptModal(\"structure\"))", script)
        self.assertIn("writeContentGenerateButton.addEventListener(\"click\", () => openWritePromptModal(\"content\"))", script)
        self.assertIn("writePromptAntiSimilarityInput.addEventListener(\"change\"", script)
        self.assertIn("antiSimilarity", script)
        self.assertIn('class="workbench write-workbench"', page)
        self.assertIn('id="writeStructurePanel" class="panel source-panel"', page)
        self.assertIn('id="writeContentPanel" class="panel draft-panel"', page)
        self.assertIn("#writeWorkbench {", stylesheet)
        self.assertIn("#writeStructurePanel {", stylesheet)
        self.assertIn("#writeContentPanel {", stylesheet)
        self.assertIn("#writeStructure::-webkit-scrollbar-thumb", stylesheet)
        self.assertIn("#writeContentPanel .draft::-webkit-scrollbar-thumb", stylesheet)
        self.assertIn(".write-prompt-toggle {", stylesheet)

    def test_write_prompt_modal_exposes_the_anti_similarity_toggle_for_script_content(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)
        script = Path("static/app.js").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        row = page.elements["writePromptAntiSimilarityRow"]
        checkbox = page.elements["writePromptAntiSimilarityInput"]
        self.assertEqual(row["tag"], "label")
        self.assertEqual(row["attributes"]["class"], "write-prompt-toggle")
        self.assertEqual(row["attributes"]["for"], "writePromptAntiSimilarityInput")
        # 该开关只作用于脚本内容环节，所以默认隐藏，由 JS 按环节切换。
        self.assertIn("hidden", row["attributes"])
        self.assertIn("writePromptModal", row["ancestor_ids"])
        self.assertEqual(checkbox["tag"], "input")
        self.assertEqual(checkbox["attributes"]["type"], "checkbox")
        self.assertIn("checked", checkbox["attributes"])
        self.assertEqual(checkbox["parent_class"], "write-prompt-toggle")
        self.assertIn("writePromptAntiSimilarityRow.hidden", script)
        self.assertIn("writePromptAntiSimilarityInput.checked", script)
        rule = re.search(r"\.write-prompt-toggle\[hidden\] \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(rule)
        self.assertIn("display: none", rule.group("body"))

    def test_cover_demo_exposes_creation_upload_and_result_regions(self):
        """Removing a cover region would leave the static demo unusable before its JS loads."""
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        for element_id in (
            "coverCreationRegion",
            "coverResultsRegion",
            "coverPromptInput",
            "coverUploadArea",
            "coverUploadPreview",
            "coverUploadPreviewImage",
            "coverUploadRemove",
            "coverFileInput",
            "coverSaveTemplateButton",
            "coverReferencePicker",
            "coverGenerateButton",
            "coverGenerationStatus",
            "coverResultList",
            "coverTemplateModal",
            "coverTemplateGrid",
            "coverTemplateNameModal",
            "coverTemplateNameInput",
            "confirmCoverTemplateSaveButton",
            "cancelCoverTemplateSaveButton",
            "coverTemplateCloseButton",
            "coverUploadThumbs",
            "coverMentionPopup",
            "coverMentionList",
            "coverRatioButton",
            "coverRatioMenu",
        ):
            self.assertIn(element_id, page.elements)

        self.assertEqual(page.elements["coverCreationRegion"]["tag"], "section")
        self.assertEqual(page.elements["coverResultsRegion"]["tag"], "section")
        self.assertEqual(page.elements["coverGenerateButton"]["tag"], "button")
        self.assertEqual(page.elements["coverUploadArea"]["tag"], "button")
        self.assertEqual(page.elements["coverFileInput"]["tag"], "input")
        self.assertEqual(page.elements["coverFileInput"]["attributes"].get("type"), "file")
        self.assertEqual(page.elements["coverFileInput"]["attributes"].get("accept"), "image/*")
        self.assertIn("hidden", page.elements["coverFileInput"]["attributes"])
        self.assertEqual(page.elements["coverSaveTemplateButton"]["tag"], "button")
        self.assertEqual(page.elements["coverSaveTemplateButton"]["attributes"].get("aria-haspopup"), "dialog")
        self.assertEqual(page.elements["coverTemplateNameInput"]["attributes"].get("maxlength"), "80")
        self.assertIn("hidden", page.elements["coverResultsRegion"]["attributes"])
        self.assertNotIn("coverModeStatus", page.elements)
        self.assertEqual(page.elements["coverGenerationStatus"]["attributes"].get("role"), "status")
        self.assertEqual(page.elements["coverGenerationStatus"]["attributes"].get("aria-live"), "polite")
        self.assertIn("hidden", page.elements["coverGenerationStatus"]["attributes"])
        self.assertIn("coverStage", page.elements["coverCreationRegion"]["ancestor_ids"])
        self.assertIn("coverStage", page.elements["coverResultsRegion"]["ancestor_ids"])

    def test_cover_result_cards_render_generated_images_with_ratio_geometry(self):
        """Result cards need real image support with portrait/landscape geometry."""
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        image_rule = re.search(r"\.cover-result-card \.cover-result-image \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        portrait_rule = re.search(r"\.cover-result-card\.is-portrait \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        landscape_rule = re.search(r"\.cover-result-card\.is-landscape \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(image_rule)
        self.assertIn("position: absolute", image_rule.group("body"))
        self.assertIn("object-fit: cover", image_rule.group("body"))
        self.assertIsNotNone(portrait_rule)
        self.assertIn("aspect-ratio: 3 / 4", portrait_rule.group("body"))
        self.assertIsNotNone(landscape_rule)
        self.assertIn("aspect-ratio: 4 / 3", landscape_rule.group("body"))

    def test_cover_prompt_actions_are_embedded_and_copy_is_minimal(self):
        """Moving actions out of the prompt box or restoring helper copy would break the approved compact layout."""
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        self.assertEqual(page.elements["coverPromptInput"]["tag"], "div")
        self.assertEqual(page.elements["coverPromptInput"]["attributes"].get("aria-label"), "封面提示词")
        self.assertEqual(page.elements["coverPromptInput"]["attributes"].get("contenteditable"), "true")
        self.assertEqual(page.elements["coverPromptInput"]["attributes"].get("role"), "textbox")
        self.assertEqual(page.elements["coverReferencePicker"]["parent_class"], "cover-prompt-secondary-actions")
        self.assertIn("coverRatioControl", page.elements)
        self.assertEqual(page.elements["coverRatioControl"]["parent_class"], "cover-prompt-secondary-actions")
        self.assertEqual(page.elements["coverRatioButton"]["parent_class"], "cover-ratio-control")
        self.assertEqual(page.elements["coverGenerateButton"]["parent_class"], "cover-prompt-actions")
        self.assertEqual(page.elements["coverReferencePicker"]["attributes"].get("aria-haspopup"), "dialog")
        self.assertNotIn(">参考图片</span>", response.text)
        self.assertNotIn(">提示词</span>", response.text)
        self.assertNotIn("也可以从预设模板中选择参考图。", response.text)
        self.assertNotIn("尚未选择参考图，将按提示词生成。", response.text)
        self.assertNotIn(">封面描述</h4>", response.text)
        self.assertNotIn(">等待生成</span>", response.text)
        self.assertNotIn("最多上传 5 张", response.text)
        self.assertIn("生成3:4", response.text)
        self.assertIn("生成4:3", response.text)
        self.assertIn("同时生成", response.text)

        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        region_rule = re.search(r"\.cover-region \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        prompt_rule = re.search(r"\.cover-prompt-shell \.am-textarea \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        grid_rule = re.search(r"\.cover-input-grid \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        input_main_rule = re.search(r"\.cover-input-main \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        upload_rule = re.search(r"\.cover-upload-area \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        actions_rule = re.search(r"\.cover-prompt-actions \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        upload_head_rule = re.search(r"\.cover-upload-head \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        demo_grid_rule = re.search(r"\.cover-demo-grid \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        result_list_rule = re.search(r"\.cover-result-list \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        empty_state_rule = re.search(r"\.cover-empty-state \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(region_rule)
        self.assertIsNotNone(prompt_rule)
        self.assertIsNotNone(grid_rule)
        self.assertIsNotNone(input_main_rule)
        self.assertIsNotNone(upload_rule)
        self.assertIsNotNone(actions_rule)
        self.assertIsNotNone(upload_head_rule)
        self.assertIsNotNone(demo_grid_rule)
        self.assertIsNotNone(result_list_rule)
        self.assertIsNotNone(empty_state_rule)
        self.assertIn("padding: 0", region_rule.group("body"))
        self.assertIn("border: 0", region_rule.group("body"))
        self.assertIn("height: 100%", prompt_rule.group("body"))
        self.assertIn("padding-bottom: 72px", prompt_rule.group("body"))
        self.assertIn("background: #fafafa", prompt_rule.group("body"))
        self.assertIn("border: 0", prompt_rule.group("body"))
        self.assertIn("align-items: stretch", grid_rule.group("body"))
        self.assertIn("grid-template-rows: minmax(0, 1fr)", input_main_rule.group("body"))
        self.assertIn("height: 100%", input_main_rule.group("body"))
        self.assertIn("grid-template-columns: clamp(132px, 9.6vw, 180px) minmax(0, 1fr)", grid_rule.group("body"))
        self.assertIn("aspect-ratio: 3 / 4", upload_rule.group("body"))
        self.assertIn("border: 0", upload_rule.group("body"))
        self.assertIn("position: absolute", upload_head_rule.group("body"))
        self.assertIn("position: absolute", actions_rule.group("body"))
        self.assertIn("right: 12px", actions_rule.group("body"))
        self.assertIn("bottom: 12px", actions_rule.group("body"))
        self.assertIn("grid-template-rows: auto minmax(0, 1fr)", demo_grid_rule.group("body"))
        self.assertIn("height: 100%", demo_grid_rule.group("body"))
        self.assertIn("min-height: 0", result_list_rule.group("body"))
        self.assertIn("overflow: hidden", result_list_rule.group("body"))
        self.assertIn("height: 100%", empty_state_rule.group("body"))

    def test_cover_result_cards_fit_parent_height_without_scroll(self):
        """Result cards that overflow or scroll inside the preview module would break the approved fixed-height layout."""
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        results_rule = re.search(r"\.cover-results-region \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        list_rule = re.search(r"\.cover-result-list \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        card_rule = re.search(r"\.cover-result-card \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        empty_rule = re.search(r"\.cover-empty-state \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(results_rule)
        self.assertIsNotNone(list_rule)
        self.assertIsNotNone(card_rule)
        self.assertIsNotNone(empty_rule)
        self.assertIn("border-radius: 0", results_rule.group("body"))
        self.assertIn("display: flex", list_rule.group("body"))
        self.assertIn("justify-content: flex-start", list_rule.group("body"))
        self.assertIn("overflow: hidden", list_rule.group("body"))
        self.assertIn("height: 100%", card_rule.group("body"))
        self.assertIn("width: auto", card_rule.group("body"))
        self.assertIn("flex: 0 0 auto", card_rule.group("body"))
        self.assertIn("border-radius: 16px", card_rule.group("body"))
        self.assertIn("border: 0", card_rule.group("body"))
        self.assertIn("background: #fafafa", card_rule.group("body"))
        self.assertIn("flex: 0 0 100%", empty_rule.group("body"))

    def test_cover_upload_thumbs_and_mention_popup_styles(self):
        """Missing upload thumbnails or the @ mention popup would break the multi-reference prompt flow."""
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        thumbs_rule = re.search(r"\.cover-upload-thumbs \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        popup_rule = re.search(r"\.cover-mention-popup \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        mention_list_rule = re.search(r"\.cover-mention-list \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        option_rule = re.search(r"\.cover-mention-option \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        mention_name_rule = re.search(r"\.cover-mention-option strong \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        editor_rule = re.search(r"\.cover-prompt-editor \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        token_rule = re.search(r"\.cover-mention-token \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(thumbs_rule)
        self.assertIsNotNone(popup_rule)
        self.assertIsNotNone(mention_list_rule)
        self.assertIsNotNone(option_rule)
        self.assertIsNotNone(mention_name_rule)
        self.assertIsNotNone(editor_rule)
        self.assertIsNotNone(token_rule)
        self.assertIn("display: flex", thumbs_rule.group("body"))
        self.assertIn("gap: 6px", thumbs_rule.group("body"))
        preview_image_rule = re.search(
            r"\.cover-upload-preview \.cover-upload-preview-image \{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )
        self.assertIsNotNone(preview_image_rule)
        self.assertIn("position: absolute", preview_image_rule.group("body"))
        self.assertIn("object-fit: cover", preview_image_rule.group("body"))
        self.assertIn("z-index: 0", preview_image_rule.group("body"))
        overlay_rule = re.search(
            r"\.cover-upload-preview::after \{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )
        self.assertIsNotNone(overlay_rule)
        self.assertIn("z-index: 0", overlay_rule.group("body"))
        self.assertIn("pointer-events: none", overlay_rule.group("body"))
        self.assertIn("position: absolute", popup_rule.group("body"))
        self.assertIn("top: 0", popup_rule.group("body"))
        self.assertIn("bottom: auto", popup_rule.group("body"))
        self.assertIn("box-sizing: border-box", popup_rule.group("body"))
        self.assertIn("max-width: 100%", popup_rule.group("body"))
        self.assertIn("padding: 6px", popup_rule.group("body"))
        self.assertIn("border: 0", popup_rule.group("body"))
        self.assertIn("background: #fff", popup_rule.group("body"))
        self.assertIn("box-shadow", popup_rule.group("body"))
        self.assertIn("display: flex", option_rule.group("body"))
        self.assertIn("align-items: center", option_rule.group("body"))
        self.assertIn("min-width: 0", mention_list_rule.group("body"))
        self.assertIn("box-sizing: border-box", option_rule.group("body"))
        self.assertIn("max-width: 100%", option_rule.group("body"))
        self.assertIn("flex: 1 1 auto", mention_name_rule.group("body"))
        self.assertIn("min-width: 0", mention_name_rule.group("body"))
        self.assertIn("overflow: hidden", mention_name_rule.group("body"))
        self.assertIn("text-overflow: ellipsis", mention_name_rule.group("body"))
        self.assertIn("white-space: nowrap", mention_name_rule.group("body"))
        self.assertIn("line-height: 1.75", editor_rule.group("body"))
        self.assertIn("display: inline-block", token_rule.group("body"))
        self.assertIn("height: calc(1.75em - 4px)", token_rule.group("body"))
        self.assertIn("line-height: calc(1.75em - 4px)", token_rule.group("body"))
        self.assertIn("vertical-align: baseline", token_rule.group("body"))
        self.assertIn("padding: 0 4px", token_rule.group("body"))
        self.assertIn("background: #e6e6e6", token_rule.group("body"))
        self.assertIn("border-radius: 20px", token_rule.group("body"))
        self.assertIn("color: var(--am-text)", token_rule.group("body"))
        self.assertNotIn("user-select", token_rule.group("body"))

    def test_cover_ratio_dropdown_styles(self):
        """A missing ratio dropdown would break the single/both aspect generation choice."""
        page = Path("static/index.html").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        menu_rule = re.search(r"\.cover-ratio-menu \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        control_rule = re.search(r"\.cover-ratio-control \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        option_rule = re.search(r"\.cover-ratio-option \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        icon_rule = re.search(r"\.cover-ratio-chevron \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(menu_rule)
        self.assertIsNotNone(control_rule)
        self.assertIsNotNone(option_rule)
        self.assertIsNotNone(icon_rule)
        self.assertIn('id="coverRatioLabel"', page)
        self.assertIn('class="cover-ratio-chevron"', page)
        self.assertIn('aria-hidden="true"', page)
        self.assertNotIn("同时生成 ▾", page)
        self.assertIn("position: relative", control_rule.group("body"))
        self.assertIn("position: absolute", menu_rule.group("body"))
        self.assertIn("top: calc(100% + 8px)", menu_rule.group("body"))
        self.assertIn("border: 0", menu_rule.group("body"))
        self.assertIn("background: #fff", menu_rule.group("body"))
        self.assertIn("box-shadow", menu_rule.group("body"))
        self.assertIn("width: 12px", icon_rule.group("body"))
        self.assertIn("height: 12px", icon_rule.group("body"))
        self.assertIn("transition: transform", icon_rule.group("body"))
        self.assertIn("display: flex", option_rule.group("body"))
        self.assertIn("align-items: center", option_rule.group("body"))

    def test_account_create_modal_keeps_name_input_focus_neutral(self):
        """The account-name input should retain the neutral project focus style."""
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        input_focus_rule = re.search(
            r"#accountCreateModal \.am-input:focus,\s*#accountCreateModal \.am-input:focus-visible \{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )

        self.assertIsNotNone(input_focus_rule)
        self.assertIn("border-color: transparent", input_focus_rule.group("body"))
        self.assertIn("background: var(--am-control)", input_focus_rule.group("body"))
        self.assertIn("box-shadow: none", input_focus_rule.group("body"))

    def test_cover_template_picker_is_selection_only_and_saving_starts_from_the_prompt_actions(self):
        """Templates are saved from the cover editor, leaving the picker focused on choosing or deleting saved cards."""
        page = Path("static/index.html").read_text(encoding="utf-8")
        script = Path("static/app.js").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        modal_rule = re.search(r"\.cover-template-modal \.modal-card \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        empty_rule = re.search(r"\.cover-template-empty-state \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        content_rule = re.search(r"\.cover-template-content \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        grid_rule = re.search(r"\.cover-template-grid \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        visual_rule = re.search(r"\.cover-template-card-visual \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        name_modal_rule = re.search(r"\.cover-template-name-modal \.modal-card \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        name_content_rule = re.search(r"\.cover-template-name-modal \.modal-content \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        name_input_rule = re.search(r"#coverTemplateNameInput \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(modal_rule)
        self.assertIsNotNone(empty_rule)
        self.assertIsNotNone(content_rule)
        self.assertIsNotNone(grid_rule)
        self.assertIsNotNone(visual_rule)
        self.assertIsNotNone(name_modal_rule)
        self.assertIsNotNone(name_content_rule)
        self.assertIsNotNone(name_input_rule)
        self.assertIn("border: 0", modal_rule.group("body"))
        self.assertIn('id="coverSaveTemplateButton"', page)
        self.assertLess(page.index('id="coverRatioControl"'), page.index('id="coverSaveTemplateButton"'))
        self.assertLess(page.index('id="coverReferencePicker"'), page.index('id="coverSaveTemplateButton"'))
        self.assertIn('id="coverTemplateNameModal"', page)
        self.assertIn('id="coverTemplateNameInput"', page)
        self.assertIn('id="confirmCoverTemplateSaveButton"', page)
        self.assertNotIn('id="coverTemplateLibraryTitle"', page)
        self.assertIn("暂无保存模板", script)
        self.assertIn("保存首个模板", script)
        self.assertNotIn("选择预设模板后", page)
        self.assertNotIn('id="coverTemplateFormTitle"', page)
        self.assertNotIn('id="coverTemplateUploadArea"', page)
        self.assertNotIn('id="coverTemplatePromptInput"', page)
        self.assertNotIn("coverTemplateEditingId", script)
        self.assertNotIn("data-cover-template-edit", script)
        self.assertNotIn("cover-template-form", stylesheet)
        self.assertIn("padding-top: 0", content_rule.group("body"))
        self.assertIn("padding-bottom: 26px", content_rule.group("body"))
        self.assertIn("padding-top: 12px", name_content_rule.group("body"))
        self.assertIn("padding-bottom: 12px", name_content_rule.group("body"))
        self.assertIn("margin-bottom: 10px", name_input_rule.group("body"))
        self.assertIn("background: transparent", empty_rule.group("body"))
        self.assertIn("grid-column: 1 / -1", empty_rule.group("body"))
        self.assertNotIn("--cover-template-thumbnail-size", stylesheet)
        self.assertIn("repeat(5, minmax(0, 1fr))", grid_rule.group("body"))
        self.assertIn("aspect-ratio: 3 / 4", visual_rule.group("body"))

    def test_cover_drops_eyebrow_copy_focus_ring_and_centers_empty_state(self):
        """Focus rings, eyebrow labels, or uncentered empty copy would break the approved minimal cover layout."""
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        self.assertNotIn('<p class="cover-eyebrow">创建</p>', response.text)
        self.assertNotIn('<p class="cover-eyebrow">结果</p>', response.text)

        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        focus_rule = re.search(
            r"\.cover-prompt-shell \.am-textarea:focus,\s*\.cover-prompt-shell \.am-textarea:focus-visible \{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )
        empty_state_rule = re.search(r"\.cover-empty-state \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(focus_rule)
        self.assertIsNotNone(empty_state_rule)
        self.assertIn("border: 0", focus_rule.group("body"))
        self.assertIn("outline: none", focus_rule.group("body"))
        self.assertIn("box-shadow: none", focus_rule.group("body"))
        self.assertIn("place-items: center", empty_state_rule.group("body"))
        self.assertIn("flex: 0 0 100%", empty_state_rule.group("body"))

    def test_cover_result_cards_keep_distinct_preview_ratios(self):
        """The generated portrait and landscape previews must not collapse to one geometry."""
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        portrait_rule = re.search(r"\.cover-result-card\.is-portrait \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        landscape_rule = re.search(r"\.cover-result-card\.is-landscape \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(portrait_rule)
        self.assertIsNotNone(landscape_rule)
        self.assertIn("aspect-ratio: 3 / 4", portrait_rule.group("body"))
        self.assertIn("aspect-ratio: 4 / 3", landscape_rule.group("body"))

    def test_publish_stage_omits_redundant_platform_display_buttons(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        self.assertNotIn("publishDouyinOption", page.elements)
        self.assertNotIn("publishChannelsOption", page.elements)
        self.assertNotIn('class="publish-platforms"', response.text)
        self.assertNotIn(".publish-platforms", stylesheet)
        self.assertIn("publishDouyinTitleInput", page.elements)
        self.assertIn("publishChannelsShortTitleInput", page.elements)

    def test_three_card_layout_supports_an_account_icon_strip_and_mobile_stack(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn("grid-template-columns: minmax(96px, 180px) minmax(200px, 280px) minmax(0, 1fr)", stylesheet)
        self.assertIn("--workspace-gap: 15px", stylesheet)
        self.assertIn("gap: var(--workspace-gap)", stylesheet)
        self.assertIn(".workspace-content .am-dashboard {\n  margin-top: 0;", stylesheet)
        self.assertIn(".account-sidebar,\n.script-sidebar {", stylesheet)
        self.assertIn("border-radius: var(--am-radius-card)", stylesheet)
        self.assertIn("box-shadow: var(--am-shadow-soft)", stylesheet)
        self.assertIn(".tool-layout.is-account-collapsed", stylesheet)
        self.assertIn("@media (max-width: 900px)", stylesheet)

    def test_sidebar_collapse_keeps_mobile_width_and_respects_reduced_motion(self):
        markup = Path("static/index.html").read_text()
        markup = re.sub(r'<script\b[^>]*>[\s\S]*?</script>', '', markup)
        markup = re.sub(r'<link\b[^>]*>', '', markup)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
                page.route("**/*", lambda route: route.abort())
                page.set_content(markup)
                for path in ("ui-design-standard/apple-minimal.css", "static/styles.css"):
                    page.add_style_tag(content=Path(path).read_text())
                page.evaluate("document.body.classList.remove('is-app-loading'); document.querySelector('.tool-layout').hidden = false; document.querySelector('.tool-layout').inert = false; document.querySelector('#workspaceGate').hidden = true")
                layout = page.locator(".tool-layout")
                sidebar = page.locator("#accountSidebar")
                expanded = sidebar.bounding_box()["width"]
                layout.evaluate("el => el.classList.add('is-account-collapsed')")
                self.assertLess(sidebar.bounding_box()["width"], expanded)
                self.assertEqual(sidebar.evaluate("el => getComputedStyle(el).transitionDuration"), "0s")
                page.set_viewport_size({"width": 390, "height": 844})
                collapsed_mobile = sidebar.bounding_box()["width"]
                layout.evaluate("el => el.classList.remove('is-account-collapsed')")
                self.assertAlmostEqual(sidebar.bounding_box()["width"], collapsed_mobile, delta=1)
            finally:
                browser.close()

    def test_account_sidebar_stages_text_visibility_around_width_transition(self):
        script = Path("static/app.js").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn('classList.add("is-account-sidebar-content-hidden")', script)
        self.assertIn("const revealTimer = window.setTimeout", script)
        self.assertIn('classList.remove("is-account-sidebar-content-hidden")', script)
        self.assertIn(".is-account-sidebar-content-hidden .account-sidebar .sidebar-card-head > div", stylesheet)
        self.assertIn("clip-path: inset(0 100% 0 0);", stylesheet)
        self.assertIn("height: 60px;", stylesheet)
        self.assertIn("white-space: nowrap", stylesheet)

    def test_account_sidebar_staged_visibility_does_not_hide_script_sidebar_or_mobile_content(self):
        script = Path("static/app.js").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn(".is-account-sidebar-content-hidden .account-sidebar .sidebar-card-head > div", stylesheet)
        self.assertNotIn(".is-account-sidebar-content-hidden .sidebar-card-head > div", stylesheet)
        self.assertIn('layout.classList.toggle(', script)
        self.assertIn('"is-account-sidebar-content-hidden",', script)
        self.assertIn(
            'collapsed && window.matchMedia?.("(min-width: 901px) and (prefers-reduced-motion: no-preference)")?.matches === true,',
            script,
        )

    def test_account_sidebar_defaults_collapsed_and_keeps_expand_control_reachable(self):
        script = Path("static/app.js").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        updates = Path("static/updates.css").read_text(encoding="utf-8")
        page = Path("static/index.html").read_text(encoding="utf-8")

        self.assertIn('localStorage.getItem("accountSidebarCollapsed") !== "false"', script)
        self.assertIn("window.revealActiveWorkspaceNavigation?.();", script)
        self.assertIn("min-height: 0;\n    overflow-y: auto;", stylesheet)
        self.assertIn("scrollbar-width: none;", stylesheet)
        self.assertIn("-ms-overflow-style: none;", stylesheet)
        self.assertIn(".workspace-navigation::-webkit-scrollbar { display: none; width: 0; height: 0; }", stylesheet)
        self.assertIn("width: 56px; min-height: 56px; padding: 0; align-self: center;", stylesheet)
        self.assertIn("left: calc(50% - 10px); top: 8px;", stylesheet)
        self.assertIn("left: 50%; top: 33px; line-height: 14px;", stylesheet)
        self.assertIn(".tool-layout.is-account-collapsed .account-footer .identity { padding-top: 0; }", stylesheet)
        self.assertIn(".is-account-collapsed .workspace-navigation { gap: 3px; }", stylesheet)
        self.assertIn(".tool-layout.is-account-collapsed .account-sidebar { gap: 12px; padding: 18px 10px; }", stylesheet)
        self.assertIn(".account-sidebar .account-footer { padding-top: 0; }", stylesheet)
        self.assertIn(".account-sidebar .account-footer .identity { padding-top: 0; }", stylesheet)
        self.assertIn("min-height: 58px; padding: 8px 4px;", stylesheet)
        self.assertIn(
            ".workspace-navigation .navigation-label { display: inline-flex; align-items: center; font-size: 0; line-height: 0; white-space: nowrap; }",
            stylesheet,
        )
        short_labels = {
            "today": "概括",
            "topicRecommendations": "选题",
            "radar": "采集",
            "monitor": "监控",
            "split": "拆解",
            "topics": "本周",
            "create": "创作",
            "scripts": "内容",
            "review": "复盘",
        }
        for module, label in short_labels.items():
            self.assertIn(
                f'.workspace-navigation [data-workspace-module="{module}"] .navigation-label::before {{ content: "{label}"; }}',
                stylesheet,
            )
        self.assertIn("@media(min-width:901px) {\n  .is-account-collapsed #accountIdentity", updates)
        self.assertNotIn("@media(min-width:601px) {\n  .is-account-collapsed #accountIdentity", updates)
        self.assertIn('content: "账号"', updates)
        # Resource revisions change independently of the sidebar behavior above.
        for asset in ("styles.css", "updates.css", "app.js", "workspace-navigation.js"):
            self.assertRegex(page, rf'(?:href|src)="/static/{re.escape(asset)}\?v=[^"\s]+"')

    def test_split_stage_reuses_the_shared_stage_header_and_subtitle(self):
        page = Path("static/index.html").read_text(encoding="utf-8")
        split_stage = re.search(
            r'<section id="splitStage".*?<header class="section-head split-stage-header">(?P<header>.*?)</header>',
            page,
            re.DOTALL,
        )

        self.assertIsNotNone(split_stage)
        header = split_stage.group("header")
        self.assertIn('<h3 class="am-section-title">脚本文案</h3>', header)
        self.assertIn('<p class="stage-description">视频、字幕可独立显示</p>', header)
        for control_id in ("toggleSplitVideo", "toggleSplitTranscript"):
            self.assertIn(f'id="{control_id}"', header)
        self.assertNotIn("toggleSplitRewrite", header)

    def test_write_stage_header_exposes_structure_and_content_visibility_toggles(self):
        """A toggle placed inside its target panel becomes impossible to restore once hidden."""
        page = Path("static/index.html").read_text(encoding="utf-8")
        write_stage = re.search(
            r'<section id="writeStage".*?<header class="section-head split-stage-header">(?P<header>.*?)</header>',
            page,
            re.DOTALL,
        )

        self.assertIsNotNone(write_stage)
        header = write_stage.group("header")
        self.assertIn('<h3 class="am-section-title">编写</h3>', header)
        self.assertIn("writeWorkbenchControls", header)
        for control_id in ("toggleWriteStructure", "toggleWriteContent"):
            self.assertIn(f'id="{control_id}"', header)
            self.assertIn('class="visibility-toggle"', header)
        self.assertIn('data-visible-panels="structure content"', page)

    def test_write_workbench_reflows_between_structure_and_content_panels(self):
        """Removing a layout state leaves a blank column whenever one write panel is hidden."""
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn(
            "grid-template-columns: minmax(240px, 1fr) minmax(315px, 1.2fr)",
            stylesheet,
        )
        for visible_panels in ("structure", "content"):
            self.assertIn(f'#writeWorkbench[data-visible-panels="{visible_panels}"]', stylesheet)
        self.assertNotIn('#writeWorkbench[data-visible-panels="structure content"]', stylesheet)
        self.assertLess(
            stylesheet.index('@media (max-width: 760px)'),
            stylesheet.index('#writeWorkbench[data-visible-panels="structure"],'),
        )

    def test_account_sidebar_reveals_content_midway_through_desktop_expand(self):
        script = Path("static/app.js").read_text(encoding="utf-8")

        self.assertIn("const revealTimer = window.setTimeout", script)
        self.assertIn("}, 120);", script)

    def test_blank_script_editor_uses_a_full_width_grid_and_link_editor_restores_two_columns(self):
        script = Path("static/app.js").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn('const scriptEditorGrid = document.querySelector(".script-editor-grid");', script)
        self.assertIn('scriptEditorGrid.classList.add("is-blank-editor");', script)
        self.assertIn('scriptEditorGrid.classList.remove("is-blank-editor");', script)
        self.assertIn(".script-editor-grid.is-blank-editor {\n  grid-template-columns: minmax(0, 1fr);\n}", stylesheet)

    def test_edit_stage_keeps_pending_experience_beside_metadata(self):
        """Stage actions share the navigation toolbar; retired editor actions stay absent."""
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)
        script = Path("static/app.js").read_text(encoding="utf-8")
        draft_panel = Path("static/draft-panel.js").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        # The retired entry points leave neither an element nor a handler behind.
        for retired in ("promptSettingsButton", "editorAgentButton"):
            self.assertNotIn(retired, page.elements, retired)
            self.assertNotIn(retired, script, retired)
        self.assertNotIn("openEditorPromptSettings", script)
        self.assertNotIn("openEditorAgent", script)
        self.assertNotIn(".script-editor-actions", stylesheet)

        pending = page.elements["editorPendingExperiencesButton"]
        self.assertEqual(pending["tag"], "button")
        self.assertEqual(pending["parent_class"], "workspace-meta-row")
        self.assertNotIn("workspaceStageHeader", pending["ancestor_ids"])
        self.assertIn("rewriteStage", pending["ancestor_ids"])
        self.assertIn("hidden", pending["attributes"])
        self.assertIn("editorPendingButton.hidden = !count;", draft_panel)
        self.assertEqual(pending["attributes"]["aria-haspopup"], "dialog")
        self.assertIn("disabled", pending["attributes"])
        for action_id in ("titlePromptSettingsButton", "titleGenerateButton"):
            self.assertNotIn("workspaceStageHeader", page.elements[action_id]["ancestor_ids"])
            self.assertIn("titleStage", page.elements[action_id]["ancestor_ids"])

        # The title is usually a full sentence: it wraps inside its own column
        # instead of running under the 待确认经验 button on one nowrap line.
        title_wrap = re.search(
            re.escape('.rewrite-stage .workspace-title-editor > :is(#workspaceTitle, [data-preview-id="workspaceTitle"])')
            + r"\s*\{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )
        self.assertIsNotNone(title_wrap)
        self.assertIn("white-space: normal;", title_wrap.group("body"))
        self.assertIn("overflow-wrap: anywhere;", title_wrap.group("body"))

        # The word count and save state now close the script card's bottom-right corner.
        status = page.elements["saveRewriteDraftStatus"]
        self.assertEqual(status["parent_class"], "script-editor-panel rewrite-editor-panel")
        self.assertIn("script-editor-save-state", status["attributes"]["class"])
        self.assertEqual(page.text_by_id["saveRewriteDraftStatus"], "等待保存")
        status_rule = re.search(r"\n\.script-editor-save-state \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(status_rule)
        self.assertIn("justify-self: end;", status_rule.group("body"))
        self.assertIn("align-self: end;", status_rule.group("body"))
        self.assertNotIn("#saveRewriteDraftStatus", stylesheet)
        self.assertIn(
            ".script-editor-panel {\n  display: grid;\n  grid-template-rows: auto minmax(0, 1fr) auto;",
            stylesheet,
        )

        # 待确认经验 shares the draft panel's modal, count and resolve path.
        self.assertIn('const editorPendingButton = el("editorPendingExperiencesButton");', draft_panel)
        self.assertIn('editorPendingButton.addEventListener("click"', draft_panel)
        self.assertIn('editorPendingButton.textContent = count ? "待确认经验 " + count : "待确认经验";', draft_panel)
        # A blank script has no 仿写脚本 heading, so the card header is dropped entirely
        # rather than keeping the retired action row's top slot open.
        blank_header = re.search(
            r"\.script-editor-grid\.is-blank-editor \.rewrite-editor-panel \.script-editor-header \{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )
        self.assertIsNotNone(blank_header)
        self.assertIn("display: none;", blank_header.group("body"))

    def test_requirements_explicitly_declare_httpx_for_testclient(self):
        requirements = Path("requirements.txt").read_text(encoding="utf-8").splitlines()

        self.assertTrue(any(requirement.startswith("httpx") for requirement in requirements))

    def test_workbench_styles_define_stage_and_two_column_script_layout(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn(".task-workspace", stylesheet)
        self.assertIn(".task-workspace {\n  display: grid;\n  grid-template-rows: auto minmax(0, 1fr);\n  align-content: start;", stylesheet)
        self.assertIn(".workflow-stage", stylesheet)
        self.assertIn(".script-editor-grid", stylesheet)
        self.assertIn("grid-template-columns: repeat(2, minmax(0, 1fr))", stylesheet)
        self.assertIn(".workflow-stage {\n  --stage-inset: 20px;", stylesheet)
        self.assertIn(".script-editor-grid {\n  position: relative;\n  display: grid;\n  grid-template-columns: repeat(2, minmax(0, 1fr));\n  align-items: stretch;\n  min-height: 0;\n  gap: var(--stage-inset);", stylesheet)
        self.assertIn("@media (max-width: 760px)", stylesheet)

    def test_script_editor_textareas_use_a_single_subtle_scrollbar_without_control_borders(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        editor_textarea_css = re.search(
            r"\.script-editor-panel \.am-textarea \{(?P<rules>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )
        self.assertIsNotNone(editor_textarea_css)
        self.assertIn("border: 0;", editor_textarea_css.group("rules"))
        self.assertIn("border-radius: 0;", editor_textarea_css.group("rules"))
        self.assertIn("scrollbar-color: transparent transparent;", editor_textarea_css.group("rules"))
        self.assertIn(".script-editor-panel .am-textarea::-webkit-scrollbar {\n  width: 6px;", stylesheet)
        self.assertIn(".script-editor-panel .am-textarea::-webkit-scrollbar-track {\n  background: transparent;", stylesheet)

    def test_completed_workbench_defaults_to_the_viewport_height_of_the_sidebars(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn(".account-sidebar,\n.script-sidebar {", stylesheet)
        self.assertIn("height: calc(100vh - 30px)", stylesheet)
        self.assertNotIn("max-height: 760px", stylesheet)
        self.assertIn(".task-workspace {\n  display: grid;\n  grid-template-rows: auto minmax(0, 1fr);", stylesheet)
        self.assertIn(".workflow-stage {\n  --stage-inset: 20px;\n  display: grid;\n  grid-template-rows: auto minmax(0, 1fr);", stylesheet)
        self.assertIn("grid-template-rows: auto minmax(0, 1fr)", stylesheet)
        self.assertIn("align-content: start", stylesheet)

    def test_workbench_uses_account_script_state_and_preserves_editor_controls(self):
        script = Path("static/app.js").read_text(encoding="utf-8")

        self.assertIn('fetch("/api/accounts")', script)
        self.assertIn('fetch(`/api/accounts/${encodeURIComponent(activeAccountId)}/scripts`)', script)
        self.assertIn('fetch(`/api/scripts/${encodeURIComponent(scriptId)}/workspace`)', script)
        self.assertIn('fetch(`/api/scripts/${encodeURIComponent(activeScriptId)}/stage`', script)
        self.assertIn('localStorage.setItem("accountSidebarCollapsed"', script)
        self.assertIn('scrollSyncButton.addEventListener("click"', script)
        # 提示词只在编写阶段保留：编辑阶段的「提示词」与「Agent生成」入口已按需求移除。
        self.assertIn('writeContentPromptButton.addEventListener("click", () => openWritePromptSettings("content"))', script)
        self.assertIn('rewriteDraft.addEventListener("input"', script)
        self.assertIn('rewriteDraft.addEventListener("blur"', script)
        self.assertIn('scheduleRewriteDraftSave()', script)

    def test_cover_title_and_publish_stages_use_only_the_approved_requests_or_legacy_history(self):
        script = Path("static/app.js").read_text(encoding="utf-8")

        request_targets = re.findall(
            r'\bfetch\s*\(\s*("(?:\\.|[^"\\])*"|`(?:\\.|[^`\\])*`)', script
        )
        self.assertEqual(len(request_targets) + 2, len(re.findall(r'\bfetch\s*\(', script)))
        self.assertIn("const response = await fetch(path, options);", script)
        self.assertIn("/cover-templates", script)
        self.assertSetEqual(
            set(request_targets),
            {
                '"/api/accounts"',
                '"/api/cover/references"',
                '`/api/cover-title-jobs/${encodeURIComponent(jobId)}`',
                '`/api/accounts/${encodeURIComponent(activeAccountId)}/scripts`',
                '`/api/accounts/${encodeURIComponent(accountId)}/scripts`',
                '`/api/accounts/${encodeURIComponent(accountId)}/rewrite-prompt`',
                '`/api/accounts/${encodeURIComponent(accountId)}/memories`',
                '`/api/accounts/${encodeURIComponent(accountId)}/deletion-summary`',
                '`/api/accounts/${encodeURIComponent(accountId)}/name`',
                '`/api/accounts/${encodeURIComponent(accountId)}`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/workspace`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/panel-state`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/cover-state`',
                '`/api/scripts/${encodeURIComponent(activeScriptId)}/cover-generate`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/cover-title-generate`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/cover-reference-from-video`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/task`',
                '`/api/tasks/${encodeURIComponent(taskId)}`',
                '`/api/scripts/${encodeURIComponent(activeScriptId)}/stage`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/workflow-status`',
                '`/api/tasks/${encodeURIComponent(taskId)}/rewrite`',
                '`/api/tasks/${encodeURIComponent(job.taskId)}/rewrite`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/content`',
                '`/api/scripts/${encodeURIComponent(scriptId)}`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/account`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/title`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/retry`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/title-state`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/title-generate`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/title-selection`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/publish-draft`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/publish-draft/restore-selected-title`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/writing-state`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/writing-generate`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/writing-content`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/writing-structure`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/writing-memory`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/writing-prompt`',
                '`/api/scripts/${encodeURIComponent(scriptId)}/memory-selections`',
                '"/api/title-settings"',
            },
        )
        for network_api in (
            r'\bXMLHttpRequest\b', r'\bWebSocket\b', r'\bEventSource\b', r'\bsendBeacon\s*\(', r'\baxios\b', r'\$\.ajax\s*\(',
        ):
            self.assertNotRegex(script, network_api)
        for bracket_network_api in ("fetch", "XMLHttpRequest", "WebSocket", "EventSource", "sendBeacon", "axios", "ajax"):
            self.assertNotRegex(script, rf'\[\s*["\'`]{bracket_network_api}["\'`]\s*\]')

        stage_handler_start = script.index('stageNavigator.addEventListener("click", async (event) => {')
        stage_handler_end = script.index("\n});", stage_handler_start) + len("\n});")
        stage_handler = script[stage_handler_start:stage_handler_end]
        self.assertEqual(stage_handler.count("fetch("), 1)
        self.assertIn('fetch(`/api/scripts/${encodeURIComponent(activeScriptId)}/stage`', stage_handler)
        self.assertNotIn("coverStageButton.addEventListener", script)
        self.assertNotIn("publishStageButton.addEventListener", script)
        self.assertNotIn("/api/history", script)

    def test_workbench_guards_stale_account_script_and_stage_responses(self):
        script = Path("static/app.js").read_text(encoding="utf-8")

        # 编写页的个人经历入口：只作用于当前脚本，且不出现原生 select。
        page = Path("static/index.html").read_text(encoding="utf-8")
        for element_id in (
            "writeReferenceCopiesButton", "writeReferenceCopiesModal", "writeReferenceCopiesList",
            "writeReferenceCopiesEmpty", "writeReferenceCopiesSave", "writeReferenceCopiesCancel",
        ):
            self.assertIn(f'id="{element_id}"', page)
        self.assertIn('`/api/scripts/${encodeURIComponent(scriptId)}/memory-selections`', script)
        self.assertIn("writingReferenceCopyIds", script)
        self.assertIn('renderWriteReferenceCopies()', script)

        self.assertIn('failed: "处理失败"', script)
        self.assertIn('阶段：${scriptStageLabel(script.stage)}', script)
        self.assertIn("const requestedAccountId = accountId;", script)
        self.assertIn("if (activeAccountId !== requestedAccountId) return;", script)
        self.assertIn("async function selectScript(scriptId, accountId = activeAccountId, { awaitInitialTitleState = false } = {})", script)
        self.assertIn("let pendingScriptId = null;", script)
        self.assertIn("pendingScriptId = requestedScriptId;", script)
        self.assertIn("pendingScriptId !== requestedScriptId", script)
        self.assertIn("async function pollTask(taskId, scriptId, accountId)", script)
        self.assertIn("await loadScripts(accountId, scriptId);", script)
        self.assertIn("const scriptId = activeScriptId;", script)
        self.assertIn("stageRequestVersions.get(scriptId) !== requestVersion", script)

    def test_workbench_uses_fixed_height_scrolling_editors_for_long_scripts(self):
        script = Path("static/app.js").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertNotIn("getScriptEditorContentHeight", script)
        self.assertIn("height: calc(100vh - 30px)", stylesheet)
        self.assertIn("overflow-y: auto", stylesheet)
        self.assertIn("grid-template-rows: auto minmax(0, 1fr)", stylesheet)

    def test_script_editors_use_the_same_thin_transparent_scrollbar_in_chrome(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn(".script-editor-panel .am-textarea::-webkit-scrollbar", stylesheet)
        self.assertIn(".script-editor-panel .am-textarea::-webkit-scrollbar-track", stylesheet)
        self.assertIn(".script-editor-panel .am-textarea::-webkit-scrollbar-thumb", stylesheet)
        self.assertIn("scrollbar-width: thin", stylesheet)
        self.assertIn("scrollbar-color: rgba(29, 29, 31, 0.16) transparent", stylesheet)
        self.assertIn("width: 6px", stylesheet)
        self.assertIn("border-radius: 999px", stylesheet)

    def test_script_editors_include_a_default_locked_scroll_sync_control(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)
        script = Path("static/app.js").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertEqual(page.elements["scrollSyncButton"]["tag"], "button")
        self.assertIn('aria-pressed="true"', response.text)
        self.assertIn('aria-label="已绑定双栏滚动，点击取消绑定"', response.text)
        self.assertIn("let isScrollSyncLocked = true", script)
        self.assertIn("function syncEditorScroll", script)
        self.assertIn("if (!isScrollSyncLocked || scrollSyncTarget === source) return;", script)
        self.assertIn("target.scrollTop = source.scrollTop", script)
        self.assertIn('scrollSyncButton.addEventListener("click"', script)
        self.assertIn('scrollSyncButton.setAttribute("aria-pressed", String(isLocked))', script)
        self.assertIn('sourceTranscript.addEventListener("scroll"', script)
        self.assertIn('rewriteDraft.addEventListener("scroll"', script)
        self.assertIn("function resetEditorScrollPositions", script)
        self.assertIn("resetEditorScrollPositions();", script)
        self.assertIn(".scroll-sync-button", stylesheet)
        self.assertIn("position: absolute", stylesheet)
        self.assertIn("top: 50%", stylesheet)
        self.assertIn("left: 50%", stylesheet)

    def test_scroll_sync_uses_link_icons_instead_of_lock_icons(self):
        page = Path("static/index.html").read_text(encoding="utf-8")

        control = page[page.index('id="scrollSyncButton"'):page.index('</button>', page.index('id="scrollSyncButton"'))]
        self.assertIn('scroll-sync-icon-locked', control)
        self.assertIn('M10.5 13.5', control)
        self.assertNotIn('<rect x="5" y="10"', control)

    def test_workspace_header_is_populated_from_the_current_video_metadata(self):
        page = Path("static/index.html").read_text(encoding="utf-8")
        script = Path("static/app.js").read_text(encoding="utf-8")

        self.assertIn('id="workspaceTitle"', page)
        self.assertIn('id="workspaceTitleInput"', page)
        self.assertIn('aria-label="脚本标题"', page)
        self.assertIn('hidden', page[page.index('id="workspaceTitleInput"'):page.index('>', page.index('id="workspaceTitleInput"'))])
        self.assertIn('id="workspaceMeta"', page)
        self.assertIn("renderWorkspaceMetadata(workspace)", script)
        self.assertIn("activeScript?.createdAt || workspace.createdAt", script)

    def test_original_transcript_is_formatted_for_reading_without_changing_saved_content(self):
        script = Path("static/app.js").read_text(encoding="utf-8")

        self.assertIn("function formatTranscriptForDisplay", script)
        self.assertIn("formatTranscriptForDisplay(task?.transcript || task?.sourceText)", script)

    def test_workbench_script_supports_single_rewrite_generation_and_save(self):
        script = Path("static/app.js").read_text(encoding="utf-8")

        self.assertIn("generateRewritesButton.addEventListener", script)
        self.assertIn('document.querySelector("#promptModalInput")', script)
        self.assertIn("/rewrite`, { method: \"POST\"", script)
        self.assertIn("/rewrite`, { method: \"PUT\"", script)
        self.assertNotIn('document.querySelector("#systemPrompt")', script)
        self.assertIn('document.querySelector("#rewriteDraft")', script)
        self.assertIn('document.querySelector("#saveRewriteDraftStatus")', script)
        self.assertIn("function flushRewriteDraftSave", script)
        self.assertNotIn("rewriteDraftTwo", script)

    def test_workbench_script_controls_task_state_and_prompt_modal(self):
        script = Path("static/app.js").read_text(encoding="utf-8")

        for token in (
            "function openPromptSettings",
            "function closePromptSettings",
            "function setDemoTaskState",
            "savePromptButton.addEventListener",
        ):
            self.assertIn(token, script)

    def test_workbench_starts_hidden_without_static_demo_heading(self):
        page = Path("static/index.html").read_text(encoding="utf-8")
        script = Path("static/app.js").read_text(encoding="utf-8")

        self.assertIn('id="taskWorkspace" class="task-workspace" hidden', page)
        self.assertNotIn("Sample task", page)
        self.assertNotIn("Vox 风格视频拆解", page)
        self.assertNotIn("静态演示", page)
        self.assertIn('generateRewritesButton.textContent = hasRewriteWarning ? "重试生成仿写稿" : "生成仿写稿";', script)

    def test_workbench_starts_in_idle_state_and_completes_after_submission(self):
        script = Path("static/app.js").read_text(encoding="utf-8")

        self.assertIn('setDemoTaskState("complete");', script)
        self.assertIn('renderRewriteDraft();\nsetDemoTaskState("empty");', script)

    def test_page_uses_a_single_rewrite_module_with_prompt_modal(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        self.assertEqual(response.status_code, 200)
        for element_id in (
            "downloadForm", "taskStatusBar", "rewriteStage", "sourceTranscript", "rewriteDraft",
            "promptModal", "promptModalInput",
            "savePromptButton", "cancelPromptButton", "saveRewriteDraftStatus",
        ):
            self.assertIn(element_id, page.elements)
        self.assertNotIn("assetStage", page.elements)
        self.assertNotIn("transcriptStage", page.elements)
        self.assertNotIn("systemPrompt", page.elements)
        self.assertNotIn("rewriteDraftTwo", page.elements)

    def test_rewrite_prompt_modal_exposes_the_three_persisted_template_choices(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = response.text
        modal = page[page.index('id="promptModal"'):page.index('</div>', page.index('id="promptModal"'))]
        self.assertIn('id="rewritePromptTemplateTabs"', modal)
        self.assertIn('data-rewrite-prompt-template="general"', modal)
        self.assertIn('data-rewrite-prompt-template="retention"', modal)
        self.assertIn('data-rewrite-prompt-template="story"', modal)
        self.assertIn("function selectRewritePromptTemplate", Path("static/app.js").read_text(encoding="utf-8"))

    def test_rewrite_prompt_modal_uses_a_wide_desktop_reading_width(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        rule = re.search(r"#promptModal \.modal-card \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        textarea_rule = re.search(r"#promptModal \.am-textarea \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(rule)
        self.assertIsNotNone(textarea_rule)
        self.assertIn("width: min(760px, 100%)", rule.group("body"))
        self.assertIn("border: 0", rule.group("body"))
        self.assertIn("min-height: 260px", textarea_rule.group("body"))

    def test_write_prompt_modal_borrows_the_wide_borderless_card(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        rule = re.search(r"#writePromptModal \.modal-card \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(rule)
        self.assertIn("width: min(760px, 100%)", rule.group("body"))
        self.assertIn("border: 0", rule.group("body"))

    def test_active_rewrite_prompt_template_uses_the_dark_selected_treatment(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        rule = re.search(
            r"\.rewrite-prompt-template-tab\.is-active,\n(?P<selectors>[^{}]*)\{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )

        self.assertIsNotNone(rule)
        self.assertIn('.rewrite-prompt-template-tab[aria-selected="true"]', rule.group("selectors"))
        self.assertIn("color: #fff", rule.group("body"))
        self.assertIn("background: #1d1d1f", rule.group("body"))

    def test_single_rewrite_card_closes_with_its_word_count_and_save_state(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        # 编辑 keeps a single rewrite card whose 字数 · 保存状态 closes the card's bottom-right.
        self.assertIn("rewrite-editor-panel", page.elements["saveRewriteDraftStatus"]["parent_class"])
        self.assertIn("script-editor-save-state", page.elements["saveRewriteDraftStatus"]["attributes"]["class"])
        self.assertNotIn("editorAgentButton", page.elements)
        self.assertNotIn("promptSettingsButton", page.elements)

    def test_action_row_has_controls_without_inline_status_or_result_modules(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        self.assertEqual(response.status_code, 200)
        self.assertIn("draftAgentButton", page.elements)
        self.assertNotRegex(response.text, r'<h2 class="am-section-title">分享链接</h2>')
        # 链接仿写 became 拆解视频, so the 新建脚本 panel renders no link input at all.
        creation_panel = response.text[
            response.text.index('id="downloadForm"'):response.text.index('id="taskWorkspace"')
        ]
        self.assertNotIn('placeholder="粘贴抖音或视频号的视频分享链接地址"', creation_panel)
        self.assertNotIn('id="shareText"', creation_panel)
        self.assertNotIn("scriptCreateModal", page.elements)
        self.assertNotIn("提取并下载", response.text)
        for element_id in ("pasteButton", "clearButton", "submitButton", "draftModeLinkButton", "draftModeDirectButton"):
            self.assertNotIn(element_id, page.elements)
        # 直接创建 owns the settings panel, the material tabs and the Agent entry.
        self.assertEqual(page.text_by_id["draftHookTab"], "开头钩子")
        self.assertEqual(page.text_by_id["draftStructureTab"], "结构模板")
        self.assertEqual(page.text_by_id["draftAgentButton"], "待配置Agent")
        self.assertEqual(page.text_by_id["draftManualButton"], "直接手写")
        self.assertEqual(page.text_by_id["draftPromptButton"], "查看生成指令")
        self.assertNotIn("我的资产", response.text)
        self.assertNotIn("processingStatus", page.elements)
        self.assertNotIn("errorPanel", page.elements)
        self.assertNotIn("quality", page.elements)
        self.assertNotIn("resultPanel", page.elements)
        self.assertNotIn("steps", page.elements)

    def test_new_script_opens_the_draft_panel_and_direct_write_creates_the_script(self):
        script = Path("static/app.js").read_text(encoding="utf-8")
        panel = Path("static/draft-panel.js").read_text(encoding="utf-8")

        self.assertIn('newScriptButton.addEventListener("click", openNewTaskForm);', script)
        self.assertIn("window.enterDraftPanel?.();", script)
        self.assertIn("window.loadDraftPanelData?.(accountId);", script)
        self.assertNotIn("scriptCreateModal", script)
        # 直接手写 creates the script the settings describe; Agent生成 reuses that same script.
        self.assertIn('"/scripts/draft"', panel)
        self.assertIn('"/writing-agent"', panel)
        self.assertIn("body: JSON.stringify(body)", panel)

    def test_link_import_action_row_keeps_its_own_control_widths(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn(".action-row #submitButton {\n  width: 100px;\n  min-width: 100px;", stylesheet)
        self.assertNotIn("createScriptButton", stylesheet)

    def test_processing_uses_a_large_single_status_card(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        self.assertEqual(response.status_code, 200)
        for element_id in (
            "taskStatusBar",
            "taskStatusTitle",
            "taskStatusDescription",
            "taskStatusIndicator",
            "taskStatusText",
            "retryTaskButton",
            "deleteTaskButton",
        ):
            self.assertIn(element_id, page.elements)
        self.assertNotIn("taskStatusEyebrow", page.elements)
        self.assertNotIn("stage-label", response.text)

    def test_completed_task_with_rewrite_warning_keeps_the_editor_available(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)
        script = Path("static/app.js").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertEqual(response.status_code, 200)
        self.assertIn("rewriteWarning", page.elements)
        self.assertIn("hidden", page.elements["rewriteWarning"]["attributes"])
        self.assertIn("function renderRewriteWarning", script)
        self.assertIn('task?.rewriteStatus === "failed"', script)
        self.assertIn("重试生成仿写稿", script)
        self.assertIn("renderRewriteWarning(task);", script)
        self.assertIn("const previousRewriteActionLabel = generateRewritesButton.textContent;", script)
        self.assertIn("generateRewritesButton.textContent = previousRewriteActionLabel;", script)
        self.assertIn(".rewrite-warning", stylesheet)

    def test_task_status_script_renders_only_real_task_phases_without_rotation(self):
        script = Path("static/app.js").read_text(encoding="utf-8")

        self.assertIn("function renderTaskStatusCard", script)
        for phase in (
            "submitting",
            "queued",
            "downloading",
            "preparing_audio",
            "uploading_audio",
            "transcribing",
            "rewriting",
        ):
            self.assertIn(f"{phase}:", script)
        self.assertIn("const liveMessage = String(task.message || presentation.fallbackMessage)", script)
        self.assertIn("taskStatusDescription.textContent", script)
        self.assertIn("function applyLinkedTaskSelection(task, script)", script)
        self.assertIn("renderTaskStatusCard(task);", script)
        self.assertNotIn("taskProcessingStates", script)
        self.assertNotIn("taskStatusTimer", script)
        self.assertNotIn("window.setInterval", script)
        self.assertNotIn('showToast("正在通过 media_service 解析并下载视频", "loading")', script)

    def test_incomplete_task_hides_stage_navigation_and_failure_hides_the_progress_indicator(self):
        script = Path("static/app.js").read_text(encoding="utf-8")
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn('if (state === "processing" || state === "failed") {\n    window.leaveDraftPanel?.();\n    stageNavigator.hidden = true;', script)
        # 创作 owns the creation panel, so the script column hides the stage header there.
        self.assertIn('form.hidden = !showCreate;', script)
        self.assertIn('workspaceStageHeader.hidden = !showScript;', script)
        self.assertIn('const isEmpty = !showCreate && workspaceView === "empty";', script)
        self.assertNotIn("else updateProcessingTitleNavigation();", script)
        self.assertNotIn("stageNavigator.hidden = !titleSourceReady;", script)
        self.assertNotIn('button.hidden = button.dataset.stage !== "title";', script)
        self.assertIn('if (state === "complete") {\n    stageNavigator.hidden = false;', script)
        self.assertIn('.task-status-bar[data-phase="failed"] .task-status-indicator {\n  display: none;', stylesheet)

    def test_task_status_card_styles_are_prominent_and_motion_safe(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        for token in (
            ".task-status-indicator",
            ".task-status-copy h2",
            ".task-status-actions",
            "min-height: 236px",
            "align-items: center;",
            "@keyframes task-status-spin",
            "@media (prefers-reduced-motion: reduce)",
        ):
            self.assertIn(token, stylesheet)

    def test_workspace_cards_do_not_use_outer_borders(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn(".task-status-bar {\n  position: relative;\n  display: flex;\n  align-items: center;\n  min-height: 236px;", stylesheet)
        self.assertIn(".workflow-stage {\n  --stage-inset: 20px;\n  display: grid;\n  grid-template-rows: auto minmax(0, 1fr);\n  align-content: start;", stylesheet)
        self.assertNotIn(".task-status-bar {\n  display: grid;\n  min-height: 236px;\n  padding: clamp(26px, 4vw, 42px);\n  border:", stylesheet)
        self.assertNotIn(".workflow-stage {\n  display: grid;\n  gap: 15px;\n  padding: 15px;\n  border:", stylesheet)

    def test_current_script_delete_action_has_no_border(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        delete_action_rule = re.search(r"\.script-delete-action \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        self.assertIsNotNone(delete_action_rule)
        self.assertIn("border: 0", delete_action_rule.group("body"))

    def test_script_editor_aligns_content_and_uses_plain_header_actions(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        # The panel reserves a third track for the 字数 · 保存状态 line that closes the card.
        self.assertIn(".script-editor-panel {\n  display: grid;\n  grid-template-rows: auto minmax(0, 1fr) auto;\n  align-content: start;", stylesheet)
        self.assertIn(".script-editor-header", stylesheet)
        self.assertIn(".script-editor-save-state", stylesheet)
        self.assertIn("font-weight: 400", stylesheet)

    def test_script_editor_uses_contrasting_surfaces_without_card_borders(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        script = Path("static/app.js").read_text(encoding="utf-8")

        self.assertIn(".script-editor-panel .am-textarea", stylesheet)
        self.assertIn("padding: 0", stylesheet)
        self.assertIn(".script-editor-panel {\n  display: grid;\n  grid-template-rows: auto minmax(0, 1fr) auto;\n  align-content: start;", stylesheet)
        self.assertIn("border: 0", stylesheet)
        self.assertIn(".rewrite-editor-panel", stylesheet)
        self.assertIn("background: #fff", stylesheet)
        self.assertIn(".rewrite-editor-panel {\n  border: 1px solid #ebebeb;\n  background: #fff;", stylesheet)
        self.assertIn("background: #fafafa", stylesheet)
        self.assertIn("#rewriteDraft", stylesheet)
        self.assertIn("#sourceTranscript", stylesheet)
        self.assertIn("overflow-y: auto", stylesheet)
        self.assertIn("font-size: 16px", stylesheet)
        self.assertIn("#sourceTranscript", stylesheet)
        self.assertIn("font-size: 12px", stylesheet)
        self.assertNotIn("function syncScriptEditorHeights", script)
        self.assertNotIn("function growRewriteDraftToContent", script)

    def test_split_video_column_uses_runtime_9_by_16_measurement_for_safari(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        script = Path("static/app.js").read_text(encoding="utf-8")

        self.assertIn("--split-video-width", stylesheet)
        self.assertIn("grid-template-columns: var(--split-video-width", stylesheet)
        self.assertIn(".video {\n  position: relative;\n  width: var(--split-video-width);", stylesheet)
        self.assertIn("justify-self: start", stylesheet)
        self.assertIn("function syncSplitVideoColumnSize", script)
        self.assertIn("splitWorkbench.getBoundingClientRect()", script)
        self.assertIn("--split-video-height", stylesheet)
        self.assertIn('splitWorkbench.style.setProperty("--split-video-height"', script)

    def test_split_video_sets_and_clears_an_explicit_poster_for_cross_browser_previews(self):
        script = Path("static/app.js").read_text(encoding="utf-8")

        self.assertIn("function splitPosterSource", script)
        self.assertIn("splitVideo.poster = splitPosterSource(task?.posterFile)", script)
        self.assertIn('splitVideo.removeAttribute("poster")', script)
        self.assertIn("task?.posterStatus === \"pending\"", script)

    def test_page_reads_api_keys_from_local_env_without_a_configuration_ui(self):
        with TestClient(app) as client:
            response = client.get("/")

        page = ElementCollector()
        page.feed(response.text)

        self.assertEqual(response.status_code, 200)
        script = Path("static/app.js").read_text(encoding="utf-8")

        for element_id in ("settingsButton", "apiKeyModal", "media_serviceApiKey", "saveKeyButton"):
            self.assertNotIn(element_id, page.elements)
            self.assertNotIn(element_id, script)
        self.assertNotIn("/api/settings", script)

    def test_page_has_no_top_header_or_footer_module(self):
        page = Path("static/index.html").read_text(encoding="utf-8")

        self.assertNotIn("tool-topbar", page)
        self.assertNotIn("tool-footer", page)
        self.assertNotIn("media_service 已配置", page)

    def test_editing_workflow_status_is_labeled_as_pending_shoot(self):
        with TestClient(app) as client:
            response = client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.text.count('data-script-status-filter="editing" aria-checked="false"><span class="script-status-option-dot is-editing" aria-hidden="true"></span>待拍摄</button>'),
            1,
        )
        self.assertEqual(
            response.text.count('data-workflow-status="editing" aria-checked="false"><span class="script-status-option-dot is-editing" aria-hidden="true"></span>待拍摄</button>'),
            1,
        )

    def test_selected_script_status_menu_option_keeps_its_background_and_animates_its_dot_on_hover(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn(
            '.script-status-menu .cover-ratio-option[aria-checked="true"]:hover',
            stylesheet,
        )
        self.assertIn(
            '.script-status-menu .script-status-option:hover .script-status-option-dot',
            stylesheet,
        )
        self.assertIn("transform: scale(1.22)", stylesheet)
        self.assertIn("transition: transform 160ms ease", stylesheet)

    def test_cover_prompt_auxiliary_actions_align_left_while_submit_stays_right(self):
        html = Path("static/index.html").read_text(encoding="utf-8")
        base_styles = Path("ui-design-standard/apple-minimal.css").read_text(encoding="utf-8")
        app_styles = Path("static/styles.css").read_text(encoding="utf-8")
        html = re.sub(r'<link rel="stylesheet" href="/ui-design-standard/apple-minimal\.css[^>]*>', f"<style>{base_styles}</style>", html)
        html = re.sub(r'<link rel="stylesheet" href="/static/styles\.css[^>]*>', f"<style>{app_styles}</style>", html)
        html = re.sub(r'<script src="/static/app\.js[^>]*></script>', "", html)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1512, "height": 1000})
            page.set_content(html)
            page.evaluate("""() => {
                document.body.classList.remove("is-app-loading"); document.querySelector(".tool-layout").hidden = false; document.querySelector(".tool-layout").inert = false; document.querySelector("#workspaceGate").hidden = true;
                document.querySelector("#taskWorkspace").hidden = false;
                document.querySelector(".tool-layout").dataset.workspaceModule = "scripts";
                document.querySelector("#downloadForm").hidden = true;
                document.querySelector("#coverStage").hidden = false;
            }""")
            metrics = page.locator(".cover-prompt-actions").evaluate("""actions => {
                const prompt = document.querySelector("#coverPromptInput").getBoundingClientRect();
                const secondary = actions.querySelector(".cover-prompt-secondary-actions");
                const submit = document.querySelector("#coverGenerateButton").getBoundingClientRect();
                return {
                    promptLeft: prompt.left,
                    promptRight: prompt.right,
                    secondary: secondary ? {
                        left: secondary.getBoundingClientRect().left,
                        buttonIds: [...secondary.children].map(control => (
                            control.id === "coverRatioControl"
                                ? control.querySelector("#coverRatioButton").id
                                : control.id
                        )),
                    } : null,
                    submitRight: submit.right,
                };
            }""")
            page.close()
            browser.close()

        self.assertIsNotNone(metrics["secondary"])
        self.assertEqual(
            metrics["secondary"]["buttonIds"],
            ["coverRatioButton", "coverTitleGenerateButton", "coverReferencePicker", "coverSaveTemplateButton"],
        )
        self.assertEqual(round(metrics["secondary"]["left"] - metrics["promptLeft"]), 12)
        self.assertEqual(round(metrics["promptRight"] - metrics["submitRight"]), 12)

    def test_cover_prompt_matches_reference_height_without_obscuring_long_content(self):
        """Desktop prompt module must match the reference image while its text scrolls above the actions."""
        html = Path("static/index.html").read_text(encoding="utf-8")
        base_styles = Path("ui-design-standard/apple-minimal.css").read_text(encoding="utf-8")
        app_styles = Path("static/styles.css").read_text(encoding="utf-8")
        html = re.sub(r'<link rel="stylesheet" href="/ui-design-standard/apple-minimal\.css[^>]*>', f"<style>{base_styles}</style>", html)
        html = re.sub(r'<link rel="stylesheet" href="/static/styles\.css[^>]*>', f"<style>{app_styles}</style>", html)
        html = re.sub(r'<script src="/static/app\.js[^>]*></script>', "", html)
        long_prompt = "\n".join(
            f"第 {index:03d} 行：封面设计提示词应在编辑区域内滚动，不能挤压下方的操作和预览模块。"
            for index in range(100)
        )

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1512, "height": 742})
            page.set_content(html)
            metrics = page.evaluate("""prompt => {
                document.body.classList.remove("is-app-loading"); document.querySelector(".tool-layout").hidden = false; document.querySelector(".tool-layout").inert = false; document.querySelector("#workspaceGate").hidden = true;
                document.querySelector("#taskWorkspace").hidden = false;
                document.querySelector(".tool-layout").dataset.workspaceModule = "scripts";
                document.querySelector("#downloadForm").hidden = true;
                document.querySelector("#coverStage").hidden = false;
                document.querySelector("#coverResultsRegion").hidden = false;
                const promptInput = document.querySelector("#coverPromptInput");
                promptInput.textContent = prompt;
                promptInput.scrollTop = promptInput.scrollHeight;
                const rect = (selector) => {
                    const value = document.querySelector(selector).getBoundingClientRect();
                    return { top: value.top, bottom: value.bottom, height: value.height };
                };
                const text = promptInput.firstChild;
                const range = document.createRange();
                range.setStart(text, text.length - 1);
                range.setEnd(text, text.length);
                const lastLine = range.getBoundingClientRect();
                return {
                    prompt: rect("#coverPromptInput"),
                    shell: rect(".cover-prompt-shell"),
                    upload: rect("#coverUploadArea"),
                    actions: rect(".cover-prompt-actions"),
                    lastLine: { top: lastLine.top, bottom: lastLine.bottom },
                    scrollHeight: promptInput.scrollHeight,
                    clientHeight: promptInput.clientHeight,
                    actionPosition: getComputedStyle(document.querySelector(".cover-prompt-actions")).position,
                    promptPaddingBottom: getComputedStyle(promptInput).paddingBottom,
                };
            }""", long_prompt)
            page.close()
            browser.close()

        self.assertGreater(metrics["scrollHeight"], metrics["clientHeight"])
        self.assertEqual(round(metrics["shell"]["height"]), round(metrics["upload"]["height"]))
        self.assertEqual(round(metrics["prompt"]["height"]), round(metrics["upload"]["height"]))
        self.assertEqual(metrics["actionPosition"], "absolute")
        self.assertEqual(metrics["promptPaddingBottom"], "72px")
        self.assertLessEqual(metrics["lastLine"]["bottom"], metrics["actions"]["top"])
        self.assertEqual(round(metrics["prompt"]["bottom"] - metrics["actions"]["bottom"]), 12)

    def test_cover_prompt_uses_a_borderless_narrow_scrollbar(self):
        """A native-width or framed prompt scrollbar would make the cover editor visually noisy."""
        html = Path("static/index.html").read_text(encoding="utf-8")
        base_styles = Path("ui-design-standard/apple-minimal.css").read_text(encoding="utf-8")
        app_styles = Path("static/styles.css").read_text(encoding="utf-8")
        html = re.sub(r'<link rel="stylesheet" href="/ui-design-standard/apple-minimal\.css[^>]*>', f"<style>{base_styles}</style>", html)
        html = re.sub(r'<link rel="stylesheet" href="/static/styles\.css[^>]*>', f"<style>{app_styles}</style>", html)
        html = re.sub(r'<script src="/static/app\.js[^>]*></script>', "", html)
        long_prompt = "\n".join("封面提示词必须保持可读，滚动条不应干扰编辑体验。" for _ in range(100))

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1512, "height": 742})
            page.set_content(html)
            metrics = page.evaluate("""prompt => {
                document.body.classList.remove("is-app-loading"); document.querySelector(".tool-layout").hidden = false; document.querySelector(".tool-layout").inert = false; document.querySelector("#workspaceGate").hidden = true;
                document.querySelector("#taskWorkspace").hidden = false;
                document.querySelector(".tool-layout").dataset.workspaceModule = "scripts";
                document.querySelector("#downloadForm").hidden = true;
                document.querySelector("#coverStage").hidden = false;
                document.querySelector("#coverResultsRegion").hidden = false;
                const input = document.querySelector("#coverPromptInput");
                input.textContent = prompt;
                const scrollbar = getComputedStyle(input, "::-webkit-scrollbar");
                const track = getComputedStyle(input, "::-webkit-scrollbar-track");
                const thumb = getComputedStyle(input, "::-webkit-scrollbar-thumb");
                return {
                    scrollable: input.scrollHeight > input.clientHeight,
                    scrollbarWidth: scrollbar.width,
                    trackBackground: track.backgroundColor,
                    thumbBackground: thumb.backgroundColor,
                    thumbBorderTopWidth: thumb.borderTopWidth,
                    thumbBorderRadius: thumb.borderTopLeftRadius,
                };
            }""", long_prompt)
            page.close()
            browser.close()

        self.assertTrue(metrics["scrollable"])
        self.assertEqual(metrics["scrollbarWidth"], "6px")
        self.assertEqual(metrics["trackBackground"], "rgba(0, 0, 0, 0)")
        self.assertEqual(metrics["thumbBackground"], "rgba(29, 29, 31, 0.16)")
        self.assertEqual(metrics["thumbBorderTopWidth"], "0px")
        self.assertEqual(metrics["thumbBorderRadius"], "999px")

    def test_cover_preview_cards_fit_desktop_available_space(self):
        """Desktop preview cards grow within both the available height and combined aspect-ratio width."""
        html = Path("static/index.html").read_text(encoding="utf-8")
        base_styles = Path("ui-design-standard/apple-minimal.css").read_text(encoding="utf-8")
        app_styles = Path("static/styles.css").read_text(encoding="utf-8")
        html = re.sub(r'<link rel="stylesheet" href="/ui-design-standard/apple-minimal\.css[^>]*>', f"<style>{base_styles}</style>", html)
        html = re.sub(r'<link rel="stylesheet" href="/static/styles\.css[^>]*>', f"<style>{app_styles}</style>", html)
        html = re.sub(r'<script src="/static/app\.js[^>]*></script>', "", html)

        def measure(page, viewport):
            page.set_viewport_size(viewport)
            page.set_content(html)
            return page.evaluate("""() => {
                document.body.classList.remove("is-app-loading"); document.querySelector(".tool-layout").hidden = false; document.querySelector(".tool-layout").inert = false; document.querySelector("#workspaceGate").hidden = true;
                document.querySelector("#taskWorkspace").hidden = false;
                document.querySelector(".tool-layout").dataset.workspaceModule = "scripts";
                document.querySelector("#downloadForm").hidden = true;
                document.querySelector("#coverStage").hidden = false;
                document.querySelector("#coverStage").style.height = "calc(100vh - 83px)";
                document.querySelector("#coverResultsRegion").hidden = false;
                document.querySelector("#coverResultList").innerHTML = [
                    '<article class="cover-result-card is-portrait"><strong>3:4</strong></article>',
                    '<article class="cover-result-card is-landscape"><strong>4:3</strong></article>',
                ].join("");
                const firstCard = document.querySelector(".cover-result-card").getBoundingClientRect();
                const resultList = document.querySelector("#coverResultList").getBoundingClientRect();
                const lastCard = document.querySelector(".cover-result-card.is-landscape").getBoundingClientRect();
                return { cardHeight: firstCard.height, listHeight: resultList.height,
                    portraitRatio: firstCard.width / firstCard.height,
                    landscapeRatio: lastCard.width / lastCard.height,
                    lastRight: lastCard.right, listRight: resultList.right };
            }""")

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1512, "height": 1000})
            standard_viewport = measure(page, {"width": 1512, "height": 1000})
            tall_viewport = measure(page, {"width": 1920, "height": 1080})
            page.close()
            browser.close()

        for metrics in (standard_viewport, tall_viewport):
            self.assertGreater(metrics["cardHeight"], 0)
            self.assertLessEqual(metrics["cardHeight"], metrics["listHeight"])
            self.assertLessEqual(metrics["lastRight"], metrics["listRight"] + 1)
            self.assertAlmostEqual(metrics["portraitRatio"], 3 / 4, places=2)
            self.assertAlmostEqual(metrics["landscapeRatio"], 4 / 3, places=2)
        self.assertGreaterEqual(tall_viewport["cardHeight"], standard_viewport["cardHeight"])

    def test_cover_prompt_scrolls_without_overlapping_mobile_controls_or_preview(self):
        """Mobile cover prompts must remain scrollable and keep later modules below the editor."""
        html = Path("static/index.html").read_text(encoding="utf-8")
        base_styles = Path("ui-design-standard/apple-minimal.css").read_text(encoding="utf-8")
        app_styles = Path("static/styles.css").read_text(encoding="utf-8")
        html = re.sub(r'<link rel="stylesheet" href="/ui-design-standard/apple-minimal\.css[^>]*>', f"<style>{base_styles}</style>", html)
        html = re.sub(r'<link rel="stylesheet" href="/static/styles\.css[^>]*>', f"<style>{app_styles}</style>", html)
        html = re.sub(r'<script src="/static/app\.js[^>]*></script>', "", html)
        long_prompt = "\n".join(
            f"第 {index:03d} 行：移动端封面提示词应在编辑区域内滚动，不能遮挡下方模块。"
            for index in range(100)
        )

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            for viewport in ({"width": 390, "height": 844}, {"width": 390, "height": 568}):
                page = browser.new_page(viewport=viewport)
                page.set_content(html)
                metrics = page.evaluate("""prompt => {
                    document.body.classList.remove("is-app-loading"); document.querySelector(".tool-layout").hidden = false; document.querySelector(".tool-layout").inert = false; document.querySelector("#workspaceGate").hidden = true;
                    document.querySelector("#taskWorkspace").hidden = false;
                    document.querySelector(".tool-layout").dataset.workspaceModule = "scripts";
                    document.querySelector("#downloadForm").hidden = true;
                    document.querySelector("#coverStage").hidden = false;
                    document.querySelector("#coverResultsRegion").hidden = false;
                    const promptInput = document.querySelector("#coverPromptInput");
                    promptInput.textContent = prompt;
                    const rect = (selector) => {
                        const value = document.querySelector(selector).getBoundingClientRect();
                        return { top: value.top, bottom: value.bottom };
                    };
                    return {
                        prompt: rect("#coverPromptInput"),
                        actions: rect(".cover-prompt-actions"),
                        results: rect("#coverResultsRegion"),
                        scrollHeight: promptInput.scrollHeight,
                        clientHeight: promptInput.clientHeight,
                    };
                }""", long_prompt)
                page.close()

                self.assertGreater(metrics["scrollHeight"], metrics["clientHeight"])
                self.assertGreaterEqual(metrics["actions"]["top"], metrics["prompt"]["top"])
                self.assertLessEqual(metrics["actions"]["bottom"], metrics["prompt"]["bottom"])
                self.assertGreaterEqual(metrics["results"]["top"], metrics["prompt"]["bottom"] + 20)
            browser.close()


class DraftPanelLayoutTest(unittest.TestCase):
    """直接在新建脚本面板上校验素材区、显隐按钮与排版约定。"""

    def markup_and_panel(self):
        markup = Path("static/index.html").read_text(encoding="utf-8")
        panel = Path("static/draft-panel.js").read_text(encoding="utf-8")
        return markup, panel

    def test_new_script_button_moved_next_to_the_workflow_status(self):
        markup, panel = self.markup_and_panel()
        script = Path("static/app.js").read_text(encoding="utf-8")
        collector = ElementCollector()
        collector.feed(markup)

        sidebar = markup[markup.index('id="scriptSidebar"'):markup.index('id="workspaceContent"')]
        self.assertNotIn("newScriptButton", sidebar)
        self.assertEqual(collector.text_by_id["newScriptButton"], "新建脚本")
        self.assertIn("workspace-create-script", collector.elements["newScriptButton"]["attributes"]["class"])
        actions = markup[markup.index('id="workspaceStageHeader"'):markup.index('id="downloadForm"')]
        self.assertLess(actions.index("newScriptButton"), actions.index("scriptWorkflowStatusLabel"))
        self.assertIn('newScriptButton.addEventListener("click", openNewTaskForm);', script)
        self.assertIn("window.enterDraftPanel?.();", script)

    def test_script_list_visibility_toggle_is_gone_after_the_creation_module_split(self):
        markup, panel = self.markup_and_panel()
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        # 创作 owns the creation panel, so 脚本 has no list to hide and the toggle is removed.
        self.assertNotIn("toggleScriptSidebar", markup)
        self.assertNotIn("scriptListToggleControl", markup)
        self.assertNotIn("toggleScriptSidebar", panel)
        self.assertNotIn("listHidden", panel)
        self.assertNotIn("is-script-list-collapsed", panel)
        self.assertNotIn("is-script-sidebar-content-hidden", stylesheet)
        self.assertNotIn("is-script-list-collapsed", stylesheet)
        self.assertNotIn("contain: layout paint;", stylesheet)
        # The other module-visibility buttons keep their shared control styles.
        self.assertIn(".visibility-controls {", stylesheet)
        self.assertIn(".visibility-toggle {", stylesheet)
        self.assertIn('id="toggleSplitVideo"', markup)
        self.assertIn('id="toggleWriteStructure"', markup)
        # The 创作 entry sits between 选题 and 脚本 and keeps the shared navigation glyph style.
        order = [
            markup.index('data-workspace-module="today"'),
            markup.index('data-workspace-module="topics"'),
            markup.index('data-workspace-module="create"'),
            markup.index('data-workspace-module="scripts"'),
            markup.index('data-workspace-module="review"'),
        ]
        self.assertEqual(order, sorted(order), "侧栏顺序必须是 首页 → 选题 → 创作 → 脚本 → 复盘")
        create_entry = markup[order[2]:order[3]]
        self.assertIn('title="创作助手"', create_entry)
        self.assertIn('<span class="navigation-label">创作助手</span>', create_entry)
        self.assertIn('M4.5 19.5h15', create_entry, "创作 draws a pen outline")
        self.assertIn('viewBox="0 0 24 24"', create_entry)
        # Panels must not be widened by long user data.
        self.assertIn(".draft-field,\n.draft-field-row,\n.draft-picker,", stylesheet)
        self.assertIn(".topics-select-value { min-width: 0; overflow: hidden;", stylesheet)

    def test_asset_cards_give_hover_and_focus_feedback(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        # 卡片是可选对象，悬停只加深描边、不加阴影，也不改字重或尺寸，
        # 键盘聚焦时给出同样的反馈，并且不覆盖已选中卡片的深色描边。
        hover = re.search(
            r"\.asset-card:hover,\n\.structure-card:hover,\n\.asset-card:focus-within,\n\.structure-card:focus-within \{(?P<body>[^}]*)\}",
            stylesheet,
        )
        self.assertIsNotNone(hover)
        self.assertIn("border-color: var(--am-accent, #1d1d1f);", hover.group("body"))
        self.assertNotIn("box-shadow", hover.group("body"))
        card_rule = re.search(r"\.asset-card,\n\.structure-card \{(?P<body>[^}]*)\}", stylesheet)
        self.assertIsNotNone(card_rule)
        self.assertIn("transition: border-color 160ms ease;", card_rule.group("body"))
        self.assertIn(
            ".asset-card.is-selected:hover,\n.structure-card.is-selected:hover,",
            stylesheet,
        )
        self.assertIn("border-color: var(--am-accent, #1d1d1f);", stylesheet)
        # 卡片内的按钮跟着悬停一起响应，键盘聚焦同样有反馈。
        self.assertIn(
            ".asset-card-use:hover,\n.asset-card-use:focus-visible,\n.asset-card-icon:hover,\n.asset-card-icon:focus-visible {",
            stylesheet,
        )
        # 使用 / 使用结构 悬停时保留底色、只把描边变透明，尺寸不变。
        self.assertIn(
            ".asset-card-use:hover,\n.asset-card-use:focus-visible { border-color: transparent; }",
            stylesheet,
        )
        # 减少动态效果时不做过渡。
        self.assertIn("  .asset-card,\n  .structure-card { transition: none !important; }", stylesheet)

    def test_asset_grid_adapts_its_columns_to_the_available_room(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn(
            ".asset-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }",
            stylesheet,
        )
        # The card count follows the window, never the list toggle, so the panel only
        # stretches while the script list animates and the cards never re-pack.
        self.assertNotIn("is-script-list-collapsed .asset-grid", stylesheet)
        self.assertIn("@media (min-width: 1700px) {\n  .asset-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }", stylesheet)
        self.assertIn(
            "@media (max-width: 560px) {\n  .asset-grid { grid-template-columns: minmax(0, 1fr); }\n}",
            stylesheet,
        )
    def test_direct_create_panel_keeps_hooks_and_structures_apart(self):
        markup, panel = self.markup_and_panel()
        collector = ElementCollector()
        collector.feed(markup)

        for element_id in (
            "draftHookTab", "draftStructureTab", "draftEndingTab",
            "draftHookList", "draftStructureList", "draftEndingList",
            "draftTopicInput", "draftPointsInput", "draftAdvancedInput",
            "draftAgentButton", "draftManualButton", "draftPromptButton",
        ):
            self.assertIn(element_id, collector.elements, element_id)
        # 我的资产 is gone; custom material lives alongside presets in all three tabs.
        self.assertNotIn("我的资产", markup)
        self.assertNotIn('data-library-tab="asset"', markup)
        # The hook tab has no search box, and the structure preview stays in its own tab.
        hook_panel = markup[markup.index('id="draftHookListPanel"'):markup.index('id="draftStructureListPanel"')]
        self.assertNotIn("搜索", hook_panel)
        self.assertNotIn("结构预览", markup)
        # The hook tab renders only hooks, and the structure tab only structures.
        self.assertIn("function renderHooks() {", panel)
        self.assertIn("function renderStructures() {", panel)
        self.assertIn("window.enterDraftPanel = () => {", panel)

    def test_asset_editor_supports_hooks_and_structures_through_one_dialog(self):
        markup, panel = self.markup_and_panel()
        collector = ElementCollector()
        collector.feed(markup)

        self.assertIn("draft-asset-modal", collector.elements["draftAssetModal"]["attributes"]["class"])
        self.assertIn("hidden", collector.elements["draftAssetModal"]["attributes"])
        for element_id in ("draftAssetKindHook", "draftAssetKindStructure", "draftAssetKindEnding", "draftAssetNameInput",
                           "draftAssetContentInput", "draftAssetFormatField", "draftAssetNoteInput",
                           "draftAssetExampleInput", "saveDraftAssetButton", "deleteDraftAssetButton"):
            self.assertIn(element_id, collector.elements, element_id)
        self.assertIn('assetFormatField.hidden = true;', panel)
        self.assertIn('if (kind === "structure") body.format = "video";', panel)
        self.assertNotIn('if (!asset || asset.builtin) return;', panel)
        self.assertIn('if (!editingId) body.kind = kind;', panel)

    def test_prompt_preview_modal_matches_the_prompt_dialog_surface(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        # 生成指令预览 reuses the 配置提示词 surface: 760px wide and no hairline border.
        rule = re.search(r"#draftPromptModal \.modal-card \{(?P<body>[^}]*)\}", stylesheet)
        self.assertIsNotNone(rule)
        self.assertIn("width: min(760px, 100%);", rule.group("body"))
        self.assertIn("border: 0;", rule.group("body"))
        reference = re.search(r"#writePromptModal \.modal-card \{(?P<body>[^}]*)\}", stylesheet)
        self.assertIsNotNone(reference)
        self.assertIn("width: min(760px, 100%);", reference.group("body"))

    def test_agent_launch_and_return_surfaces_are_wired(self):
        panel = Path("static/draft-panel.js").read_text(encoding="utf-8")
        markup = Path("static/index.html").read_text(encoding="utf-8")
        collector = ElementCollector()
        collector.feed(markup)

        # 预览不创建脚本，生成才创建并复用同一个脚本 ID。
        self.assertIn('"/writing-agent/preview"', panel)
        self.assertIn('"/writing-agent"', panel)
        self.assertIn("state.scriptId = payload.scriptId || state.scriptId;", panel)
        self.assertIn("scriptId: state.scriptId,", panel)
        self.assertIn('if (creationNeedsTopic()) {', panel)
        # 回传直接生效，不再展示采用或忽略操作。
        self.assertNotIn("writingReturnNotice", collector.elements)
        self.assertNotIn("adoptWritingReturnButton", collector.elements)
        self.assertNotIn("/writing-return/adopt", panel)
        self.assertNotIn("/writing-return/discard", panel)
        self.assertIn("syncWritingReturn", panel)

    def test_creation_panel_matches_the_sidebar_top_and_bottom_margins(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        script = Path("static/app.js").read_text(encoding="utf-8")

        # The panel starts at the same top edge as the other modules and fills the
        # column height, so one gap is left at the bottom just like the sidebars.
        rule = re.search(r"\.draft-panel \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(rule)
        self.assertIn("grid-template-rows: auto minmax(0, 1fr);", rule.group("body"))
        self.assertIn("min-height: calc(100vh - var(--workspace-gap) * 2);", rule.group("body"))
        # An empty stage header would consume a grid row plus its gap in the creation view.
        self.assertIn('const workspaceStageHeader = document.querySelector("#workspaceStageHeader");', script)

    def test_advanced_settings_header_aligns_its_label_and_toggle(self):
        markup, _ = self.markup_and_panel()
        collector = ElementCollector()
        collector.feed(markup)
        self.assertEqual(collector.elements["draftAdvanced"]["tag"], "section")
        stylesheet = Path("static/styles.css").read_text()
        rule = re.search(r"\.draft-settings \.draft-advanced-head \{(?P<body>[^}]*)\}", stylesheet)
        self.assertIsNotNone(rule)
        self.assertIn("align-items: center", rule.group("body"))

    def test_pending_experiences_have_a_confirm_surface(self):
        markup, panel = self.markup_and_panel()
        collector = ElementCollector()
        collector.feed(markup)

        # 回传带来的经验只在用户采用后才进入提示词。
        for element_id in ("pendingExperiencesButton", "pendingExperiencesModal",
                           "pendingExperiencesList", "closePendingExperiencesButton",
                           "draftPendingButton"):
            self.assertIn(element_id, collector.elements, element_id)
        self.assertIn("pending-experiences-modal", collector.elements["pendingExperiencesModal"]["attributes"]["class"])
        self.assertIn('resolvePendingExperience(item.id, adopt)', panel)
        self.assertIn('body: JSON.stringify({ ids: [id], adopt })', panel)
        self.assertIn('"/writing-pending/resolve"', panel)
        self.assertIn('loadPendingExperiences(accountId);', panel)
        self.assertIn('draftPendingButton.disabled = !count;', panel)

    def test_draft_panel_script_is_loaded_with_the_other_workspace_scripts(self):
        markup = Path("static/index.html").read_text(encoding="utf-8")

        # Bumped again so the Agent 回传 auto-sync poll is picked up.
        self.assertRegex(markup, r'/static/draft-panel\.js\?v=[^" ]+')
        self.assertLess(markup.index("/static/app.js"), markup.index("/static/draft-panel.js"))
        self.assertLess(markup.index("/static/draft-panel.js"), markup.index("/static/topics.js"))




class HomeDashboardLayoutTest(unittest.TestCase):
    """The 首页 module: account totals, today's tasks, saved ideas, and the week."""

    def home_ids(self):
        markup = Path("static/index.html").read_text(encoding="utf-8")
        collector = ElementCollector()
        collector.feed(markup)
        inside = {
            element_id: element
            for element_id, element in collector.elements.items()
            if "homeContent" in element["ancestor_ids"]
        }
        return collector, inside, markup

    def test_home_module_owns_the_account_dashboard_controls(self):
        collector, inside, _markup = self.home_ids()

        self.assertIn("homeContent", collector.elements)
        self.assertIn("hidden", collector.elements["homeContent"]["attributes"])
        self.assertIn("tool-layout", collector.elements["homeContent"]["parent_class"])
        for element_id in (
            "homeTitle",
            "homeDate",
            "homeStatsList",
            "homeStatsMessage",
            "homeTaskCount",
            "homeTaskList",
            "homeTaskEmpty",
            "homeTaskMessage",
            "homeAddTaskButton",
            "homeTaskMoreButton",
            "homeWeekPlanButton",
            "homeWeekProgress",
            "homeWeekPercent",
            "homeWeekBar",
            "homeWeekMeta",
            "homeInspirationInput",
            "homeInspirationSourceInput",
            "homeInspirationSaveButton",
            "homeInspirationList",
            "homeInspirationMoreButton",
        ):
            self.assertIn(element_id, inside, element_id)

    def test_home_dialogs_and_scripts_follow_the_existing_modal_language(self):
        collector, _inside, markup = self.home_ids()

        for element_id in (
            "homeTaskModal",
            "homeTaskListModal",
            "homeInspirationModal",
            "homeConvertModal",
            "homeRescheduleModal",
        ):
            self.assertIn(element_id, collector.elements, element_id)
            self.assertIn("prompt-modal", collector.elements[element_id]["attributes"]["class"])
        self.assertIn("homeTaskRowMenu", collector.elements)
        self.assertIn("topics-row-menu", collector.elements["homeTaskRowMenu"]["attributes"]["class"])
        self.assertIn("hidden", collector.elements["homeTaskRowMenu"]["attributes"])

        # The module must load before the navigation module that reveals it.
        self.assertRegex(markup, r"/static/home\.js\?v=\d{8}-[a-z0-9-]+")
        self.assertLess(markup.index("/static/topics.js"), markup.index("/static/home.js"))
        self.assertLess(markup.index("/static/home.js"), markup.index("/static/workspace-navigation.js"))
        # Bumped again for the 监控模块 headings and panels.
        # Bumped again for the 作品动态 日期按钮字重对齐.
        # Bumped again for the 编辑阶段标题自动换行.
        # Bumped again for the 雷达模块 panels and segmented controls.
        # Bumped again for the 作品动态 数据监控标签与点赞曲线.
        # Bumped again for the 拆解视频 结果卡片合并文案与分析.
        self.assertRegex(markup, r"styles\.css\?v=\d{8}-[a-z0-9-]+")

    def test_home_drops_the_removed_modules_and_renames_the_navigation_entry(self):
        _collector, _inside, markup = self.home_ids()

        # 首页仍然不带这些旧模块；新的「今日 AI 选题建议」属于监控模块，
        # 所以这里把断言限定在首页区块内，而不是整份页面。
        home_section = markup[markup.index('id="homeContent"'):markup.index('id="breakdownContent"')]
        self.assertNotIn("今日简报", home_section)
        self.assertNotIn("AI 选题建议", home_section)
        self.assertNotIn("今日简报", markup)
        self.assertIn('id="homeAdvicePanel"', home_section)
        self.assertNotIn("静态示例", home_section)
        self.assertIn('data-workspace-module="today" title="工作概况"', markup)
        self.assertIn('<span class="navigation-label">工作概况</span>', markup)

    def test_home_stats_panel_owns_the_create_script_entry(self):
        collector, inside, markup = self.home_ids()

        self.assertIn("homeNewScriptButton", inside)
        button = inside["homeNewScriptButton"]
        self.assertIn("am-primary-action", button["attributes"]["class"])
        self.assertNotIn("home-task-action", button["attributes"]["class"])
        self.assertEqual("新建脚本", collector.text_by_id.get("homeNewScriptButton", "").strip())
        # The create entry sits in the heading row, not inside the totals panel.
        header = markup[markup.index('class="home-header"'):markup.index('class="home-layout"')]
        self.assertIn('id="homeNewScriptButton"', header)
        stats_panel = markup[markup.index('class="home-stats-panel"'):markup.index('id="homeTaskList"')]
        self.assertNotIn("homeNewScriptButton", stats_panel)
        self.assertIn('id="homeStatsList"', stats_panel)

    def test_home_heading_and_outer_spacing_follow_the_approved_layout(self):
        stylesheet = Path("static/home-dashboard.css").read_text(encoding="utf-8")
        self.assertIn("#homeContent .home-header { align-items:flex-start; }", stylesheet)
        self.assertIn("gap:16px", stylesheet)
        self.assertIn("margin:6px 0 0", stylesheet)
        markup = Path("static/index.html").read_text(encoding="utf-8")
        self.assertIn('/static/home-dashboard.css?v=20261019-home-heading-v2', markup)

    def test_breakdown_navigation_and_home_shortcut_coexist(self):
        """Keep the current sidebar order and add the approved homepage shortcut."""
        collector, _inside, markup = self.home_ids()

        actions = re.search(r'<div class="home-header-actions">(?P<body>.*?)</div>', markup, re.DOTALL)
        self.assertIsNotNone(actions)
        body = actions.group("body")
        self.assertIn('id="homeBreakdownButton"', body)
        self.assertIn('id="homeNewScriptButton"', body)
        nav = re.search(r'<nav class="workspace-navigation"[^>]*>(.*?)</nav>', markup, re.DOTALL).group(1)
        entries = re.findall(r'data-workspace-module="([^"]+)"', nav)
        # Recommendation navigation is paused.
        self.assertEqual(entries, ["today", "radar", "monitor", "split", "topics", "create", "scripts", "review"])
        entry = re.search(r'data-workspace-module="split".*?</button>', nav, re.DOTALL).group(0)
        self.assertIn('class="navigation-label">拆解视频</span>', entry)
        self.assertIn('<svg viewBox="0 0 24 24"', entry)
        self.assertIn('stroke="currentColor" stroke-width="1.6"', entry)

        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        actions_rule = re.search(r"\.home-header-actions \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(actions_rule)
        self.assertIn("display: flex", actions_rule.group("body"))
        self.assertIn("gap: 8px", actions_rule.group("body"))

    def test_home_stats_are_left_aligned_with_status_colors(self):
        stylesheet = Path("static/home-dashboard.css").read_text(encoding="utf-8")
        self.assertIn("justify-content:flex-start", stylesheet)
        self.assertIn("font-size:34px", stylesheet)
        for color in ("#929297", "#4d7dc4", "#d88a32", "#4b9469"):
            self.assertIn(color, stylesheet)

    def test_home_navigation_retains_existing_overview_glyph(self):
        _collector, _inside, markup = self.home_ids()
        nav_entry = re.search(r'data-workspace-module="today".*?</button>', markup, re.DOTALL)
        self.assertIsNotNone(nav_entry)
        self.assertEqual(nav_entry.group(0).count("<rect"), 4)

    def test_workspace_navigation_labels_use_the_larger_size(self):
        """The sidebar 首页/选题/创作/脚本/复盘 labels sit one step up from the old 14px."""
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        # The label inherits its size from the button, and the icon keeps its own 21px.
        self.assertIn(
            ".workspace-navigation button { display: flex; align-items: center; gap: 12px; "
            "min-height: 48px; padding: 10px 12px; border: 0; border-radius: 14px; "
            "background: transparent; color: var(--am-muted); font: inherit; font-size: 15px;",
            stylesheet,
        )
        self.assertIn(".workspace-navigation button > span:first-child { width: 20px; font-size: 21px;", stylesheet)
        # The collapsed rail is a separate compact presentation and keeps its own size.
        self.assertIn(".is-account-collapsed .navigation-label { display: block; font-size: 11px;", stylesheet)

    def test_review_trend_day_keeps_no_default_focus_ring(self):
        """Clicking a day in the 复盘 trend chart focuses its SVG group.

        Chrome then paints its default focus ring, which is taller than the plot area and
        reads as a stray blue border. Only the mouse-triggered ring is dropped; keyboard
        focus keeps the designed ring plus the dashed day marker.
        """
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        self.assertIn(".review-chart-day:focus:not(:focus-visible) { outline: none; }", stylesheet)
        # Keyboard focus keeps an indicator.
        self.assertIn(".review-chart-day:focus-visible { outline: 2px solid var(--am-accent);", stylesheet)
        # The dashed day marker stays as the focus cue in both cases.
        self.assertIn(".review-chart-day:focus-visible .review-chart-marker { opacity: 1; }", stylesheet)

    def test_home_panels_use_the_flat_card_language_and_stack_on_narrow_screens(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        panel_rule = re.search(r"\.home-panel \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(panel_rule)
        self.assertIn("border: 0;", panel_rule.group("body"))
        self.assertIn("border-radius: var(--am-radius-card)", panel_rule.group("body"))
        self.assertNotIn("1px solid", panel_rule.group("body"))
        self.assertIn("box-shadow: var(--am-shadow-soft)", panel_rule.group("body"))
        self.assertIn(".home-layout { grid-template-columns: minmax(0, 1fr); }", stylesheet)
        self.assertIn(".home-inspiration-row { grid-template-columns: minmax(0, 1fr); }", stylesheet)

        # The week keeps one project-coloured bar instead of a second accent colour.
        fill_rule = re.search(r"\.home-week-fill \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(fill_rule)
        self.assertIn("background: var(--am-accent)", fill_rule.group("body"))
        overdue_rule = re.search(r"\.home-task-overdue \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(overdue_rule)
        self.assertIn("align-self: center;", overdue_rule.group("body"))

        # 首页逾期标签沿用选题表格的胶囊样式，而不是单独把文字染红。
        self.assertIn("--am-overdue-bg: rgba(216, 138, 50, 0.14);", stylesheet)
        self.assertIn("--am-overdue-text: #a8641f;", stylesheet)
        for selector in (".topics-overdue", ".home-task-overdue"):
            badge_rule = re.search(
                re.escape(selector) + r" \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL
            )
            self.assertIsNotNone(badge_rule, selector + " keeps its overdue badge rule")
            body = badge_rule.group("body")
            self.assertIn("border-radius: 999px;", body)
            self.assertIn("background: var(--am-overdue-bg);", body)
            self.assertIn("color: var(--am-overdue-text);", body)
            self.assertNotIn("var(--am-red)", body)


class WeeklyTopicPlannerLayoutTest(unittest.TestCase):
    """The 选题 module: weekly plan controls, no search box, and its own flat card surface."""

    def topics_ids(self):
        markup = Path("static/index.html").read_text(encoding="utf-8")
        collector = ElementCollector()
        collector.feed(markup)
        return collector, {
            element_id: element
            for element_id, element in collector.elements.items()
            if "topicsContent" in element["ancestor_ids"]
        }

    def test_topics_module_owns_the_weekly_plan_controls(self):
        collector, inside = self.topics_ids()

        self.assertIn("topicsContent", collector.elements)
        self.assertIn("hidden", collector.elements["topicsContent"]["attributes"])
        self.assertIn("tool-layout", collector.elements["topicsContent"]["parent_class"])
        for element_id in (
            "topicsWeekRange",
            "topicsPreviousWeekButton",
            "topicsNextWeekButton",
            "topicsCurrentWeekButton",
            "topicForm",
            "topicTitleInput",
            "topicOutlineInput",
            "topicCategorySelect",
            "topicFormatSelect",
            "topicPublishDateInput",
            "topicMaterialsInput",
            "topicSubmitButton",
            "topicResetButton",
            "topicTargetsButton",
            "topicProgressList",
            "topicConfirmButton",
            "topicCategoryTabs",
            "topicsTableBody",
            "topicsEmptyState",
        ):
            self.assertIn(element_id, inside, element_id)

    def test_weekly_topic_list_has_no_search_or_status_filter(self):
        collector, inside = self.topics_ids()

        for element_id in inside:
            self.assertIsNone(re.search(r"search", element_id, re.IGNORECASE), element_id)
            self.assertIsNone(re.search(r"statusfilter|status-filter", element_id, re.IGNORECASE), element_id)
        for element in inside.values():
            self.assertNotEqual(element["attributes"].get("type"), "search")
        section_end = "".join(
            collector.text_by_id.get(element_id, "") for element_id in inside if element_id != "topicsContent"
        )
        self.assertNotIn("搜索", section_end)

    def test_topic_dialogs_and_scripts_follow_the_existing_modal_language(self):
        collector, _inside = self.topics_ids()

        for element_id in ("topicEditModal", "topicTargetsModal", "topicDeleteModal"):
            self.assertIn(element_id, collector.elements, element_id)
            self.assertIn("prompt-modal", collector.elements[element_id]["attributes"]["class"])
        # The row menu floats next to the dialogs so a scrolling table cannot clip it.
        self.assertIn("topicRowMenu", collector.elements)
        self.assertIn("topics-row-menu", collector.elements["topicRowMenu"]["attributes"]["class"])
        self.assertIn("hidden", collector.elements["topicRowMenu"]["attributes"])

        markup = Path("static/index.html").read_text(encoding="utf-8")
        app_index = markup.index("/static/app.js")
        topics_index = markup.index("/static/topics.js")
        navigation_index = markup.index("/static/workspace-navigation.js")
        self.assertLess(app_index, topics_index)
        self.assertLess(topics_index, navigation_index)
        # Bumped again for the 监控模块 headings and panels.
        # Bumped again for the 作品动态 日期按钮字重对齐.
        # Bumped again for the 编辑阶段标题自动换行.
        # Bumped again for the 雷达模块 panels and segmented controls.
        # Bumped again for the 作品动态 数据监控标签与点赞曲线.
        # Bumped again for the 拆解视频 结果卡片合并文案与分析.
        self.assertRegex(markup, r"styles\.css\?v=\d{8}-[a-z0-9-]+")

    def test_topics_layout_stacks_the_form_and_summary_on_narrow_screens(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        grid_rule = re.search(r"\.topics-plan-grid \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        panel_rule = re.search(r"\.topics-panel \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        table_rule = re.search(r"\.topics-table \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(grid_rule)
        self.assertIn("grid-template-columns: minmax(0, 2.1fr) minmax(280px, 1fr)", grid_rule.group("body"))
        self.assertIsNotNone(panel_rule)
        self.assertIn("border-radius: var(--am-radius-card)", panel_rule.group("body"))
        self.assertIsNotNone(table_rule)
        self.assertIn("min-width: 880px", table_rule.group("body"))
        self.assertIn(".topics-plan-grid { grid-template-columns: minmax(0, 1fr); }", stylesheet)
        self.assertIn(".topics-field-row { grid-template-columns: minmax(0, 1fr); }", stylesheet)
        self.assertIn(".topics-progress-fill", stylesheet)
        self.assertIn(".topics-status-dot.is-published { background: #4b9469; }", stylesheet)
        # The base .am-field textarea default is 220px; the short outline must override it.
        outline_rule = re.search(r"\.am-field textarea\.topics-outline,\n\.prompt-modal \.am-field textarea\.topics-outline \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(outline_rule)
        self.assertIn("min-height: 76px", outline_rule.group("body"))

    def test_topic_panels_share_one_flat_height_and_center_their_cells(self):
        """Reviewed layout: borderless panels, one row height, and vertically centered cells."""
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        grid_rule = re.search(r"\.topics-plan-grid \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        panel_rule = re.search(r"\.topics-panel \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        cell_rule = re.search(r"\.topics-table tbody td \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        summary_rule = re.search(r"\.topics-summary-panel \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        confirm_rule = re.search(r"\.topics-confirm-button \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)

        # Both top panels stretch to the taller one, so the plan card matches the form.
        self.assertNotIn("align-items: start", grid_rule.group("body"))
        # The reviewed cards dropped their hairline border.
        self.assertIn("border: 0;", panel_rule.group("body"))
        self.assertNotIn("1px solid", panel_rule.group("body"))
        # A stretched card keeps its action block on the bottom edge.
        self.assertIsNotNone(summary_rule)
        self.assertIn("display: flex", summary_rule.group("body"))
        self.assertIsNotNone(confirm_rule)
        self.assertIn("margin-top: auto", confirm_rule.group("body"))
        # Every cell — chips, date, status, and row actions — shares one vertical axis.
        self.assertIsNotNone(cell_rule)
        self.assertIn("vertical-align: middle", cell_rule.group("body"))
        self.assertNotIn("vertical-align: top", cell_rule.group("body"))

    def test_week_navigator_keeps_the_arrows_close_to_the_range(self):
        """The arrows hug the week label instead of sitting on the control edges."""
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        range_rule = re.search(r"\.topics-week-range \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(range_rule)
        self.assertIn("min-width: 112px", range_rule.group("body"))
        self.assertNotIn("min-width: 152px", stylesheet)
        self.assertNotIn(".topics-week-range { min-width: 128px; }", stylesheet)

    def test_topic_pickers_reuse_the_row_menu_surface(self):
        """选题分类 / 内容形式 open a styled menu instead of a native select popup."""
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        markup = Path("static/index.html").read_text(encoding="utf-8")

        # Both floating menus share one borderless surface, so the two paths cannot drift.
        surface = re.search(r"\.topics-row-menu,\n\.topics-select-menu \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(surface)
        self.assertIn("border: 0;", surface.group("body"))
        self.assertNotIn("1px solid", surface.group("body"))
        self.assertIn("border-radius: 14px", surface.group("body"))
        self.assertIn("box-shadow: var(--am-shadow-float)", surface.group("body"))
        options = re.search(r"\.topics-row-menu button,\n\.topics-select-menu button \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(options)
        self.assertIn("border-radius: 9px", options.group("body"))
        self.assertIn("font-size: 13px", options.group("body"))
        # The picker anchors under its own control; the row menu is positioned by script.
        self.assertIn(".topics-select-menu {\n  position: absolute;\n  top: calc(100% + 6px);", stylesheet)
        self.assertIn(".topics-row-menu { position: fixed; }", stylesheet)
        self.assertIn(".topics-select-control { position: relative; }", stylesheet)
        # The edit dialog's four fields need two columns so the date inputs fit.
        self.assertIn(".topic-edit-modal .topics-field-row { grid-template-columns: repeat(2, minmax(0, 1fr)); }", stylesheet)

        # No native select may come back for these fields; a hidden input holds the value.
        self.assertNotIn("<select", markup)
        for key, input_id in (
            ("category", "topicCategorySelect"),
            ("format", "topicFormatSelect"),
            ("editCategory", "topicEditCategorySelect"),
            ("editFormat", "topicEditFormatSelect"),
        ):
            self.assertIn('data-topic-picker="' + key + '"', markup)
            field_start = markup.index('data-topic-picker="' + key + '"')
            field = markup[field_start:field_start + 400]
            self.assertIn('class="topics-select-control"', field, key)
            self.assertIn('id="' + input_id + '" type="hidden"', field, key)


class BreakdownScrollbarTest(unittest.TestCase):
    """Every scroll container in 拆解视频 has to declare both halves of the thin
    scrollbar. `scrollbar-width: thin` alone is Firefox only, so Chromium fell back
    to the classic system bar and the 拆解记录 column intermittently rendered a much
    thicker bar than the 脚本 list beside it."""

    def test_module_scroll_containers_pin_the_thin_webkit_scrollbar(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        for selector in (".breakdown-list", ".breakdown-analysis-body", ".transcript"):
            with self.subTest(selector=selector):
                self.assertIn(
                    selector + "::-webkit-scrollbar {\n  width: 6px;\n}",
                    stylesheet,
                    selector + " must pin the WebKit bar to 6px, not leave it at auto",
                )
                self.assertIn(
                    selector + "::-webkit-scrollbar-track {\n  background: transparent;\n}",
                    stylesheet,
                )
                thumb = re.search(
                    re.escape(selector) + r"::-webkit-scrollbar-thumb \{(?P<body>.*?)\n\}",
                    stylesheet,
                    re.DOTALL,
                )
                self.assertIsNotNone(thumb, selector + " needs a translucent rounded thumb")
                self.assertIn("border: 0", thumb.group("body"))
                self.assertIn("border-radius: 999px", thumb.group("body"))

    def test_module_scroll_containers_also_keep_the_firefox_half(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        # Anchor on the start of the selector line: #breakdownContentPanel also
        # scopes .breakdown-analysis-body and would otherwise match first.
        for selector in (".breakdown-list", ".breakdown-analysis-body", ".transcript"):
            with self.subTest(selector=selector):
                match = re.search(
                    r"\n" + re.escape(selector) + r" \{(?P<body>.*?)\n\}",
                    stylesheet,
                    re.DOTALL,
                )
                self.assertIsNotNone(match, selector + " rule is missing")
                self.assertIn("scrollbar-width: thin", match.group("body"))
                self.assertIn("scrollbar-color: rgba(29, 29, 31, 0.16) transparent", match.group("body"))


class BreakdownHeaderTest(unittest.TestCase):
    """拆解视频 不再自带页面大标题：模块直接从「拆解记录 + 工作区」开始，
    「新建拆解」挪到右侧工作结果区的右上角，标题框单独限宽。"""

    def test_module_drops_its_page_heading(self):
        with TestClient(app) as client:
            response = client.get("/")

        collector = ElementCollector()
        collector.feed(response.text)

        self.assertEqual(response.status_code, 200)
        self.assertNotIn('class="breakdown-header"', response.text)
        self.assertNotIn("粘贴一条分享链接，下载并转成文字后在这里拆解", response.text)
        self.assertNotIn("breakdown-subtitle", response.text)
        # 模块去掉标题栏后，工作区（拆解记录 + 结果）直接顶在模块最上面。
        module = re.search(r'<section id="breakdownContent".*?</section>', response.text, re.DOTALL)
        self.assertIsNotNone(module)
        self.assertRegex(
            module.group(0),
            r'<section id="breakdownContent"[^>]*>\s*<div class="breakdown-layout">',
        )
        self.assertIn("breakdown-result-buttons", collector.elements["breakdownNewButton"]["parent_class"])

    def test_result_title_box_is_capped_and_the_actions_sit_at_the_right(self):
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        heading = re.search(r"\.breakdown-result-heading \{(?P<body>[^}]+)\}", stylesheet)
        self.assertIsNotNone(heading, ".breakdown-result-heading rule is missing")
        self.assertIn("max-width: 632px", heading.group("body"))
        self.assertIn("min-width: 0", heading.group("body"))

        actions = re.search(r"\.breakdown-result-actions \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(actions, ".breakdown-result-actions rule is missing")
        self.assertIn("margin-left: auto", actions.group("body"))

        source = Path("static/breakdown.js").read_text(encoding="utf-8")
        self.assertIn("const RESULT_TITLE_LIMIT = 40;", source, "结果标题只显示前 40 个字")
        self.assertIn("dom.resultTitle.textContent = resultTitleText(record.title);", source)

    def test_result_card_follows_the_window_height(self):
        """结果卡片和拆解记录栏一样按窗口高度伸缩，工作台行吃掉剩余高度。"""
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        card = re.search(r"\.breakdown-result \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(card, ".breakdown-result rule is missing")
        body = card.group("body")
        self.assertIn("height: calc(100vh - 30px)", body, "卡片与拆解记录栏同高")
        self.assertIn("grid-template-rows: auto minmax(0, 1fr) auto auto", body, "工作台行是唯一可伸缩行")

        workbench = re.search(r"#breakdownWorkbench \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(workbench, "#breakdownWorkbench rule is missing")
        workbench_body = workbench.group("body")
        self.assertNotIn("66vh", workbench_body, "工作台高度改由卡片网格行决定")
        self.assertIn("height: auto", workbench_body)
        # 视频列按 9:16 从行高换算，「文案 / 分析」这一列留 220px，超出后不再继续长高。
        self.assertIn("max-height: max(320px, calc((100cqw - 220px - 14px) * 16 / 9))", workbench_body)

        # 窄屏堆叠时退回原来的定高工作台，卡片不再占满窗口。
        narrow = re.search(
            r"@media \(max-width: 1080px\) \{\n  \.breakdown-layout \{(?P<body>.*?)\n\}",
            stylesheet,
            re.DOTALL,
        )
        self.assertIsNotNone(narrow, "窄屏堆叠的媒体查询缺失")
        self.assertIn("height: clamp(360px, 66vh, 560px)", narrow.group("body"))
        self.assertIn(".breakdown-result {", narrow.group("body"))

    def test_timeline_vertical_padding_is_tightened(self):
        """音轨上下的留空收紧：时间块内边距、轨道高度与提示间距都变小。"""
        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")

        timeline = re.search(r"#breakdownResult \.timeline \{(?P<body>.*?)\n\}", stylesheet, re.DOTALL)
        self.assertIsNotNone(timeline, "结果页时间块需要单独收紧间距")
        self.assertIn("padding: 12px 16px 10px", timeline.group("body"))

        track = re.search(r"#breakdownTrack \{ height: 60px; \}", stylesheet)
        self.assertIsNotNone(track, "结果页轨道高度单独收紧到 60px")

        # 轨道内的刻度、时钟、波形、定位线与时间气泡一起跟着上移。
        for rule in (
            "#breakdownTrack .ticks { top: 2px; }",
            "#breakdownTrack .clock { top: 20px; }",
            "#breakdownTrack .wave { bottom: 3px; }",
            "#breakdownTrack .playhead { top: 12px; bottom: 3px; }",
            "#breakdownTrack .playhead span { top: -24px; }",
            "#breakdownResult .hint { margin-top: 8px; }",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, stylesheet)

    def test_new_breakdown_button_sits_inside_the_top_of_the_result_card(self):
        """「新建拆解」留在结果卡片内部的顶部，不跑到模块外面。"""
        with TestClient(app) as client:
            response = client.get("/")

        collector = ElementCollector()
        collector.feed(response.text)

        card = re.search(
            r'<section id="breakdownResult"[^>]*>(?P<body>.*?)<div id="breakdownWorkbench"',
            response.text,
            re.DOTALL,
        )
        self.assertIsNotNone(card, "拆解结果卡片缺失")
        head = card.group("body")
        self.assertIn('id="breakdownNewButton"', head, "新建拆解在结果卡片内部")
        self.assertIn('id="breakdownResultTitle"', head)
        self.assertLess(head.index('id="breakdownResultTitle"'), head.index('id="breakdownNewButton"'))
        # 卡片标题栏是卡片的第一个子元素，排在面板工作区之前。
        self.assertTrue(head.lstrip().startswith("<header"), "标题栏是结果卡片的第一个子元素")
        self.assertIn("breakdown-result-buttons", collector.elements["breakdownNewButton"]["parent_class"])

    def test_record_actions_share_one_top_right_group(self):
        markup = Path("static/index.html").read_text(encoding="utf-8")
        collector = ElementCollector()
        collector.feed(markup)
        for element_id in ("breakdownNewButton", "breakdownActionsButton", "breakdownDeleteButton"):
            self.assertIn("breakdownResult", collector.elements[element_id]["ancestor_ids"])
        for element_id in ("breakdownCollectCopyButton", "breakdownAddTopicButton", "breakdownDeleteButton"):
            self.assertIn("breakdownActionsPanel", collector.elements[element_id]["ancestor_ids"])
        self.assertNotIn("breakdownPanelControls", collector.elements)

    def test_topic_modal_reuses_the_monitor_field_spec(self):
        """「拆解视频 → 加入到选题」的字段沿用「监控 → 加入选题」的 home-field 规范：
        标签、控件与间距由同一套 class 决定，两处弹窗不能再分叉。"""
        with TestClient(app) as client:
            response = client.get("/")

        breakdown = re.search(
            r'<div id="breakdownTopicModal"[^>]*>(?P<body>.*?)<div id="breakdownDeleteModal"',
            response.text,
            re.DOTALL,
        )
        monitor = re.search(
            r'<div id="monitorTopicModal"[^>]*>(?P<body>.*?)<div id="radarKeywordModal"',
            response.text,
            re.DOTALL,
        )
        self.assertIsNotNone(breakdown, "加入到选题弹窗缺失")
        self.assertIsNotNone(monitor, "监控的加入选题弹窗缺失")
        body = breakdown.group("body")

        for shared in ("home-modal-hint", "home-field", "home-field-label", "home-message"):
            self.assertIn(shared, monitor.group("body"), "监控弹窗的现有规范变了：" + shared)
            self.assertIn(shared, body, shared + " 要和监控弹窗保持一致")
        # 拆解弹窗自己那套字段样式退场，避免同一件事有两套外观。
        self.assertNotIn("breakdown-label", body)
        self.assertNotIn("breakdown-field", body)
        self.assertNotIn("breakdown-form-message", body)
        self.assertIn('class="home-field" for="breakdownTopicDateInput"', body, "日期输入沿用同一套字段外壳")
        for picker in ("week", "category", "format"):
            self.assertIn(f'data-breakdown-picker="{picker}"', body)
        self.assertEqual(body.count('class="topics-select-control"'), 3, "周、分类与形式都走选题模块的下拉控件")
        # 字段与监控弹窗对齐：标题 + 计划周 + 分类 / 形式 / 计划发布 + 一句话大纲。
        for field_id in (
            'id="breakdownTopicTitleInput"',
            'id="breakdownTopicFormatSelect"',
            'id="breakdownTopicOutlineInput"',
        ):
            self.assertIn(field_id, body, field_id + " 要和监控弹窗一样出现在这里")
        for label in ("选题标题", "内容形式", "一句话大纲（选填）"):
            self.assertIn(label, body, "缺少和监控弹窗一致的字段：" + label)
        fields = ElementCollector()
        fields.feed(response.text)
        for field_id in ("breakdownTopicOutlineInput", "monitorTopicOutlineInput"):
            outline = fields.elements[field_id]
            self.assertEqual(outline["tag"], "textarea")
            self.assertTrue(
                {"am-textarea", "topics-outline"}.issubset(outline["attributes"].get("class", "").split()),
                field_id + " 大纲沿用选题模块的文本框样式，允许附加共享样式类",
            )
        # 与监控弹窗同样的分组：整宽字段在前，短字段收进 home-field-row 两列。
        row = re.search(r'<div class="home-field-row">(?P<fields>.*?)</div>\s*\n\s*<label class="home-field" for="breakdownTopicOutlineInput"', body, re.DOTALL)
        self.assertIsNotNone(row, "短字段要收进 home-field-row")
        for grouped in (
            'data-breakdown-picker="category"',
            'data-breakdown-picker="format"',
            'id="breakdownTopicDateInput"',
        ):
            self.assertIn(grouped, row.group("fields"), grouped)
        self.assertLess(
            body.index('data-breakdown-picker="week"'),
            body.index('class="home-field-row"'),
            "计划周整宽放在分组之上：完整日期放进两列会被截断",
        )

        stylesheet = Path("static/styles.css").read_text(encoding="utf-8")
        # 内容区不再单独设一套间距（字段节奏由 .modal-content 与 .home-field 决定），
        # 但因为比监控那份多一行「计划周」，矮窗口下要比监控更早顶到屏幕，
        # 所以按 .review-factor-modal 的既有做法给它限高滚动，头尾按钮不被裁掉。
        self.assertNotIn(".breakdown-topic-modal .home-field-row", stylesheet)
        guard = re.search(r"\.breakdown-topic-modal \.modal-content \{(?P<body>[^}]*)\}", stylesheet)
        self.assertIsNotNone(guard, "弹窗内容区需要限高，矮窗口下才不会被裁掉")
        self.assertIn("max-height", guard.group("body"))
        self.assertIn("overflow-y: auto", guard.group("body"))
        self.assertIn(".home-field { display: grid; gap: 6px; }", stylesheet)

    def test_results_and_full_transcript_are_visible_in_separate_columns(self):
        markup = Path("static/index.html").read_text(encoding="utf-8")
        collector = ElementCollector()
        collector.feed(markup)
        self.assertIn("hidden", collector.elements["breakdownPanelTabs"]["attributes"])
        self.assertIn("breakdownContentPanel", collector.elements["breakdownAnalysisBody"]["ancestor_ids"])
        for element_id in ("breakdownVideo", "breakdownTranscript", "breakdownCopyTranscript", "breakdownDownloadSrt"):
            self.assertIn("breakdownVideoPanel", collector.elements[element_id]["ancestor_ids"])
        self.assertIn("controls", collector.elements["breakdownVideo"]["attributes"])
        self.assertIn("checked", collector.elements["breakdownFollowPlayback"]["attributes"])
        self.assertIn("/static/breakdown-results.css?v=", markup)
        self.assertNotIn("收起全文", markup)


if __name__ == "__main__":
    unittest.main()
