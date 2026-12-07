import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright


PROJECT_ROOT = Path(__file__).resolve().parents[1]
STYLESHEET_CONTENT = (PROJECT_ROOT / "static" / "styles.css").read_text(encoding="utf-8")
BASE_STYLESHEET_CONTENT = (PROJECT_ROOT / "ui-design-standard" / "apple-minimal.css").read_text(encoding="utf-8")


def publish_stage_fixture(parent_height: int = 900, parent_width: int = 1280) -> str:
    return f"""
    <style>
      {BASE_STYLESHEET_CONTENT}
      {STYLESHEET_CONTENT}
      html, body {{ margin: 0; }}
      .fixture-parent {{
        width: {parent_width}px;
        height: {parent_height}px;
        display: grid;
        grid-template-rows: minmax(0, 1fr);
      }}
    </style>
    <main class="fixture-parent">
      <section id="publishStage" class="workflow-stage publish-stage" aria-label="发布设置">
        <header class="section-head">
          <div><h3 class="am-section-title">发布</h3><p class="stage-description">确认发布渠道和文案后再进行发布。</p></div>
          <p id="publishAssetsStatus" class="publish-assets-sync-status" hidden></p>
        </header>
        <div class="publish-workbench">
          <section class="publish-assets-panel">
            <div class="publish-assets-grid">
              <div class="publish-asset-item publish-video-asset"><div><strong>发布视频</strong><span>已选择 video.mp4</span></div><label class="am-secondary-action publish-file-action">选择视频<input type="file" /></label></div>
              <div class="publish-cover-assets">
                <div class="publish-asset-item"><div><strong>3:4 封面</strong><span>已生成，默认使用</span></div><label class="am-secondary-action publish-file-action">替换<input type="file" /></label></div>
                <div class="publish-asset-item"><div><strong>4:3 封面</strong><span>已生成，默认使用</span></div><label class="am-secondary-action publish-file-action">替换<input type="file" /></label></div>
              </div>
            </div>
          </section>
          <div class="draft-mode-tabs publish-draft-tabs" role="tablist" aria-label="发布文案平台">
            <button class="draft-mode-tab is-active" type="button" role="tab" aria-selected="true" aria-controls="douyinPanel">抖音</button>
            <button class="draft-mode-tab" type="button" role="tab" aria-selected="false" aria-controls="channelsPanel">视频号</button>
          </div>
          <div class="publish-draft-panels">
              <section id="douyinPanel" class="publish-draft-editor" role="tabpanel">
                <label class="am-field"><span>标题</span><span class="publish-title-input-shell"><input class="am-input" value="抖音标题" /><span class="publish-title-count">4/30</span></span></label>
                <label class="am-field"><span>作品描述</span><textarea id="douyinDescription" class="am-textarea">抖音描述</textarea></label>
                <label class="am-field"><span>话题</span><input class="am-input" value="#话题" /></label>
                <div class="publish-draft-actions"><button class="am-primary-action" type="button">保存抖音文案</button></div>
                <div class="publish-platform-automation"><div class="publish-platform-status"><span>尚未检查登录状态</span><div><button type="button">检查</button><button type="button">登录</button></div></div><button class="publish-fill-action" type="button">打开并自动填充</button><div class="publish-task-region"><p>尚未开始。</p><button type="button" hidden>重试</button></div></div>
              </section>
              <section id="channelsPanel" class="publish-draft-editor" role="tabpanel" hidden>
                <label class="am-field"><span>短标题</span><input class="am-input" value="视频号标题" /></label>
                <label class="am-field"><span>视频描述</span><textarea id="channelsDescription" class="am-textarea">视频号描述</textarea></label>
                <label class="am-field"><span>话题</span><input class="am-input" value="#话题" /></label>
                <div class="publish-draft-actions"><button class="am-primary-action" type="button">保存视频号文案</button></div>
                <div class="publish-platform-automation"><div class="publish-platform-status"><span class="is-logged-in">已登录</span><div><button type="button">检查</button><button type="button">登录</button></div></div><button class="publish-fill-action" type="button">打开并自动填充</button><div class="publish-task-region"><p>尚未开始。</p><button type="button" hidden>重试</button></div></div>
              </section>
          </div>
        </div>
      </section>
    </main>
    <div id="typographyReference" class="draft-settings">
      <label class="draft-field"><span class="draft-field-label">参考字段标签</span><input class="am-input" type="text" /></label>
    </div>
    """


class PublishStageCompactHeightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.browser = cls.playwright.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def test_publish_cards_follow_content_instead_of_filling_a_tall_parent(self):
        page = self.browser.new_page(viewport={"width": 1512, "height": 1000})
        page.set_content(publish_stage_fixture())
        metrics = page.locator("#publishStage").evaluate("""stage => {
          const parent = stage.parentElement.getBoundingClientRect();
          const stageRect = stage.getBoundingClientRect();
          const editors = [...stage.querySelectorAll('.publish-draft-editor:not([hidden])')].map((editor) => editor.getBoundingClientRect());
          const douyin = stage.querySelector('#douyinDescription').getBoundingClientRect();
          const assets = stage.querySelector('.publish-assets-panel').getBoundingClientRect();
          const assetItems = [...stage.querySelectorAll('.publish-asset-item')].map((item) => item.getBoundingClientRect());
          return {
            parentHeight: parent.height,
            stageHeight: stageRect.height,
            editorHeights: editors.map((editor) => editor.height),
            descriptionHeight: douyin.height,
            assetsHeight: assets.height,
            assetItemTops: assetItems.map((item) => Math.round(item.top)),
          };
        }""")
        page.close()

        self.assertLess(metrics["stageHeight"], metrics["parentHeight"])
        self.assertTrue(all(height < metrics["parentHeight"] for height in metrics["editorHeights"]))
        self.assertEqual(round(metrics["descriptionHeight"]), 120)
        self.assertLess(metrics["assetsHeight"], 240)
        # The three asset cards now stack down the rail in DOM order.
        self.assertEqual(
            metrics["assetItemTops"],
            sorted(metrics["assetItemTops"]),
        )
        self.assertEqual(len(set(metrics["assetItemTops"])), 3)

    def test_publish_draft_typography_keeps_regular_weight_and_muted_labels(self):
        """Publication labels have their own compact typography; input text stays regular."""

        page = self.browser.new_page(viewport={"width": 1512, "height": 1000})
        page.set_content(publish_stage_fixture())
        metrics = page.evaluate(
            """() => {
              const typography = (selector) => {
                const style = getComputedStyle(document.querySelector(selector));
                return {
                  fontSize: style.fontSize,
                  fontWeight: style.fontWeight,
                  color: style.color,
                };
              };
              return {
                referenceLabel: typography('#typographyReference .draft-field-label'),
                publishLabel: typography('#douyinPanel .am-field > span'),
                titleInput: typography('#douyinPanel .am-input'),
                description: typography('#douyinDescription'),
                descriptionHeight: document.querySelector('#douyinDescription').getBoundingClientRect().height,
                titleCount: typography('#douyinPanel .publish-title-count'),
                pendingStatus: typography('#douyinPanel .publish-platform-status > span'),
                loggedInStatus: typography('#channelsPanel .publish-platform-status > span'),
                taskStatus: typography('#douyinPanel .publish-task-region p'),
                assetSpan: typography('.publish-asset-item span'),
              };
            }"""
        )
        page.close()

        self.assertEqual(
            metrics["publishLabel"],
            {"fontSize": "12.48px", "fontWeight": "400", "color": "rgb(107, 107, 114)"},
            "publish labels keep their compact muted styling",
        )
        self.assertEqual(metrics["publishLabel"]["fontWeight"], "400")
        # The inherited weight must not turn the control text or placeholder bold.
        self.assertEqual(metrics["titleInput"]["fontWeight"], "400")
        self.assertEqual(metrics["description"]["fontWeight"], "400")
        self.assertEqual(round(metrics["descriptionHeight"]), 120)
        self.assertEqual(
            metrics["titleCount"],
            {"fontSize": "11.52px", "fontWeight": "400", "color": "rgb(155, 155, 161)"},
        )
        self.assertEqual(metrics["pendingStatus"]["color"], "rgb(134, 134, 140)")
        self.assertEqual(metrics["taskStatus"]["color"], "rgb(134, 134, 140)")
        # The green logged-in state and the untouched asset rail keep their own colors.
        self.assertEqual(metrics["loggedInStatus"]["color"], "rgb(0, 133, 33)")
        self.assertEqual(metrics["assetSpan"]["color"], "rgb(110, 110, 115)")

    def test_publish_assets_and_platform_cards_stack_without_horizontal_overflow_on_mobile(self):
        page = self.browser.new_page(viewport={"width": 390, "height": 844})
        page.set_content(publish_stage_fixture(parent_height=1800, parent_width=390))
        metrics = page.locator("#publishStage").evaluate("""stage => ({
          scrollWidth: stage.scrollWidth,
          clientWidth: stage.clientWidth,
          assetWidths: [...stage.querySelectorAll('.publish-asset-item')].map(item => item.getBoundingClientRect().width),
          editorWidths: [...stage.querySelectorAll('.publish-draft-editor:not([hidden])')].map(item => item.getBoundingClientRect().width),
        })""")
        page.close()

        self.assertLessEqual(metrics["scrollWidth"], metrics["clientWidth"] + 1)
        self.assertTrue(all(width <= metrics["clientWidth"] for width in metrics["assetWidths"]))
        self.assertTrue(all(width <= metrics["clientWidth"] for width in metrics["editorWidths"]))

    def test_publish_workbench_rails_the_assets_beside_the_draft_card_and_stacks_them_first_when_narrow(self):
        def geometry(width, height):
            page = self.browser.new_page(viewport={"width": 1512, "height": 1000})
            page.set_content(publish_stage_fixture(parent_height=height, parent_width=width))
            metrics = page.locator("#publishStage").evaluate("""stage => {
              const assets = stage.querySelector('.publish-assets-panel').getBoundingClientRect();
              const tabs = stage.querySelector('.publish-draft-tabs').getBoundingClientRect();
              const card = stage.querySelector('.publish-draft-editor:not([hidden])').getBoundingClientRect();
              return {
                assetsLeft: Math.round(assets.left),
                assetsTop: Math.round(assets.top),
                tabsTop: Math.round(tabs.top),
                cardLeft: Math.round(card.left),
                cardTop: Math.round(card.top),
              };
            }""")
            page.close()
            return metrics

        wide = geometry(1280, 900)
        narrow = geometry(390, 1800)

        # Wide: the materials rail begins beside the platform tabs.
        self.assertGreater(wide["assetsLeft"], wide["cardLeft"])
        self.assertLess(abs(wide["assetsTop"] - wide["tabsTop"]), 2)
        self.assertLess(wide["assetsTop"], wide["cardTop"])
        # Narrow: one column, so the assets come first (matching the DOM order).
        self.assertLess(narrow["assetsTop"], narrow["cardTop"])
        self.assertLess(abs(narrow["assetsLeft"] - narrow["cardLeft"]), 2)

    def test_publish_asset_grid_has_no_reserved_sync_status_row(self):
        page = self.browser.new_page(viewport={"width": 1512, "height": 1000})
        page.set_content(publish_stage_fixture())
        panel_top = page.locator(".publish-assets-panel").bounding_box()["y"]
        grid_top = page.locator(".publish-assets-grid").bounding_box()["y"]
        page.close()

        self.assertEqual(grid_top, panel_top)

    def test_hidden_publish_file_input_keeps_its_visible_picker_borderless_when_focused(self):
        page = self.browser.new_page(viewport={"width": 390, "height": 844})
        page.set_content(publish_stage_fixture(parent_height=1800))
        picker = page.locator(".publish-file-action").first
        picker.locator("input").focus()
        outline = picker.evaluate("element => getComputedStyle(element).outlineStyle")
        page.close()

        self.assertEqual(outline, "none")


if __name__ == "__main__":
    unittest.main()
