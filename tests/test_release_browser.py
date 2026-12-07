"""Browser integration using the real update UI and isolated API responses."""
import json
from pathlib import Path
import unittest
from playwright.sync_api import sync_playwright, expect
from tests.test_release_feed import feed

ROOT = Path(__file__).resolve().parents[1]


class ReleaseBrowserTests(unittest.TestCase):
    def test_desktop_source_copy_offline_and_mobile(self):
        with sync_playwright() as p:
            for engine in (p.chromium, p.webkit):
                with self.subTest(engine=engine.name):
                    browser = engine.launch(headless=True)
                    page = browser.new_page(viewport={'width': 1000, 'height': 850})
                    page.set_default_timeout(7000)
                    errors = []; page.on('pageerror', lambda error: errors.append(str(error)))
                    state = dict(distribution='source', current=dict(version='0.1.0', development=False),
                                 latest=feed()['source'], available=True, checkedAt=1, lastSuccessfulCheckAt=1,
                                 checkError='', updateMessage='请按升级步骤操作。', upgradePrompt='请升级到 v0.2.0，保留配置及数据。')
                    calls = []
                    def api(route):
                        calls.append(route.request.url)
                        route.fulfill(json=state)
                    page.route('**/api/system/update/**', api)
                    css = '\n'.join((ROOT / name).read_text() for name in ['ui-design-standard/apple-minimal.css', 'static/updates.css'])
                    html = '<html><head><style>'+css+'</style></head><body><button id="identityTrigger">账号</button><button id="workbenchUpdateButton">版本与更新 <span id="workbenchVersionLabel"></span></button></body></html>'
                    page.route('https://workbench.test/', lambda route: route.fulfill(body=html, content_type='text/html'))
                    page.goto('https://workbench.test/')
                    page.add_script_tag(content=(ROOT/'static/updates.js').read_text())
                    page.wait_for_load_state('networkidle')
                    expect(page.locator('#workbenchVersionLabel')).to_have_text('有新版本')
                    self.assertEqual(page.locator('html').get_attribute('class'), 'workbench-has-update')
                    page.locator('#workbenchUpdateButton').click()
                    expect(page.get_by_role('button', name='复制升级提示词')).to_be_visible()
                    expect(page.get_by_role('link', name='下载新版安装包')).to_be_hidden()
                    expect(page.locator('[data-update="title"]')).to_have_text('发现新版本')
                    expect(page.get_by_text('查看升级步骤', exact=True)).to_have_count(0)
                    expect(page.locator('[data-update="copy"]')).to_have_css('background-color', 'rgb(32, 33, 36)')
                    expect(page.locator('[data-update="copy"]')).to_have_css('color', 'rgb(255, 255, 255)')
                    page.evaluate("Object.defineProperty(navigator, 'clipboard', {configurable:true, value:{writeText:async text=>{window.copied=text;}}})")
                    page.get_by_role('button', name='复制升级提示词').click()
                    expect(page.locator('[data-update="message"]')).to_contain_text('已复制')
                    self.assertIn('v0.2.0', page.evaluate('window.copied'))
                    page.evaluate("Object.defineProperty(navigator, 'clipboard', {value:undefined})")
                    page.get_by_role('button', name='复制升级提示词').click()
                    expect(page.locator('[data-update="prompt"]')).to_have_value(state['upgradePrompt'])
                    prompt_field = page.locator('[data-update="prompt"]')
                    expect(prompt_field).to_have_css('border-top-width', '0px')
                    expect(prompt_field).to_have_css('outline-style', 'none')
                    expect(prompt_field).to_have_css('box-shadow', 'none')
                    expect(prompt_field).to_have_css('resize', 'none')
                    short_height = prompt_field.bounding_box()['height']
                    self.assertLess(short_height, 100)
                    state['upgradePrompt'] = '\n'.join(['请升级到指定正式版本，保留配置和用户数据。' * 4] * 12)
                    page.get_by_role('button', name='检查更新').click()
                    page.get_by_role('button', name='复制升级提示词').click()
                    expect(prompt_field).to_have_value(state['upgradePrompt'])
                    wide_height = prompt_field.bounding_box()['height']
                    self.assertGreater(wide_height, short_height)
                    self.assertTrue(prompt_field.evaluate('el => el.scrollHeight <= el.clientHeight + 1'))
                    page.set_viewport_size({'width': 375, 'height': 812})
                    page.wait_for_function('document.querySelector("[data-update=prompt]").clientHeight > ' + str(wide_height))
                    self.assertTrue(prompt_field.evaluate('el => el.scrollHeight <= el.clientHeight + 1'))
                    self.assertTrue(page.locator('dialog').evaluate('el => el.scrollHeight > el.clientHeight'))
                    page.set_viewport_size({'width': 1000, 'height': 850})
                    state['upgradePrompt'] = '请升级到 v0.2.0，保留配置及数据。'
                    page.get_by_role('button', name='检查更新').click()
                    page.get_by_role('button', name='复制升级提示词').click()
                    expect(prompt_field).to_have_value(state['upgradePrompt'])
                    self.assertLess(prompt_field.bounding_box()['height'], 100)
                    state.update(distribution='desktop', latest=dict(feed()['desktop'],tag='v0.2.0'), upgradePrompt='', updateMessage='退出后安装，保留个人数据。')
                    page.get_by_role('button', name='检查更新').click()
                    link = page.get_by_role('link', name='下载新版安装包')
                    expect(link).to_be_visible()
                    expect(link).to_have_css('background-color', 'rgb(32, 33, 36)')
                    expect(link).to_have_css('color', 'rgb(255, 255, 255)')
                    expect(link).to_have_attribute('href', feed()['desktop']['downloadUrl'])
                    expect(page.get_by_role('button', name='复制升级提示词')).to_be_hidden()
                    self.assertNotIn('立即更新', page.locator('dialog').inner_text())
                    page.set_viewport_size({'width': 375, 'height': 812})
                    box = page.locator('dialog').bounding_box()
                    self.assertGreaterEqual(box['x'], 0)
                    self.assertLessEqual(box['x']+box['width'], 375)
                    for distribution in ('source', 'desktop'):
                        state.update(distribution=distribution, available=False, current=dict(version='0.2.0', development=False))
                        page.get_by_role('button', name='检查更新').click()
                        expect(page.locator('[data-update="title"]')).to_have_text('已是最新版本')
                        expect(page.locator('[data-update="action"]')).to_be_hidden()
                        expect(page.locator('[data-update="copy"]')).to_be_hidden()
                        expect(link).to_be_hidden()
                    state.update(checkError='离线', available=False)
                    page.get_by_role('button', name='检查更新').click()
                    expect(page.locator('[data-update="message"]')).to_contain_text('上次成功获取')
                    expect(link).to_be_hidden()
                    self.assertTrue(all(url.endswith(('/status', '/check')) for url in calls))
                    self.assertFalse(errors, errors)
                    browser.close()


if __name__ == '__main__': unittest.main()
