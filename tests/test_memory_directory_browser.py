"""Real frontend geometry, served against disposable API fixtures only."""
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright
import test_reference_copies as fixtures


def test_memory_path_height_and_wrapping():
    fixture = fixtures.ReferenceCopyTest()
    fixture.setUp()
    root = Path(__file__).resolve().parents[1]
    errors = []
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            page.on('pageerror', lambda error: errors.append(str(error)))

            def route(request):
                path = urlsplit(request.request.url).path
                if path == '/':
                    html = (root / 'static/index.html').read_text()
                    keep = ['breakdown.js', 'app.js', 'draft-panel.js', 'settings.js', 'workspace-navigation.js']
                    html = re.sub(r'<script\b[^>]*src="([^"]+)"[^>]*></script>',
                                  lambda m: m[0] if any('/' + name + '?' in m[1] for name in keep) else '', html)
                    return request.fulfill(body=html, content_type='text/html')
                if path.startswith(('/static/', '/ui-design-standard/')):
                    file = root / path.lstrip('/')
                    if file.is_file():
                        return request.fulfill(body=file.read_bytes(), content_type='text/css' if file.suffix == '.css' else 'text/javascript')
                if path == '/api/accounts' or path == '/api/memory-settings' or any(part in path for part in ('/memories', '/positioning', '/writing-assets', '/pending-experiences')):
                    response = fixture.client.request(request.request.method, path + ('?' + urlsplit(request.request.url).query if urlsplit(request.request.url).query else ''), content=request.request.post_data, headers={'content-type': 'application/json'})
                    return request.fulfill(status=response.status_code, body=response.content, content_type='application/json')
                return request.fulfill(body=json.dumps({'items': []}), content_type='application/json')

            page.route('**/*', route)
            page.goto('http://memory.test/')
            page.wait_for_load_state('networkidle')
            page.evaluate('id => selectAccount(id)', fixture.account)
            page.evaluate("window.selectWorkspaceModule('settings')")
            field = page.locator('#projectSettingsMemoryPath')
            field.wait_for(state='visible')
            page.wait_for_function("!document.getElementById('projectSettingsMemoryChoose').disabled")
            field.fill('/example/volume/记忆文件/coding')

            def geometry():
                return field.evaluate('''e => {
                  const p = e.parentElement, s = getComputedStyle(e), ps = getComputedStyle(p);
                  const button = p.querySelector('button').getBoundingClientRect();
                  const r = e.getBoundingClientRect();
                  return {height: p.getBoundingClientRect().height, field: r.height,
                    overflow: e.scrollHeight > e.clientHeight || p.scrollWidth > p.clientWidth,
                    right: button.left >= r.right, outline: s.outlineStyle, shadow: s.boxShadow,
                    parentOutline: ps.outlineStyle, parentShadow: ps.boxShadow};
                }''')

            page.wait_for_function("document.getElementById('projectSettingsMemoryPath').parentElement.getBoundingClientRect().height === 44")
            assert geometry()['height'] == 44
            field.fill('/first-line\n/second-line')
            assert geometry()['height'] == 66
            field.fill('/Volumes/' + '很长的记忆目录/' * 14)
            page.set_viewport_size({'width': 700, 'height': 1000})
            page.wait_for_timeout(150)
            narrow = geometry()
            assert narrow['height'] > 44
            assert (narrow['height'] - 44) % 22 == 0
            assert not narrow['overflow'] and narrow['right']
            page.set_viewport_size({'width': 390, 'height': 844})
            page.wait_for_timeout(150)
            assert not geometry()['overflow'] and geometry()['right']
            page.set_viewport_size({'width': 1440, 'height': 1000})
            page.wait_for_timeout(150)
            assert geometry()['height'] < narrow['height']
            field.fill('/short')
            field.focus()
            assert geometry() == {'height': 44, 'field': 44, 'overflow': False, 'right': True, 'outline': 'none', 'shadow': 'none', 'parentOutline': 'none', 'parentShadow': 'none'}
            # Parent-only resize (no window resize event) must also recalculate.
            field.fill('/Volumes/' + 'long-folder/' * 8)
            field.evaluate("e => e.parentElement.style.width = '320px'")
            page.wait_for_timeout(150)
            assert geometry()['height'] > 44
            field.evaluate("e => e.parentElement.style.width = ''")
            field.fill('/short')
            page.screenshot(path='/tmp/memory-directory-44px.png', full_page=True)
            assert not errors
            browser.close()
    finally:
        try: fixture.tearDown()
        finally: fixture.doCleanups()
