"""Bound Agent returns refresh unseen scripts and open editors via real HTTP/SSE."""
import json
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import sync_playwright, expect
from test_writing_endings import library
from test_script_import_notifications_browser import live


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_bound_returns_refresh_unseen_list_and_editor(live, engine):
    base, store, account, other_account = live
    old = store.create_blank_script(account, '正在看的脚本')
    store.save_blank_content(old['id'], '原来的正文')
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch()
        context = browser.new_context(viewport={'width':1440, 'height':1000})
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.add_init_script('window.tones=[];window.webkit={messageHandlers:{workbenchReturnSound:{postMessage:async x=>{tones.push(x);return true}}}}')
        def route(r):
            path = urlsplit(r.request.url).path
            if path == '/':
                html = Path('static/index.html').read_text()
                # Deliberately exclude draft-panel: discovery must not depend on its active-task poll.
                keep = ['app.js', 'workspace-navigation.js', 'return-feedback.js', 'return-sounds.js',
                        'script-import-notifications.js', 'writing-return-notifications.js']
                html = re.sub(r'<script\b[^>]*src="([^"]+)"[^>]*></script>',
                    lambda m: m[0] if any('/'+name+'?' in m[1] for name in keep) else '', html)
                return r.fulfill(body=html, content_type='text/html')
            if path.startswith(('/static/','/ui-design-standard/','/api/scripts/','/api/script-import','/api/writing-return','/api/return-notifications')) or path == '/api/accounts' or re.match(r'/api/accounts/[^/]+/scripts$',path):
                return r.continue_()
            return r.fulfill(body=json.dumps({'items':[]}), content_type='application/json')
        page.route('**/*', route)
        page.goto(base, wait_until='domcontentloaded')
        page.wait_for_function("!document.body.classList.contains('is-app-loading') && scriptListFullLoads===0")
        page.evaluate('id=>selectAccount(id)', account)
        page.evaluate('id=>selectScript(id)', old['id'])
        page.evaluate("window.selectWorkspaceModule('scripts')")
        editor = page.locator('#rewriteDraft')
        expect(editor).to_have_value('原来的正文')
        editor.click()
        page.wait_for_timeout(200)
        script = store.create_script_draft(account, {'title':'新仿写脚本','topic':'口播'})
        store.create_writing_agent_task(script['id'], task_id='live-return', endpoint=base+'/api/writing-agent-tasks/live-return', token='fixture')
        def submit(task, submission, text):
            response = context.request.post(base+'/api/writing-agent-tasks/'+task,
                headers={'X-Writing-Agent-Token':'fixture'}, data={'submissionId':submission,'content':text})
            assert response.ok, response.text()
        started = time.monotonic()
        submit('live-return','first','仿写第一稿')
        expect(page.locator(f'#historyList [data-script-id="{script["id"]}"]')).to_have_count(1,timeout=1500)
        list_elapsed = time.monotonic()-started
        expect(editor).to_have_value('原来的正文')
        assert page.evaluate('activeScriptId') == old['id']
        page.evaluate('id=>selectScript(id)',script['id'])
        expect(editor).to_have_value('仿写第一稿')
        editor.click()
        page.evaluate('rewriteDraft.setSelectionRange(1,3)')
        started = time.monotonic()
        submit('live-return','second','仿写第二稿已更新')
        expect(editor).to_have_value('仿写第二稿已更新',timeout=1500)
        editor_elapsed = time.monotonic()-started
        expect(editor).to_be_focused()
        assert page.evaluate('[rewriteDraft.selectionStart,rewriteDraft.selectionEnd]') == [1,3]
        assert page.evaluate('activeScript.writingAgentTask.submissionIds.length') == 2
        # Repeated delivery doesn't duplicate list items or replace local unsaved content.
        page.wait_for_function('tones.length===2',timeout=5000)
        page.evaluate("rewriteDraft.value='我的未保存内容';rewriteDraftDirty=true;rewriteDraftState='自动保存失败'")
        submit('live-return','third','服务器第三稿')
        page.wait_for_function('tones.length===3',timeout=5000)
        expect(editor).to_have_value('我的未保存内容')
        expect(page.locator('#toast')).to_contain_text('本地编辑')
        assert store.get_script(script['id'])['content'] == '服务器第三稿'
        foreign = store.create_blank_script(other_account, '其他账号稿')
        store.create_writing_agent_task(foreign['id'],task_id='foreign-return',endpoint=base+'/return',token='fixture')
        submit('foreign-return','one','其他账号正文')
        page.wait_for_function('tones.length===4',timeout=5000)
        assert page.evaluate('[activeAccountId,activeScriptId]') == [account,script['id']]
        expect(editor).to_have_value('我的未保存内容')
        assert not errors, errors
        print(f'{engine}: unseen list {list_elapsed:.3f}s; open editor {editor_elapsed:.3f}s')
        context.close()
        browser.close()
