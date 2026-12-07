import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright


PROJECT_ROOT = Path(__file__).resolve().parents[1]
STYLESHEET_CONTENT = (PROJECT_ROOT / "static" / "styles.css").read_text(encoding="utf-8")
BASE_STYLESHEET_CONTENT = (PROJECT_ROOT / "ui-design-standard" / "apple-minimal.css").read_text(encoding="utf-8")


def workspace_fixture(*, content: str = "一句口播稿", task_hidden: bool = False,
                      notice_hidden: bool = True, show_status_bar: bool = False,
                      blank_editor: bool = True, stage_hidden: bool = True,
                      tall_creation_panel: bool = False) -> str:
    """Mirror the real column: page padding > .tool-layout > .workspace-content >
    .am-dashboard > (stage header, return notice, creation form, task workspace)."""
    grid_class = "script-editor-grid is-blank-editor" if blank_editor else "script-editor-grid"
    source_panel = "" if blank_editor else (
        '<article class="script-editor-panel"><h4>原脚本文案</h4>'
        f'<textarea id="sourceTranscript" class="am-textarea" readonly>{content}</textarea></article>'
    )
    creation_body = (
        '<div style="height: 1200px">创作素材助手</div>' if tall_creation_panel else "<p>创作素材助手</p>"
    )
    return f"""
    <style>
      {BASE_STYLESHEET_CONTENT}
      {STYLESHEET_CONTENT}
      html, body {{ margin: 0; }}
    </style>
    <div class="am-page">
      <main class="tool-shell">
        <div class="tool-layout" data-workspace-module="scripts">
          <aside id="accountSidebar" class="account-sidebar"><nav class="workspace-navigation"></nav></aside>
          <aside id="scriptSidebar" class="script-sidebar"><div id="scriptList" class="script-list"></div></aside>
          <section id="workspaceContent" class="workspace-content">
            <section class="am-dashboard">
              <header class="section-head workspace-stage-header" id="workspaceStageHeader"{' hidden' if task_hidden else ''}>
                <nav id="stageNavigator" class="stage-navigator">
                  <button id="editStageButton" type="button" data-stage="edit">编辑</button>
                  <button id="titleStageButton" type="button" data-stage="title">标题</button>
                </nav>
                <div class="workspace-script-actions">
                  <button id="newScriptButton" class="am-primary-action workspace-create-script" type="button">新建脚本</button>
                </div>
              </header>
              <div id="writingReturnNotice" class="writing-return-notice" role="status"{' hidden' if notice_hidden else ''}>
                <p id="writingReturnNoticeText" class="writing-return-notice-text">Agent 已回传一版定稿。</p>
                <div class="writing-return-notice-actions">
                  <button id="adoptWritingReturnButton" class="am-primary-action" type="button">采用回传稿</button>
                </div>
              </div>
              <form id="downloadForm" class="am-form-panel tool-panel draft-panel"{' hidden' if not task_hidden else ''}>
                <section id="draftDirectPanel" class="draft-direct-panel">{creation_body}</section>
              </form>
              <section id="taskWorkspace" class="task-workspace"{' hidden' if task_hidden else ''} aria-label="视频脚本工作区">
                <div id="taskStatusBar" class="task-status-bar"{' hidden' if not show_status_bar else ''}>
                  <div class="task-status-content"><p id="taskStatusText" class="task-status-live">正在下载视频与音频…</p></div>
                </div>
                <section id="rewriteStage" class="workflow-stage rewrite-stage"{' hidden' if stage_hidden else ''}>
                  <header class="section-head workspace-stage-header">
                    <div class="workspace-title-editor">
                      <h3 id="workspaceTitle" class="am-section-title">脚本文案</h3>
                      <p id="workspaceMeta" class="stage-description">作者：本地草稿 · 发布于 本地保存</p>
                    </div>
                  </header>
                  <div class="{grid_class}">
                    {source_panel}
                    <article class="script-editor-panel rewrite-editor-panel">
                      <div class="script-editor-header">
                        <h4>脚本文案</h4>
                      </div>
                      <textarea id="rewriteDraft" class="am-textarea" aria-label="脚本文案">{content}</textarea>
                      <span id="saveRewriteDraftStatus" class="script-editor-save-state">已保存</span>
                    </article>
                  </div>
                </section>
              </section>
            </section>
          </section>
        </div>
      </main>
    </div>
    """


