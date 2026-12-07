"""Reproduce an update arriving while the original script stays open."""
import json
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import sync_playwright, expect
from app.script_import import ScriptImporter, content_revision
from test_writing_endings import library
from test_script_import_notifications_browser import live


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_current_editor_follows_import_updates_without_navigation(live, engine):
    base, store, account, _ = live
    importer = ScriptImporter(store)
    saved = importer.save({'workbenchId':importer.identity(),'accountId':account,'submissionId':'initial',
                           'title':'原稿','content':'原来的正文','forceNew':False})
    sid=saved['scriptId']
    other=store.create_blank_script(account,'另一个脚本')
    with sync_playwright() as pw:
        browser=getattr(pw,engine).launch()
        context=browser.new_context(viewport={'width':1440,'height':1000})
        page=context.new_page()
        page.add_init_script("window.tones=[];window.webkit={messageHandlers:{workbenchReturnSound:{postMessage:async x=>{tones.push(x);return true}}}}")
        def route(r):
            path=urlsplit(r.request.url).path
            if path=='/':
                html=Path('static/index.html').read_text()
                keep=['app.js','workspace-navigation.js','return-feedback.js','script-import-notifications.js']
                html=re.sub(r'<script\b[^>]*src="([^"]+)"[^>]*></script>',lambda m:m[0] if any('/'+n+'?' in m[1] for n in keep) else '',html)
                return r.fulfill(body=html,content_type='text/html')
            if path.startswith(('/static/','/ui-design-standard/','/api/scripts/','/api/script-import')) or path=='/api/accounts' or re.match(r'/api/accounts/[^/]+/scripts$',path):
                return r.continue_()
            return r.fulfill(body=json.dumps({'items':[]}),content_type='application/json')
        page.route('**/*',route)
        page.goto(base,wait_until='domcontentloaded')
        page.wait_for_function("!document.body.classList.contains('is-app-loading') && scriptListFullLoads===0")
        page.evaluate('id=>selectAccount(id)',account)
        page.evaluate('id=>selectScript(id)',sid)
        page.evaluate("window.selectWorkspaceModule('scripts')")
        editor=page.locator('#rewriteDraft');expect(editor).to_have_value('原来的正文')
        editor.click();page.evaluate('rewriteDraft.setSelectionRange(1,3)')
        page.wait_for_timeout(200)
        def update(identifier,text):
            response=context.request.post(base+'/api/script-import/update',data={
                'workbenchId':importer.identity(),'accountId':account,'scriptId':sid,
                'submissionId':identifier,'expectedRevision':content_revision(store.get_script(sid)),'content':text})
            assert response.ok,response.text()
            return response.json()
        start=time.monotonic()
        update('second','这是已经修改好的新正文')
        expect(editor).to_have_value('这是已经修改好的新正文',timeout=1500)
        elapsed=time.monotonic()-start
        expect(editor).to_be_focused()
        assert page.evaluate('[rewriteDraft.selectionStart,rewriteDraft.selectionEnd]')==[1,3]
        assert page.evaluate('[activeAccountId,activeScriptId]')==[account,sid]
        assert page.evaluate('activeScript.content')=='这是已经修改好的新正文'
        expect(page.locator('#saveRewriteDraftStatus')).to_contain_text('已保存')
        page.wait_for_function('tones.length===1')
        # Focus alone must not block a second update to the same original script.
        update('third','第三次回传')
        expect(editor).to_have_value('第三次回传',timeout=1500)
        page.wait_for_function('tones.length===2',timeout=4000)
        # Local unsaved input remains; no implicit navigation or draft replacement.
        page.evaluate("rewriteDraft.value='本地未保存修改'; rewriteDraftDirty=true; rewriteDraftState='自动保存失败'")
        update('fourth','服务器第四稿')
        page.wait_for_function('tones.length===3',timeout=4000)
        expect(editor).to_have_value('本地未保存修改')
        expect(page.locator('#toast')).to_contain_text('本地')
        assert store.get_script(sid)['content']=='服务器第四稿'
        # Stop simulating a local edit before switching away; unrelated editor stays untouched.
        page.evaluate("rewriteDraftDirty=false;rewriteDraftState='已保存'")
        page.evaluate('id=>selectScript(id)',other['id'])
        update('fifth','服务器第五稿')
        page.wait_for_function('tones.length===4',timeout=4000)
        expect(editor).to_have_value('')
        assert page.evaluate('activeScriptId')==other['id']
        print(f'{engine}: current editor updated in {elapsed:.3f}s')
        context.close();browser.close()
