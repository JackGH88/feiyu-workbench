"""The production DOM cannot reactivate recommendations or send their requests."""
from pathlib import Path
import re
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def test_paused_navigation_and_events_at_desktop_and_mobile_widths():
    original = (ROOT / 'static/index.html').read_text()
    html = re.sub(r'<script\b[^>]*>.*?</script>', '', original, flags=re.S)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.route('**/*', lambda route: route.abort())
        page.set_content(html)
        for path in re.findall(r'<link rel="stylesheet" href="([^?]+)', original):
            page.add_style_tag(content=(ROOT / path.lstrip('/')).read_text())
        page.evaluate('''() => {
            window.accounts = [{id:'a',name:'A'}]; window.activeAccountId = 'a';
            window.workspaceAccountState = 'ready';
            window.requests = []; window.fetch = (...args) => { requests.push(args); throw Error('unexpected fetch'); };
            document.body.classList.remove('is-app-loading');
            document.getElementById('workspaceGate').hidden = true;
            document.querySelector('.tool-layout').hidden = false;
        }''')
        page.add_script_tag(content=(ROOT / 'static/workspace-navigation.js').read_text())
        # Even an old script reference finds no mount point and registers no listeners.
        page.add_script_tag(content=(ROOT / 'static/topic-recommendations.js').read_text())
        for width in (1440, 600):
            page.set_viewport_size({'width': width, 'height': 1000})
            assert page.locator('[data-workspace-module="topicRecommendations"]').count() == 0
            for module in ('radar', 'monitor', 'topics'):
                page.evaluate('(module) => selectWorkspaceModule(module)', module)
                assert page.locator('.tool-layout').get_attribute('data-workspace-module') == module
            page.evaluate('''() => {
                selectWorkspaceModule('topicRecommendations');
                activeAccountId = 'b';
                window.topicRecommendationsModule?.onAccountChange('b');
                dispatchEvent(new CustomEvent('subscription-refreshed'));
                dispatchEvent(new CustomEvent('workspace-module-change', {detail:{module:'topicRecommendations'}}));
            }''')
            assert page.locator('.tool-layout').get_attribute('data-workspace-module') == 'today'
            assert page.evaluate('requests.length') == 0
            assert page.evaluate('typeof topicRecommendationsModule') == 'undefined'
        browser.close()
