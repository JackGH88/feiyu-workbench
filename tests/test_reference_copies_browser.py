import sys,re,json
from pathlib import Path
from urllib.parse import urlsplit
sys.path[:0]=[str(Path.cwd()),str(Path.cwd()/'tests')]
import test_reference_copies as fixtures
from playwright.sync_api import sync_playwright
def test_reference_copy_browser_flow():
    fixture=fixtures.ReferenceCopyTest();fixture.setUp()
    root=Path.cwd(); errors=[];blocked=[]
    try:
     with sync_playwright() as p:
      browser=p.chromium.launch()
      page=browser.new_page(viewport={'width':1440,'height':1000})
      page.on('pageerror',lambda e:errors.append(str(e)))
      def route(r):
       req=r.request;path=urlsplit(req.url).path
       if path=='/':
        html=(root/'static/index.html').read_text()
        keep=['breakdown.js','app.js','draft-panel.js','settings.js','workspace-navigation.js']
        html=re.sub(r'<script\b[^>]*src="([^"]+)"[^>]*></script>',lambda m:m[0] if any('/'+n+'?' in m[1] for n in keep) else '',html)
        return r.fulfill(body=html,content_type='text/html')
       if path.startswith(('/static/','/ui-design-standard/')):
        f=root/path.lstrip('/')
        if f.is_file():return r.fulfill(body=f.read_bytes(),content_type='text/css' if f.suffix=='.css' else 'text/javascript')
       allowed=path=='/api/accounts' or path=='/api/memory-settings' or '/memories' in path or '/breakdowns' in path or '/writing-assets' in path or '/topics' in path or '/positioning' in path or '/pending-experiences' in path or path.endswith(('/memory-selections','/writing-state','/writing-agent/preview')) or path==f'/api/accounts/{fixture.account}/scripts'
       if allowed:
        response=fixture.client.request(req.method,path+('?' + urlsplit(req.url).query if urlsplit(req.url).query else ''),content=req.post_data,headers={'content-type':'application/json'})
        return r.fulfill(status=response.status_code,body=response.content,content_type='application/json')
       blocked.append(path)
       return r.fulfill(body=json.dumps({'items':[]}),content_type='application/json')
      page.route('**/*',route)
      page.goto('http://reference.test/');page.wait_for_load_state('networkidle')
      page.evaluate('id => selectAccount(id)',fixture.account)
      page.evaluate("window.selectWorkspaceModule('split')")
      page.locator('.breakdown-item-open').first.click()
      page.locator('#breakdownActionsButton').click()
      page.locator('#breakdownCollectCopyButton').wait_for(state='visible')
      page.locator('#breakdownCollectCopyButton').click()
      page.wait_for_function("document.querySelector('#breakdownCollectCopyButton').textContent === '已加入爆款文案'")
      assert len(fixture.store.list_memories(fixture.account)['items'])==1
      page.screenshot(path='/tmp/reference-copy-breakdown.png',full_page=True)
      page.evaluate("window.selectWorkspaceModule('settings')")
      page.locator('[data-memory-filter="reference_copy"]').click()
      page.locator('#projectSettingsMemoryList .project-settings-memory-item').wait_for()
      page.locator('#projectSettingsMemoryList button',has_text='编辑').click()
      page.locator('#memoryModalBody').fill('')
      page.locator('#memoryModalBody').focus()
      page.keyboard.insert_text('长'*4001)
      assert len(page.locator('#memoryModalBody').input_value()) == 4001, '编辑不应截断输入'
      page.locator('#memoryModalSave').click()
      page.locator('#memoryModalError').wait_for(state='visible')
      assert '4000' in page.locator('#memoryModalError').inner_text()
      page.locator('#memoryModalBody').fill('浏览器编辑后的参考文案')
      page.locator('#memoryModalSave').click()
      page.locator('#memoryModal').wait_for(state='hidden')
      page.screenshot(path='/tmp/reference-copy-settings.png',full_page=True)
      pref = fixture.store.create_memory(fixture.account, {'title': '口语化', 'content': '使用短句，像聊天一样。', 'category': 'preference', 'scope': 'content'})
      fixture.store.create_memory(fixture.account, {'title': '具体案例', 'content': '用可验证的例子。', 'category': 'preference', 'scope': 'both'})
      fixture.store.create_memory(fixture.account, {'title': '仅结构偏好', 'content': '结构和内容统一应用', 'category': 'preference', 'scope': 'structure'})
      page.evaluate("window.selectWorkspaceModule('create')")
      page.wait_for_function("document.getElementById('draftPreferencesSummary').textContent === '写作偏好 · 自动应用 3 条'")
      page.locator('#draftPreferencesView').click()
      assert '使用短句，像聊天一样。' in page.locator('#draftPreferencesList').inner_text()
      assert '结构和内容统一应用' in page.locator('#draftPreferencesList').inner_text()
      page.set_viewport_size({'width':390,'height':844})
      page.locator('#draftPreferencesSummary').scroll_into_view_if_needed()
      page.screenshot(path='/tmp/writing-preferences-mobile.png',full_page=True)
      assert page.locator('.draft-preferences').evaluate('(e)=>e.scrollWidth <= e.clientWidth')
      page.set_viewport_size({'width':1440,'height':1000})
      page.locator('#draftPreferencesManage').click()
      page.wait_for_function("document.querySelector('[data-memory-filter=preference]').getAttribute('aria-pressed') === 'true'")
      assert page.locator('#projectSettingsPanelMemory').is_visible()
      fixture.store.set_memory_enabled(fixture.account, pref['id'], False)
      page.evaluate("window.selectWorkspaceModule('create')")
      page.wait_for_function("document.getElementById('draftPreferencesSummary').textContent === '写作偏好 · 自动应用 2 条'")
      assert page.locator('#draftSelectionSummary .draft-selection-hint').inner_text() == '右侧未选择时由 Agent 推荐'
      assert page.locator('#draftSelectionSummary > button').count() == 0
      assert page.locator('#draftReferenceCopyPanel').is_hidden()
      page.locator('#draftReferenceCopyView').click()
      checkbox=page.locator('#draftReferenceCopyList input');checkbox.wait_for();assert not checkbox.is_checked();checkbox.check()
      page.locator('#draftTopicInput').fill('AI工具使用方法')
      # Call the real preview through the panel; never invoke Agent/open or provider generation.
      page.locator('#draftPromptButton').click()
      page.locator('#draftPromptModal').wait_for(state='visible')
      assert '浏览器编辑后的参考文案' in page.locator('#draftPromptModalInput').input_value()
      page.locator('#closeDraftPromptButton').click()
      script=fixture.store.create_script_draft(fixture.account,{'topic':'测试已有脚本'})
      page.evaluate('args=>{ activeScriptId=args.script; activeAccountId=args.account; writingReferenceCopyIds=[]; }',{'script':script['id'],'account':fixture.account})
      page.evaluate('openWriteReferenceCopiesModal()')
      page.locator('#writeReferenceCopiesList input').check()
      page.locator('#writeReferenceCopiesSave').click()
      page.locator('#writeReferenceCopiesModal').wait_for(state='hidden')
      assert len(fixture.store.get_memory_selections(script['id'])['referenceCopyIds'])==1
      page.evaluate('openWriteReferenceCopiesModal()');assert page.locator('#writeReferenceCopiesList input').is_checked()
      page.locator('#writeReferenceCopiesCancel').click()
      page.evaluate("window.selectWorkspaceModule('settings')")
      page.set_viewport_size({'width':390,'height':844});page.wait_for_timeout(150)
      page.screenshot(path='/tmp/reference-copy-settings-mobile.png',full_page=True)
      geom=page.locator('#settingsContent').evaluate('(e)=>({client:e.clientWidth,scroll:e.scrollWidth})')
      assert geom['scroll']<=geom['client'],geom
      assert errors==[],errors
      print(json.dumps({'browser':'Chromium','flows':['collect','edit','draft selection+preview','script selection persistence'],'viewportChecks':[1440,390],'settingsGeometry':geom,'blockedUnrelatedEndpoints':sorted(set(blocked))},ensure_ascii=False))
      # Compact draft layout: display-only summaries, independent details and keyboard selection.
      fixture.store.create_memory(fixture.account, {'title': '语音服务一张图制作视频' * 6 + ' #AI #带货', 'content': '完整正文不应被摘要截断。\n保留第二行。', 'category': 'reference_copy'})
      fixture.store.create_memory(fixture.account, {'title': '#AI #创作', 'content': '纯标签标题正文', 'category': 'reference_copy'})
      page.evaluate("window.selectWorkspaceModule('create')")
      page.wait_for_function("document.querySelectorAll('#draftReferenceCopyList input').length === 3")
      assert page.locator('#draftPreferencesHint').is_hidden()
      hint_styles = page.evaluate("""() => ['#draftSelectionSummary .draft-selection-hint', '#draftPreferencesSummary .draft-selection-hint', '#draftReferenceCopyCount'].map(s => { const c=getComputedStyle(document.querySelector(s)); return [c.fontSize,c.fontWeight,c.color,c.fontFamily]; })""")
      assert hint_styles[1] == hint_styles[2], hint_styles
      assert hint_styles[1][0] == '14px', hint_styles
      assert hint_styles[0][1:] == hint_styles[1][1:], hint_styles
      assert page.locator('#draftPreferencesList').is_hidden()
      assert page.locator('#draftSelectionSummary .draft-selection-hint').inner_text() == '右侧未选择时由 Agent 推荐'
      assert page.locator('#draftSelectionSummary > button').count() == 0
      assert page.locator('#draftReferenceCopyPanel').is_hidden()
      page.locator('#draftReferenceCopyView').click()
      rows = page.locator('.draft-reference-row')
      tag_row = rows.filter(has_text='#AI #创作')
      assert tag_row.locator('label span').inner_text() == '#AI #创作'
      long_row = rows.filter(has_text='语音服务一张图制作视频').first
      assert long_row.locator('label span').inner_text() == '语音服务一张图制作视频' * 6 + ' #AI #带货'
      long_row.locator('button').click()
      assert not long_row.locator('input').is_checked()
      assert long_row.locator('.draft-reference-detail').inner_text() == '完整正文不应被摘要截断。\n保留第二行。'
      long_row.locator('button').click()
      long_row.locator('input').focus()
      page.keyboard.press('Space')
      assert long_row.locator('input').is_checked()
      assert page.locator('#draftReferenceCopyCount').inner_text() == '已选 1 / 3 篇'
      page.locator('#draftReferenceCopyView').click()
      assert page.locator('#draftSelectionSummary .draft-selection-hint').inner_text() == '右侧未选择时由 Agent 推荐'
      assert page.locator('#draftSelectionSummary > button').count() == 0
      assert page.locator('#draftReferenceCopyPanel').is_hidden()
      page.locator('#draftReferenceCopyView').click()
      assert long_row.locator('input').is_checked()
      assert page.locator('#draftReferenceCopyPanel').evaluate('(e)=>getComputedStyle(e).backgroundColor') == page.locator('#draftPreferencesList').evaluate('(e)=>getComputedStyle(e).backgroundColor')
      for width in [1440, 390]:
       page.set_viewport_size({'width':width,'height':1000})
       assert page.locator('.draft-settings').evaluate('(e)=>e.scrollWidth <= e.clientWidth')
       edges = page.evaluate("""() => {
        const rect = (s) => document.querySelector(s).getBoundingClientRect();
        return {left: rect('.draft-reference-option input').left - rect('#draftReferenceCopyPanel').left - 16,
          manage: rect('#draftReferenceCopyManage').right - rect('#draftPreferencesManage').right};
       }""")
       assert all(abs(value) < 1 for value in edges.values()), edges
       assert long_row.locator('label span').evaluate('(e)=>e.scrollWidth > e.clientWidth')
       page.locator('.draft-scheme-row').scroll_into_view_if_needed()
       page.screenshot(path=f'/tmp/draft-layout-{width}.png',full_page=True)
      page.route('**/memories', lambda r: r.fulfill(status=500, body='{"detail":"测试读取失败"}', content_type='application/json'))
      page.evaluate('id => window.loadDraftPanelData(id)', fixture.account)
      page.wait_for_function("document.querySelector('#draftPreferencesSummary').textContent.includes('读取失败')")
      assert page.locator('#draftPreferencesHint').is_visible()
      page.unroute('**/memories')
      for memory in fixture.store.list_memories(fixture.account)['items']:
       fixture.store.set_memory_enabled(fixture.account, memory['id'], False)
      page.evaluate('id => window.loadDraftPanelData(id)', fixture.account)
      page.wait_for_function("document.querySelector('#draftPreferencesSummary').textContent.includes('自动应用 0 条')")
      assert page.locator('#draftPreferencesHint').is_hidden()
      page.locator('#draftReferenceCopyView').click()
      assert page.locator('#draftReferenceCopyEmpty').is_visible()
      assert page.locator('#draftReferenceCopyCount').inner_text() == '已选 0 / 0 篇'
      for width in [1440, 390]:
       page.set_viewport_size({'width':width,'height':1000})
       page.wait_for_timeout(250)
       before = page.locator('.draft-preferences').evaluate('(e)=>e.getBoundingClientRect().top + scrollY')
       page.locator('#draftHookTab').click()
       page.locator('#draftHookList button', has_text='使用').first.click()
       page.locator('#draftStructureTab').click()
       page.locator('#draftStructureList button', has_text='使用').first.click()
       page.wait_for_timeout(250)
       after = page.locator('.draft-preferences').evaluate('(e)=>e.getBoundingClientRect().top + scrollY')
       assert abs(after-before) < 1, (width, before, after)
       assert page.locator('.draft-selection-chip').first.evaluate('(e)=>e.getBoundingClientRect().height') == 24
       page.locator('.draft-selection-clear').first.click()
       page.locator('.draft-selection-clear').first.click()
      assert page.locator('#draftAdvancedInput').is_hidden()
      page.locator('#draftAdvancedView').click()
      page.locator('#draftAdvancedInput').fill('少用专业词，结尾给一个明确动作')
      page.locator('#draftAdvancedView').click()
      assert page.locator('#draftAdvancedInput').is_hidden()
      page.locator('#draftAdvancedView').focus()
      page.keyboard.press('Enter')
      assert page.locator('#draftAdvancedInput').is_visible()
      assert page.locator('#draftAdvancedInput').input_value() == '少用专业词，结尾给一个明确动作'
      assert page.locator('#draftAdvancedView').get_attribute('aria-expanded') == 'true'
      assert page.locator('#draftAdvancedInput').evaluate('(e)=>getComputedStyle(e).backgroundColor') == page.locator('#draftPreferencesList').evaluate('(e)=>getComputedStyle(e).backgroundColor')
      assert page.locator('#draftAdvanced').evaluate('(e)=>e.scrollWidth<=e.clientWidth')
      page.locator('#draftReferenceCopyManage').click()
      page.wait_for_function("document.querySelector('[data-memory-filter=reference_copy]').getAttribute('aria-pressed') === 'true'")
      assert page.locator('#projectSettingsPanelMemory').is_visible()
      assert errors == [], errors
      browser.close()
    finally:
        try: fixture.tearDown()
        finally: fixture.doCleanups()

if __name__ == "__main__":
    test_reference_copy_browser_flow()
