"""Global-package browser acceptance on a disposable service; creates two test workspaces.
Requires 0.1.0 and 0.1.1 ZIP fixtures and a test_control.py restart controller.
Never invoked during unittest discovery; uses no paid generation calls.
"""
from pathlib import Path
import argparse
import json
import subprocess
import sys
import urllib.request


def run(args):
    from playwright.sync_api import sync_playwright, expect
    URL=args.url.rstrip('/')
    CONTROL=args.control.resolve()
    OUT=args.output.resolve(); OUT.mkdir(parents=True,exist_ok=True)
    PACKS=args.packages.resolve()
    def request(path,data=None):
     r=urllib.request.Request(URL+path, data=json.dumps(data).encode() if data is not None else None, headers={'Content-Type':'application/json'})
     with urllib.request.urlopen(r) as response:return json.load(response)
    def restart():subprocess.run([sys.executable,str(CONTROL),'restart'],check=True)
    a=request('/api/accounts',{'name':'插件验收 A','platform':'both'})['id']
    b=request('/api/accounts',{'name':'插件验收 B','platform':'both'})['id']
    (OUT/'browser-accounts.json').write_text(json.dumps([a,b]))
    with sync_playwright() as p:
     browser=p.chromium.launch()
     page=browser.new_page(viewport={'width':1440,'height':1000})
     errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
     page.on('dialog',lambda dialog:dialog.accept())
     page.route('**/*',lambda r:r.continue_() if r.request.url.startswith(URL) else r.abort())
     def manage(account):
      page.goto(URL);page.wait_for_load_state('networkidle')
      page.evaluate('(id)=>{localStorage.setItem("workspaceActiveSelection.v1",JSON.stringify({accountId:id,scriptId:""}));}',account)
      page.reload();page.wait_for_load_state('networkidle')
      page.locator('#identityTrigger').click();page.locator('#pluginManagementButton').click()
      expect(page.locator('#pluginsContent')).to_be_visible()
     def install(version):
      page.get_by_role('button',name='导入插件',exact=True).click()
      modal=page.locator('.pm-import-dialog')
      modal.locator('input[type=file]').set_input_files(str(next(PACKS.glob('*'+version+'.zip'))))
      expect(modal.get_by_text('兼容检查通过',exact=True)).to_be_visible()
      modal.locator('input[type=checkbox]').check()
      modal.locator('.pm-dialog-actions .is-primary').click()
      expect(modal.get_by_role('heading',name='请重启工作台')).to_be_visible()
      modal.get_by_role('button',name='稍后重启').click()
      expect(page.locator('#pluginsContent')).to_contain_text('待生效版本 '+version)
     manage(a);expect(page.locator('.pm-card')).to_have_count(0);install('0.1.0')
     manage(b);expect(page.locator('.pm-card')).to_contain_text('待生效版本 0.1.0')
     restart();manage(a);expect(page.locator('.pm-card')).to_contain_text('当前生效版本 0.1.0')
     manage(b);expect(page.locator('.pm-card')).to_contain_text('当前生效版本 0.1.0')
     manage(a);install('0.1.1');restart();manage(a)
     expect(page.locator('.pm-card')).to_contain_text('当前生效版本 0.1.1')
     page.screenshot(path=str(OUT/'account-a-011.png'))
     # Switching workspaces keeps the same globally active version.
     with page.expect_navigation(wait_until='networkidle'):
      page.evaluate('(id)=>{selectAccount(id);}',b)
     assert page.evaluate('WorkbenchScriptContext().accountId')==b
     page.locator('#identityTrigger').click();page.locator('#pluginManagementButton').click()
     expect(page.locator('.pm-card')).to_contain_text('当前生效版本 0.1.1')
     page.screenshot(path=str(OUT/'account-b-011.png'))
     # A uninstall via actual detail UI.
     manage(a);page.get_by_role('button',name='查看详情 →',exact=True).click()
     page.get_by_role('button',name='卸载插件',exact=True).click()
     page.screenshot(path=str(OUT/'uninstall-prompt.png'))
     page.get_by_role('button',name='确认卸载',exact=True).click()
     expect(page.locator('.pm-card')).to_have_count(0,timeout=5000)
     restart();manage(a);expect(page.locator('.pm-card')).to_have_count(0)
     page.screenshot(path=str(OUT/'account-a-uninstalled.png'))
     manage(b);expect(page.locator('.pm-card')).to_have_count(0)
     assert not errors,errors
     browser.close()
    print('Browser global install, restart, upgrade, workspace switch and global uninstall passed.')


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8015')
    parser.add_argument('--control', type=Path, required=True)
    parser.add_argument('--packages', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=Path('.superpowers/workspace-plugins'))
    run(parser.parse_args())
