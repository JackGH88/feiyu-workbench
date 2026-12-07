import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright


PROJECT_ROOT = Path(__file__).resolve().parents[1]
STYLESHEET_CONTENT = (PROJECT_ROOT / "static" / "styles.css").read_text(encoding="utf-8")
BASE_STYLESHEET_CONTENT = (PROJECT_ROOT / "ui-design-standard" / "apple-minimal.css").read_text(encoding="utf-8")
INDEX_HTML_CONTENT = (PROJECT_ROOT / "static" / "index.html").read_text(encoding="utf-8")


def split_editor_fixture(parent_height: int, transcript: str = "字幕", draft: str = "仿写稿", parent_width: int = 1280) -> str:
    return f"""
    <style>
      {BASE_STYLESHEET_CONTENT}
      {STYLESHEET_CONTENT}
      html, body {{ margin: 0; }}
      .fixture-parent {{ width: {parent_width}px; height: {parent_height}px; display: grid; grid-template-rows: minmax(0, 1fr); }}
    </style>
    <main class="fixture-parent">
      <section id="splitStage" class="workflow-stage editor">
        <header class="editor-head"><h3 class="am-section-title">脚本文案</h3></header>
        <div id="splitWorkbench" class="workbench" data-visible-panels="video transcript rewrite">
          <section id="splitVideoPanel" class="panel video-panel"><div class="video"></div></section>
          <section id="splitTranscriptPanel" class="panel source-panel">
            <header class="panel-head"><h2>视频文案</h2><span>SRT 时间轴</span></header>
            <div id="splitTranscript" class="transcript">{transcript}</div>
          </section>
          <section id="splitRewritePanel" class="panel draft-panel">
            <header class="panel-head"><h2>仿写脚本</h2></header>
            <div class="draft-field"><textarea id="splitRewriteDraft" class="draft">{draft}</textarea></div>
          </section>
        </div>
        <section class="timeline"><div class="track"></div></section>
        <p class="hint">点击字幕或拖动定位线</p>
      </section>
    </main>
    """


class SplitEditorFluidHeightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.browser = cls.playwright.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def new_page(self):
        return self.browser.new_page(viewport={"width": 1512, "height": 799})

    def test_timeline_has_no_audio_track_heading(self):
        self.assertNotIn("<h2>音频轨道</h2>", INDEX_HTML_CONTENT)

    def test_track_starts_at_timeline_top_padding(self):
        page = self.new_page()
        page.set_content(split_editor_fixture(680))
        metrics = page.locator(".timeline").evaluate("""timeline => {
          const track = timeline.querySelector('.track').getBoundingClientRect();
          const timelineRect = timeline.getBoundingClientRect();
          const styles = getComputedStyle(timeline);
          return {
            trackTopInset: track.top - timelineRect.top,
            paddingTop: Number.parseFloat(styles.paddingTop),
          };
        }""")
        page.close()

        self.assertEqual(round(metrics["trackTopInset"]), round(metrics["paddingTop"]))

    def test_uses_20px_inset_and_anchors_timeline_to_card_bottom(self):
        page = self.new_page()
        page.set_content(split_editor_fixture(680))
        metrics = page.locator("#splitStage").evaluate("""stage => {
          const workbench = stage.querySelector('#splitWorkbench').getBoundingClientRect();
          const hint = stage.querySelector('.hint').getBoundingClientRect();
          const stageRect = stage.getBoundingClientRect();
          const styles = getComputedStyle(stage);
          return {
            paddingLeft: Number.parseFloat(styles.paddingLeft),
            paddingTop: Number.parseFloat(styles.paddingTop),
            workbenchLeftInset: workbench.left - stageRect.left,
            hintBottomInset: stageRect.bottom - hint.bottom,
          };
        }""")
        page.close()

        self.assertEqual(metrics["paddingLeft"], 20)
        self.assertEqual(metrics["paddingTop"], 20)
        self.assertEqual(round(metrics["workbenchLeftInset"]), 20)
        self.assertEqual(round(metrics["hintBottomInset"]), 20)

    def test_short_parent_keeps_panels_inside_and_makes_text_regions_scrollable(self):
        transcript = "<p>字幕内容</p>" * 60
        draft = "仿写稿内容\n" * 80
        page = self.new_page()
        page.set_content(split_editor_fixture(430, transcript, draft))
        metrics = page.locator("#splitStage").evaluate("""stage => {
          const workbench = stage.querySelector('#splitWorkbench').getBoundingClientRect();
          const timeline = stage.querySelector('.timeline').getBoundingClientRect();
          const transcript = stage.querySelector('#splitTranscript');
          const draft = stage.querySelector('#splitRewriteDraft');
          const video = stage.querySelector('.video').getBoundingClientRect();
          const stageRect = stage.getBoundingClientRect();
          return {
            stageBottom: stageRect.bottom,
            timelineBottom: timeline.bottom,
            workbenchBottom: workbench.bottom,
            timelineTop: timeline.top,
            transcriptScrollable: transcript.scrollHeight > transcript.clientHeight,
            draftScrollable: draft.scrollHeight > draft.clientHeight,
            videoRatio: video.width / video.height,
          };
        }""")
        page.close()

        self.assertLessEqual(metrics["workbenchBottom"], metrics["timelineTop"])
        self.assertLess(metrics["timelineBottom"], metrics["stageBottom"])
        self.assertTrue(metrics["transcriptScrollable"])
        self.assertTrue(metrics["draftScrollable"])
        self.assertAlmostEqual(metrics["videoRatio"], 9 / 16, delta=0.02)

    def test_narrow_container_keeps_existing_horizontal_panel_overflow(self):
        page = self.new_page()
        page.set_content(split_editor_fixture(600, parent_width=620))
        metrics = page.locator("#splitWorkbench").evaluate("""workbench => ({
          overflowX: getComputedStyle(workbench).overflowX,
          clientWidth: workbench.clientWidth,
          scrollWidth: workbench.scrollWidth,
        })""")
        page.close()

        self.assertEqual(metrics["overflowX"], "auto")
        self.assertGreater(metrics["scrollWidth"], metrics["clientWidth"])

    def test_portrait_video_never_stretches_when_a_narrow_column_constrains_it(self):
        """A narrow grid column must scroll rather than cap the 9:16 video width."""
        page = self.new_page()
        page.set_content(split_editor_fixture(960, parent_width=900))
        page.add_style_tag(content="""
          #splitWorkbench {
            grid-template-columns: 360px minmax(220px, 0.88fr) minmax(315px, 1.2fr) !important;
          }
        """)
        metrics = page.locator("#splitStage").evaluate("""stage => {
          const workbench = stage.querySelector('#splitWorkbench');
          const height = workbench.getBoundingClientRect().height;
          workbench.style.setProperty('--split-video-width', `${Math.round(height * 9 / 16)}px`);
          workbench.style.setProperty('--split-video-height', `${Math.round(height)}px`);
          const video = stage.querySelector('.video').getBoundingClientRect();
          return { width: video.width, height: video.height, ratio: video.width / video.height };
        }""")
        page.close()

        self.assertGreater(metrics["height"] * 9 / 16, 360)
        self.assertAlmostEqual(metrics["ratio"], 9 / 16, delta=0.02)


if __name__ == "__main__":
    unittest.main()
