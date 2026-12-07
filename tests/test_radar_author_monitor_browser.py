"""Production modal markup/JS with controlled API responses in Chromium and WebKit."""
import pytest
from playwright.sync_api import sync_playwright
from test_radar_layout_browser import load_page

@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_monitor_button_layout_state_and_reopen(engine):
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch()
        page, errors = load_page(browser)
        page.evaluate('''() => {
          const original=window.fetch;
          window.__monitorCalls=0;
          window.fetch=async(url,opts={})=>{
            if(String(url).includes('/monitor?')) {
              __monitorCalls++;
              const work=__works[0];
              Object.assign(work,{authorId:'MS4wTest',authorProfileUrl:'https://www.douyin.com/user/MS4wTest',authorFollowing:true});
              return {ok:true,json:async()=>work};
            }
            return original(url,opts);
          };
        }''')
        page.locator('.radar-thumb').first.click()
        button=page.locator('#radarDetailMonitorButton')
        assert button.inner_text() == '监控博主'
        assert page.locator('#radarDetailMonitorHint').is_visible()
        assert page.evaluate('__monitorCalls') == 0
        row=page.locator('.radar-detail-actions-row')
        assert row.locator('.am-secondary-action').count() == 6
        layout=row.evaluate("""e=>{
          const controls=[...e.querySelectorAll('.am-secondary-action')];
          return controls.map(c=>({top:c.getBoundingClientRect().top,height:c.getBoundingClientRect().height,
            radius:getComputedStyle(c).borderRadius,background:getComputedStyle(c).backgroundColor}));
        }""")
        assert max(x['top'] for x in layout)-min(x['top'] for x in layout) < 1
        assert len({(x['height'],x['radius'],x['background']) for x in layout}) == 1
        for width in [1440, 768, 390]:
            page.set_viewport_size({'width':width,'height':1000})
            page.wait_for_timeout(100)
            button.scroll_into_view_if_needed()
            assert button.is_visible()
            assert button.evaluate('''e=>{
              const r=e.getBoundingClientRect(), card=e.closest('.modal-card').getBoundingClientRect();
              return r.left>=card.left && r.right<=card.right+1 && r.left>=0 && r.right<=innerWidth;
            }''')
        page.set_viewport_size({'width':1440,'height':1100})
        button.click()
        page.wait_for_function("document.getElementById('radarDetailMonitorButton').textContent==='已监控'")
        assert button.is_disabled()
        assert page.locator('#radarDetailMonitorHint').is_hidden()
        page.locator('#radarDetailCloseButton').click()
        page.locator('.radar-thumb').first.click()
        assert button.inner_text() == '已监控'
        assert button.is_disabled()
        assert page.evaluate('__monitorCalls') == 1
        save=page.locator('#radarDetailSaveButton')
        save.click()
        page.wait_for_function("document.getElementById('radarDetailSaveButton').textContent==='已收藏'")
        save.click()
        page.wait_for_function("document.getElementById('radarDetailSaveButton').textContent==='收藏'")
        page.locator('#radarDetailTopicButton').click()
        assert page.locator('#radarTopicModal').is_visible()
        assert page.locator('#radarTopicTitleInput').input_value()
        page.locator('#radarTopicCancelButton').click()
        page.locator('.radar-thumb').first.click()
        if engine == 'chromium':
            page.locator('#radarDetailModal .modal-card').screenshot(path='/tmp/feiyu-video-detail-actions.png')
        page.locator('#radarDetailBreakdownButton').click()
        page.wait_for_function("__breakdowns.length===1")
        assert page.locator('#radarDetailModal').is_hidden()
        assert page.evaluate('__selectedModule') == 'split'
        assert errors == []
        browser.close()