MEASURE = """() => {
  const rect = (selector) => {
    const element = document.querySelector(selector);
    if (!element || !element.getClientRects().length) return null;
    const box = element.getBoundingClientRect();
    return { top: box.top, bottom: box.bottom, height: box.height };
  };
  const draft = document.querySelector('#rewriteDraft');
  return {
    scrollHeight: document.documentElement.scrollHeight,
    innerHeight: window.innerHeight,
    header: rect('#workspaceStageHeader'),
    notice: rect('#writingReturnNotice'),
    dashboard: rect('.am-dashboard'),
    workspace: rect('#taskWorkspace'),
    card: rect('#rewriteStage'),
    statusBar: rect('#taskStatusBar'),
    sidebar: rect('#scriptSidebar'),
    contentColumn: rect('#workspaceContent'),
    draftHeight: draft ? draft.getBoundingClientRect().height : 0,
    draftScrollHeight: draft ? draft.scrollHeight : 0,
    draftClientHeight: draft ? draft.clientHeight : 0,
    stageScrollHeight: document.querySelector("#rewriteStage").scrollHeight,
    stageClientHeight: document.querySelector("#rewriteStage").clientHeight,
  };
}"""


class ScriptWorkspaceViewportHeightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.browser = cls.playwright.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def measure(self, markup, *, width=1512, height=799):
        page = self.browser.new_page(viewport={"width": width, "height": height})
        page.set_content(markup)
        metrics = page.evaluate(MEASURE)
        page.close()
        return metrics

    def test_short_editor_content_does_not_scroll_the_page_and_fills_the_column(self):
        metrics = self.measure(workspace_fixture(content="一句口播稿", stage_hidden=False))

        self.assertEqual(metrics["scrollHeight"], metrics["innerHeight"])
        # The card absorbs the entire row left over by the stage header and its gap.
        expected_height = metrics["dashboard"]["height"] - metrics["header"]["height"] - 16
        self.assertAlmostEqual(metrics["card"]["height"], expected_height, delta=1)
        self.assertAlmostEqual(metrics["card"]["bottom"], metrics["sidebar"]["bottom"], delta=1)
        # A single line of copy now stretches instead of hugging its own text height.
        self.assertGreater(metrics["draftHeight"], 200)

    def test_long_editor_content_scrolls_with_the_stage_without_growing_the_page(self):
        long_content = "口播稿内容\n" * 200
        metrics = self.measure(workspace_fixture(content=long_content, stage_hidden=False))

        self.assertEqual(metrics["scrollHeight"], metrics["innerHeight"])
        self.assertGreater(metrics["stageScrollHeight"], metrics["stageClientHeight"])
        self.assertEqual(metrics["draftScrollHeight"], metrics["draftClientHeight"])
        self.assertAlmostEqual(metrics["card"]["bottom"], metrics["sidebar"]["bottom"], delta=1)

    def test_visible_return_notice_keeps_its_own_height_and_card_still_fits_the_column(self):
        metrics = self.measure(workspace_fixture(stage_hidden=False, notice_hidden=False))

        self.assertEqual(metrics["scrollHeight"], metrics["innerHeight"])
        self.assertLess(metrics["notice"]["height"], 120)
        self.assertAlmostEqual(
            metrics["card"]["top"], metrics["notice"]["bottom"] + 16, delta=1
        )
        self.assertAlmostEqual(metrics["card"]["bottom"], metrics["sidebar"]["bottom"], delta=1)

    def test_processing_status_card_keeps_its_compact_height_without_page_scroll(self):
        metrics = self.measure(workspace_fixture(show_status_bar=True))

        self.assertEqual(metrics["scrollHeight"], metrics["innerHeight"])
        self.assertAlmostEqual(metrics["statusBar"]["height"], 236, delta=1)
        self.assertAlmostEqual(metrics["statusBar"]["top"], metrics["workspace"]["top"], delta=1)

    def test_mobile_viewport_keeps_the_content_driven_card(self):
        metrics = self.measure(
            workspace_fixture(content="一句口播稿", stage_hidden=False), width=390, height=844
        )

        # The desktop cap lives behind min-width: 901px, so the stacked mobile column
        # keeps growing past the viewport and the card hugs its own content.
        self.assertGreater(metrics["contentColumn"]["height"], metrics["innerHeight"] - 30)
        self.assertGreater(metrics["scrollHeight"], metrics["innerHeight"])
        self.assertLess(metrics["card"]["height"], metrics["workspace"]["height"])
        self.assertLess(metrics["draftHeight"], 300)

    def test_creation_panel_keeps_growing_past_the_viewport(self):
        metrics = self.measure(workspace_fixture(task_hidden=True, tall_creation_panel=True))

        # Scoping on the task workspace leaves 新建脚本 with its existing behaviour:
        # content taller than one screen still scrolls the page.
        self.assertEqual(metrics["workspace"], None)
        self.assertGreater(metrics["scrollHeight"], metrics["innerHeight"])
        self.assertGreater(metrics["contentColumn"]["height"], metrics["innerHeight"] - 30)


if __name__ == "__main__":
    unittest.main()
