"""Browser acceptance of the real host script with disposable API responses."""
import json
import unittest
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[1]


class GlobalPluginBrowserTest(unittest.TestCase):
    def test_account_toggles_and_global_uninstall_confirmation(self):
        installed=True
        enabled={'a':False,'b':False}
        removals=[]
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            try:
                context=browser.new_context()
                def route(request):
                    nonlocal installed
                    from urllib.parse import urlparse, parse_qs
                    url=urlparse(request.request.url)
                    account=parse_qs(url.query).get('accountId',['a'])[0]
                    path=url.path
                    if path=='/':
                        request.fulfill(content_type='text/html',body='''<html><body><section id="pluginsContent"></section><script>window.account="a";window.WorkbenchScriptContext=()=>({accountId:window.account});</script></body></html>''');return
                    if path=='/api/plugins':
                        views=[dict(id='demo',name='Demo',version='1.0.0',activeVersion='1.0.0',hostApiVersion='1',installed=True,enabled=enabled[account],configStatus='unconfigured',resources=None)] if installed else []
                        body={'plugins':views}
                    elif path.endswith('/enable'):
                        enabled[account]=True;body={}
                    elif path.endswith('/disable'):
                        enabled[account]=False;body={}
                    elif path=='/api/plugins/packages/demo/uninstall':
                        self.assertEqual(request.request.post_data_json,{'confirmed':True})
                        removals.append(account);installed=False;body={'installed':False}
                    else:
                        request.fulfill(status=404,body='{}');return
                    request.fulfill(content_type='application/json',body=json.dumps(body))
                context.route('http://global-plugin.test/**',route)
                def page(account):
                    view=context.new_page();view.goto('http://global-plugin.test/');view.wait_for_load_state('networkidle')
                    view.evaluate('(a)=>window.account=a',account)
                    view.add_script_tag(content=(ROOT/'static/plugin-host.js').read_text())
                    expect(view.locator('.pm-card')).to_have_count(1)
                    return view
                a=page('a');b=page('b')
                expect(a.locator('.pm-subtitle')).to_have_text('插件统一安装和升级；启用状态、平台配置和任务数据按工作台独立保存。')
                a.get_by_role('switch').click()
                expect(a.get_by_role('switch')).to_have_attribute('aria-checked','true')
                expect(b.get_by_role('switch')).to_have_attribute('aria-checked','false')
                a.get_by_role('button',name='查看详情 →').click()
                a.once('dialog',lambda dialog: dialog.dismiss())
                a.get_by_role('button',name='卸载插件',exact=True).click()
                expect(a.locator('.pm-card')).to_have_count(1)
                self.assertEqual(removals,[])
                messages=[]
                def accept(dialog):
                    messages.append(dialog.message);dialog.accept()
                a.once('dialog',accept)
                a.get_by_role('button',name='卸载插件',exact=True).click()
                expect(a.locator('.pm-card')).to_have_count(0)
                b.bring_to_front()
                expect(b.locator('.pm-card')).to_have_count(0)
                self.assertEqual(removals,['a'])
                self.assertIn('所有工作台',messages[0]);self.assertIn('保留',messages[0])
            finally: browser.close()
