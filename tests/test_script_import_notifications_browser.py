"""Real SSE + HTTP import into isolated storage, exercised in Chromium and WebKit."""
import json
import re
import socket
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import uvicorn
from playwright.sync_api import sync_playwright, expect
from app import main
from app.script_import import ScriptImporter
from test_writing_endings import library


@pytest.fixture
def live(library, monkeypatch):
    store, a, b = library
    monkeypatch.setattr(main, 'workspace_store', store)
    main.script_import_event_hub.resume()
    sock = socket.socket(); sock.bind(('127.0.0.1', 0)); sock.listen(128)
    server = uvicorn.Server(uvicorn.Config(main.app, log_level='error', lifespan='off'))
    thread = threading.Thread(target=server.run, kwargs={'sockets':[sock]}, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started: break
        time.sleep(.02)
    assert server.started
    yield f'http://127.0.0.1:{sock.getsockname()[1]}', store, a, b
    server.should_exit = True
    thread.join(timeout=5)
    if thread.is_alive():
        server.force_exit = True; thread.join(timeout=2)
    sock.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_live_import_refresh_preserves_editor_and_filters(live, engine):
    base, store, a, b = live
    old = store.create_blank_script(a, '原脚本')
    store.save_blank_content(old['id'], '正在编辑的原稿')
    identity = ScriptImporter(store).identity()
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch()
        context = browser.new_context(viewport={'width':1440, 'height':1000})
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.add_init_script('''window.chimes=[];window.shown=[];
          window.webkit={messageHandlers:{workbenchReturnSound:{postMessage:async msg=>{chimes.push(msg);return true}}}};
        ''')
        def route(r):
            path = urlsplit(r.request.url).path
            if path == '/':
                html = Path('static/index.html').read_text()
                keep = ['app.js', 'workspace-navigation.js', 'return-feedback.js', 'return-sounds.js', 'script-import-notifications.js']
                html = re.sub(r'<script\b[^>]*src="([^"]+)"[^>]*></script>',
                              lambda m: m[0] if any('/'+name+'?' in m[1] for name in keep) else '', html)
                return r.fulfill(body=html, content_type='text/html')
            if path.startswith(('/static/', '/ui-design-standard/')):
                return r.continue_()
            if path.startswith(('/api/script-import', '/api/return-notifications')) or path == '/api/accounts' or re.match(r'/api/accounts/[^/]+/scripts$', path) or path.startswith('/api/scripts/'):
                return r.continue_()
            return r.fulfill(body=json.dumps({'items':[]}), content_type='application/json')
        page.route('**/*', route)
        page.goto(base, wait_until='domcontentloaded')
        page.wait_for_function("!document.body.classList.contains('is-app-loading') && workspaceAccountState !== 'loading' && scriptListFullLoads === 0")
        page.evaluate('id => selectAccount(id)', a)
        page.evaluate('id => selectScript(id)', old['id'])
        page.evaluate("window.selectWorkspaceModule('scripts')")
        page.evaluate('''() => {const original=window.showToast;window.showToast=(...args)=>{shown.push(args);return original(...args)}}''')
        editor = page.locator('#rewriteDraft')
        expect(editor).to_have_value('正在编辑的原稿')
        editor.click()
        page.evaluate("rewriteDraft.value='尚未保存的手工修改'; rewriteDraft.setSelectionRange(2,5)")
        page.wait_for_timeout(200)  # Establish the silent baseline and live stream.
        def submit(sid, account=a, content=None, force=False):
            response = context.request.post(base+'/api/script-import', data={
                'workbenchId': identity, 'accountId':account, 'submissionId':sid,
                'title':'新脚本'+sid, 'content':content or '新稿'+sid, 'forceNew':force})
            assert response.ok, response.text()
            return response.json()
        start = time.monotonic()
        first = submit('first')
        entry = page.locator(f'#historyList [data-script-id="{first["scriptId"]}"]')
        expect(entry).to_have_count(1, timeout=1500)
        elapsed = time.monotonic()-start
        assert elapsed < 1.5, elapsed
        expect(page.locator('#toast')).to_contain_text('A ·《新脚本first》脚本已回传')
        expect(editor).to_have_value('尚未保存的手工修改')
        assert store.get_script(old['id'])['content'] == '正在编辑的原稿'
        expect(editor).to_be_focused()
        assert page.evaluate('[activeAccountId, activeScriptId]') == [a, old['id']]
        assert page.evaluate('[rewriteDraft.selectionStart,rewriteDraft.selectionEnd]') == [2,5]
        page.wait_for_function('chimes.length === 1')
        submit('first')
        page.wait_for_timeout(250)
        assert page.evaluate('chimes.length') == 1
        # Filter remains unchanged; success still names the owning account.
        page.evaluate("scriptStatusFilter='published'; renderScriptList()")
        submit('filtered')
        page.wait_for_function('shown.length === 2', timeout=5000)
        assert page.evaluate('scriptStatusFilter') == 'published'
        assert page.locator('#historyList [data-script-id]').count() == 0
        expect(editor).to_have_value('尚未保存的手工修改')
        submit('other', b)
        page.wait_for_function('shown.length === 3', timeout=5000)
        assert page.evaluate('[activeAccountId,activeScriptId]') == [a,old['id']]
        assert 'B ·《新脚本other》' in page.evaluate('shown.at(-1)[0]')
        page.wait_for_function('chimes.length === 3', timeout=5000)
        # No history sounds when loading a second page on the same workbench.
        page.reload(wait_until='domcontentloaded')
        page.wait_for_timeout(300)
        assert page.evaluate('chimes.length') == 0
        assert not errors, errors
        print(f'{engine}: live SSE import visible after {elapsed:.3f}s; editor preserved')
        context.close(); browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_list_only_refresh_rejects_stale_reads_and_preserves_empty_selection(engine):
    app = Path('static/app.js').read_text()
    start = app.index('let scriptListReadSequence = 0;')
    end = app.index('\nasync function loadScripts(', start)
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch()
        page = browser.new_page()
        page.set_content('<aside id="sidebar"><div id="list"></div></aside><textarea id="editor">未保存正文</textarea>')
        page.evaluate('''() => {
            window.activeAccountId='a';window.activeScriptId=null;window.workspaceSwitchVersion=1;
            window.scripts=[];window.scriptList=document.querySelector('#list');window.scriptSidebar=document.querySelector('#sidebar');
            window.readJson=async r=>r;window.requests=[];window.fetch=()=>new Promise(resolve=>requests.push(resolve));
            window.renderScriptList=()=>{scriptList.textContent=scripts.map(s=>s.id).join(',')};
        }''')
        page.add_script_tag(content=app[start:end])
        page.evaluate("() => {window.first=refreshImportedScriptList('a');window.second=refreshImportedScriptList('a')}")
        page.evaluate("requests[1]({items:[{id:'new'}]})")
        page.evaluate("requests[0]({items:[{id:'stale'}]})")
        page.evaluate('async()=>{await first;await second}')
        assert page.evaluate('scripts.map(s=>s.id)') == ['new']
        assert page.evaluate('activeScriptId') is None
        page.evaluate("() => {window.third=refreshImportedScriptList('a');activeAccountId='b';workspaceSwitchVersion++}")
        page.evaluate("requests[2]({items:[{id:'wrong-account'}]})")
        page.evaluate('async()=>await third')
        assert page.evaluate('scripts.map(s=>s.id)') == ['new']
        expect(page.locator('#editor')).to_have_value('未保存正文')
        page.evaluate("""() => {
            activeAccountId='a';workspaceSwitchVersion++;
            window.fourth=refreshImportedScriptList('a');
            activeAccountId='b';workspaceSwitchVersion++;
            activeAccountId='a';workspaceSwitchVersion++;
        }""")
        page.evaluate("requests[3]({items:[{id:'stale-roundtrip'}]})")
        assert page.evaluate('async()=>await fourth') is False
        assert page.evaluate('scripts.map(s=>s.id)') == ['new']
        page.evaluate("""() => {
            scriptList.style.cssText='height:100px;overflow:auto';
            window.renderScriptList=()=>{scriptList.innerHTML=scripts.map(s=>'<div style="height:30px">'+s.id+'</div>').join('')};
            scripts=Array.from({length:20},(_,i)=>({id:String(i)}));renderScriptList();scriptList.scrollTop=120;
            const editor=document.querySelector('#editor');editor.focus();editor.setSelectionRange(1,3);
            window.fifth=refreshImportedScriptList('a');
        }""")
        page.evaluate("requests[4]({items:[{id:'imported'},...scripts]})")
        assert page.evaluate('async()=>await fifth') is True
        assert page.evaluate('scriptList.scrollTop') == 120
        expect(page.locator('#editor')).to_be_focused()
        assert page.evaluate('[document.activeElement.selectionStart,document.activeElement.selectionEnd]') == [1,3]
        assert page.evaluate('activeScriptId') is None
        browser.close()
