"""Isolated Chromium checks: no backend or paid API requests are made.

Run: python3 -m unittest discover -s tests -p test_subscription_loading_browser.py
"""
import re
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


class SubscriptionLoadingBrowserTests(unittest.TestCase):
    def test_progressive_identity_and_late_responses(self):
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                for scenario in ('points', 'orders', 'late_session', 'invalidated', 'error', 'logged_out'):
                    with self.subTest(scenario=scenario):
                        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
                        page.route('**/*', lambda route: route.abort())
                        errors = []
                        page.on('pageerror', lambda error: errors.append(str(error)))
                        html = (ROOT / 'static/index.html').read_text()
                        page.set_content(re.sub(r'<script\b[^>]*>[\s\S]*?</script>', '', html), wait_until='domcontentloaded')
                        for name in ('styles.css', 'subscription.css'):
                            page.add_style_tag(content=(ROOT / 'static' / name).read_text())
                        page.evaluate('''tab => {
                          document.body.classList.remove('is-app-loading'); document.querySelector('.tool-layout').hidden = false; document.querySelector('.tool-layout').inert = false; document.querySelector('#workspaceGate').hidden = true;
                          document.getElementById('accountContent').hidden = false;
                          Object.defineProperty(window, 'localStorage', {value: {
                            getItem: () => tab, setItem: () => {}
                          }});
                          window.pending = [];
                          window.fetch = url => new Promise(resolve => pending.push({url, resolve}));
                          window.reply = (part, body, ok = true) => {
                            const request = pending.find(r => r.url.includes(part) && !r.done);
                            if (!request) throw new Error('Missing request: ' + part);
                            request.done = true;
                            request.resolve({ok, status: ok ? 200 : 503, json: async () => body});
                          };
                        }''', scenario if scenario in ('points', 'orders') else 'plans')
                        page.add_script_tag(content=(ROOT / 'static/subscription.js').read_text())
                        identity = page.locator('#accountIdentity')
                        session = {'loggedIn': True, 'phone': '136****2887', 'mode': 'live'}
                        overview = {**session, 'points': {'available': '607.392'}, 'plans': {'items': []}}
                        def reply(part, body, ok=True):
                            page.evaluate('args => reply(...args)', [part, body, ok])
                        if scenario in ('late_session', 'invalidated'):
                            if scenario == 'late_session':
                                reply('/overview', {**overview, 'phone': '139****0000'})
                            else:
                                page.evaluate('window.accountModule.sessionInvalid()')
                            reply('/session', session)
                            self.assertNotIn('136****2887', identity.inner_text())
                            if scenario == 'late_session':
                                self.assertIn('139****0000', identity.inner_text())
                        elif scenario == 'logged_out':
                            reply('/session', {'loggedIn': False})
                            reply('/overview', {'loggedIn': False, 'plans': {'items': []}})
                            self.assertEqual(identity.inner_text(), '登录')
                        else:
                            reply('/session', session)
                            self.assertIn('136****2887', identity.inner_text(), str(errors) + identity.evaluate('(e) => e.outerHTML'))
                            self.assertIn('加载中', identity.inner_text())
                            if scenario == 'error':
                                reply('/overview', {'detail': {'message': '暂时无法读取'}}, False)
                                self.assertIn('136****2887', identity.inner_text(), str(errors) + identity.evaluate('(e) => e.outerHTML'))
                                self.assertIn('暂不可用', identity.inner_text())
                            else:
                                reply('/overview', overview)
                                self.assertIn('607.392', identity.inner_text())
                                part = '/ledger'
                                if scenario == 'orders':
                                    page.locator('[data-sub-action="open-orders"]').click()
                                    part = '/orders'
                                self.assertTrue(page.evaluate('part => pending.some(r => r.url.includes(part) && !r.done)', part))
                                if scenario == 'points':
                                    self.assertIn('正在加载积分明细', page.locator('#accountContent').inner_text())
                                reply(part, {'items': [], 'page': 1, 'pageCount': 1, 'total': 0})
                                self.assertIn('607.392', identity.inner_text())
                        if scenario == 'points':
                            page.evaluate('window.accountModule.openPlans()')
                            self.assertTrue(page.locator('dialog[open]').count() > 0)
                            self.assertIn('套餐', page.locator('dialog[open]').inner_text())
                        self.assertEqual(errors, [])
                        page.close()
            finally:
                browser.close()

    def test_ledger_switch_refresh_race_and_session_isolation(self):
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 1000})
                page.route('**/*', lambda route: route.abort())
                html = (ROOT / 'static/index.html').read_text()
                page.set_content(re.sub(r'<script\b[^>]*>[\s\S]*?</script>', '', html))
                page.evaluate("""() => {
                  document.body.classList.remove('is-app-loading'); document.querySelector('.tool-layout').hidden = false; document.querySelector('.tool-layout').inert = false; document.querySelector('#workspaceGate').hidden = true;
                  document.getElementById('accountContent').hidden = false;
                  Object.defineProperty(window, 'localStorage', {value: {getItem: () => 'plans', setItem: () => {}}});
                  window.pending = [];
                  window.fetch = url => new Promise(resolve => pending.push({url, resolve}));
                  window.reply = (part, body, ok = true) => {
                    const r = pending.find(r => r.url.includes(part) && !r.done);
                    if (!r) throw Error('Missing request: ' + part);
                    r.done = true;
                    r.resolve({ok, status: ok ? 200 : 503, json: async () => body});
                  };
                }""")
                page.add_script_tag(content=(ROOT / 'static/subscription.js').read_text())
                def reply(part, body, ok=True):
                    page.evaluate('args => reply(...args)', [part, body, ok])
                overview = {'loggedIn': True, 'phone': '138****0000', 'points': {'available': '100'}, 'plans': {'items': []}}
                reply('/session', overview)
                reply('/overview', overview)
                self.assertEqual(page.locator('[data-sub-tab]').count(), 0)
                self.assertIn('正在加载积分明细', page.locator('#accountContent').inner_text())
                self.assertNotIn('暂无相关记录', page.locator('#accountContent').inner_text())
                self.assertEqual(page.evaluate("pending.filter(r => r.url.includes('/ledger')).length"), 1)
                def ledger(name):
                    return {'items': [{'business': name, 'type': 'settle', 'pointsChange': '-1'}], 'page': 1, 'pageCount': 2, 'total': 11}
                reply('/ledger', ledger('旧记录'))
                page.evaluate("window.dispatchEvent(new CustomEvent('workspace-module-change', {detail:{module:'account'}}))")
                reply('/overview', overview)
                self.assertIn('旧记录', page.locator('#accountContent').inner_text())
                self.assertIn('正在更新积分明细', page.locator('#accountContent').inner_text())
                reply('/ledger', {'detail': {'message': '暂时无法读取'}}, False)
                self.assertIn('当前显示上次结果', page.locator('#accountContent').inner_text())
                page.locator('[data-sub-action="refresh-ledger"]').click()
                self.assertTrue(page.evaluate("pending.some(r => r.url.includes('refresh=true') && !r.done)"))
                reply('refresh=true', ledger('刷新记录'))
                page.select_option('#pointType', 'consumed', force=True)
                page.select_option('#pointType', 'frozen', force=True)
                reply('type=frozen', ledger('最新筛选'))
                reply('type=consumed', ledger('迟到筛选'))
                self.assertIn('最新筛选', page.locator('#accountContent').inner_text())
                self.assertNotIn('迟到筛选', page.locator('#accountContent').inner_text())
                page.locator('[data-sub-action="refresh-ledger"]').click()
                page.evaluate('window.accountModule.sessionInvalid()')
                reply('refresh=true', ledger('不应出现的旧账号数据'))
                self.assertNotIn('不应出现的旧账号数据', page.locator('#accountContent').inner_text())
            finally:
                browser.close()
