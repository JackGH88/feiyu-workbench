"""Real browser UI against isolated local API storage; no upstream generation."""
import json
import re
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright, expect
from test_writing_endings import library, api


def test_endings_and_editable_presets_browser(api):
    client, store, account, other = api
    root = Path.cwd()
    errors = []
    requests = []
    fail_next = {"method": ""}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('dialog', lambda dialog: dialog.accept())
        def route(r):
            req = r.request
            path = urlsplit(req.url).path
            if path == '/':
                html = (root / 'static/index.html').read_text()
                keep = ['app.js', 'draft-panel.js', 'workspace-navigation.js']
                html = re.sub(r'<script\b[^>]*src="([^"]+)"[^>]*></script>', lambda m: m[0] if any('/' + name + '?' in m[1] for name in keep) else '', html)
                return r.fulfill(body=html, content_type='text/html')
            if path.startswith(('/static/', '/ui-design-standard/')):
                file = root / path.lstrip('/')
                if file.is_file():
                    return r.fulfill(body=file.read_bytes(), content_type='text/css' if file.suffix == '.css' else 'text/javascript')
            allowed = path == '/api/accounts' or '/writing-assets' in path or any(x in path for x in ('/topics', '/memories', '/positioning', '/writing-pending')) or path.endswith(('/scripts', '/writing-agent/preview', '/scripts/draft'))
            if allowed:
                if fail_next["method"] == req.method and '/writing-assets/' in path:
                    fail_next["method"] = ""
                    return r.fulfill(status=500, body=json.dumps({"detail": {"message": "测试保存失败"}}), content_type='application/json')
                requests.append((req.method, path, req.post_data))
                response = client.request(req.method, path, content=req.post_data, headers={'content-type': 'application/json'})
                return r.fulfill(status=response.status_code, body=response.content, content_type='application/json')
            return r.fulfill(body=json.dumps({'items': []}), content_type='application/json')
        page.route('**/*', route)
        page.goto('http://writing.test/')
        page.evaluate('id => selectAccount(id)', account)
        page.evaluate("window.selectWorkspaceModule('create')")
        expect(page.locator('#draftHookList article')).to_have_count(6)
        for tab, list_id, label in [('draftHookTab', 'draftHookList', '开头钩子'), ('draftStructureTab', 'draftStructureList', '内容结构'), ('draftEndingTab', 'draftEndingList', '结尾引导')]:
            page.locator('#' + tab).click()
            card = page.locator('#' + list_id + ' article').first
            original_name = card.locator('h4').inner_text()
            expect(card.locator('.structure-steps' if list_id == 'draftStructureList' else '.asset-card-example')).to_be_visible()
            expect(card.locator('details')).to_have_count(0)
            card.get_by_role('button', name='使用', exact=True).click()
            card.get_by_role('button', name='编辑素材 ' + original_name, exact=True).click()
            expect(page.locator('[data-asset-kind]').first).to_be_disabled()
            expect(page.locator('#draftAssetNoteInput')).to_have_count(0)
            expect(page.locator('#draftAssetModal input:not([type="hidden"]):visible, #draftAssetModal textarea:visible')).to_have_count(2)
            if list_id == 'draftStructureList':
                expect(page.locator('#draftAssetExampleInput')).to_be_hidden()
                expect(page.locator('#draftAssetContentInput')).to_be_visible()
            else:
                expect(page.locator('#draftAssetContentInput')).to_be_hidden()
                expect(page.locator('#draftAssetExampleInput')).to_be_visible()
            page.screenshot(path='/tmp/two-fields-' + list_id + '.png')
            page.locator('#draftAssetNameInput').fill('更新' + label)
            page.locator('#draftAssetContentInput' if list_id == 'draftStructureList' else '#draftAssetExampleInput').fill('开场 → 更新示例' if list_id == 'draftStructureList' else '这是更新后的示例')
            page.locator('#saveDraftAssetButton').click()
            expect(page.locator('#draftAssetModal')).to_be_hidden()
            expect(page.locator('#draftSelectionSummary')).to_contain_text('更新' + label)
            expect(card).to_contain_text('更新示例' if list_id == 'draftStructureList' else '这是更新后的示例')
            last_patch = next(json.loads(body) for method, _, body in reversed(requests) if method == 'PATCH')
            if list_id == 'draftStructureList':
                assert last_patch['example'] == ''
                assert '→' in last_patch['content']
            else:
                assert last_patch['content'] == last_patch['example'] == '这是更新后的示例'
                assert last_patch['example']
            card.hover()
            card.get_by_role('button', name='删除素材 更新' + label, exact=True).click()
            expect(page.locator('#draftSelectionSummary')).not_to_contain_text('更新' + label)
        assert all('kind' not in json.loads(body) for method, _, body in requests if method == 'PATCH')
        page.locator('#draftAddAssetButton').click()
        expect(page.locator('#draftAssetKindEnding')).to_have_attribute('aria-selected', 'true')
        for kind in ['Structure', 'Hook', 'Ending']:
            page.locator('#draftAssetKind' + kind).click()
            expect(page.locator('#draftAssetModal input:not([type="hidden"]):visible, #draftAssetModal textarea:visible')).to_have_count(2)
        page.set_viewport_size({'width': 390, 'height': 844})
        expect(page.locator('#draftAssetModal input:not([type="hidden"]):visible, #draftAssetModal textarea:visible')).to_have_count(2)
        page.set_viewport_size({'width': 1440, 'height': 1000})
        page.locator('#draftAssetNameInput').fill('我的结尾')
        page.locator('#draftAssetExampleInput').fill('请观众实践一次')
        page.locator('#saveDraftAssetButton').click()
        expect(page.locator('#draftSelectionSummary')).to_contain_text('我的结尾')
        page.locator('#draftTopicInput').fill('整理资料')
        page.locator('#draftPromptButton').click()
        expect(page.locator('#draftPromptModalInput')).to_have_value(re.compile('请观众实践一次'))
        page.evaluate("document.querySelector('#draftPromptModal').hidden = true")
        page.screenshot(path='/tmp/writing-endings-desktop.png', full_page=True)
        page.set_viewport_size({'width': 390, 'height': 844})
        toolbar = page.locator('.draft-library-toolbar')
        toolbar.scroll_into_view_if_needed()
        assert toolbar.evaluate('(e) => e.scrollWidth <= e.clientWidth')
        tabs = page.locator('#draftLibraryTabs').bounding_box()
        add = page.locator('#draftAddAssetButton').bounding_box()
        assert tabs['y'] + tabs['height'] <= add['y'] or tabs['x'] + tabs['width'] <= add['x']
        page.screenshot(path='/tmp/writing-endings-mobile.png', full_page=True)
        page.set_viewport_size({'width': 1440, 'height': 1000})
        page.evaluate('id => selectAccount(id)', other)
        expect(page.locator('#draftEndingList article')).to_have_count(6)
        expect(page.locator('#draftSelectionSummary')).not_to_contain_text('我的结尾')
        page.evaluate('id => selectAccount(id)', account)
        expect(page.locator('#draftEndingList')).to_contain_text('我的结尾')
        expect(page.locator('#draftHookList article')).to_have_count(5)
        page.locator('#draftEndingTab').click()
        custom = page.locator('#draftEndingList article').filter(has_text='我的结尾')
        custom.hover()
        custom.get_by_role('button', name='编辑素材 我的结尾', exact=True).click()
        page.locator('#draftAssetNameInput').fill('失败修改')
        fail_next['method'] = 'PATCH'
        page.locator('#saveDraftAssetButton').click()
        expect(page.locator('#draftAssetModalError')).to_contain_text('测试保存失败')
        expect(page.locator('#draftAssetModal')).to_be_visible()
        assert any(x['name'] == '我的结尾' for x in store.list_writing_assets(account)['endings'])
        page.locator('#cancelDraftAssetButton').click()
        custom.hover()
        fail_next['method'] = 'DELETE'
        custom.get_by_role('button', name='删除素材 我的结尾', exact=True).click()
        expect(custom).to_have_count(1)
        # Hold the successful PATCH response while the user changes workspaces.
        page.evaluate("""() => {
            const original = window.fetch;
            window.fetch = async (...args) => {
                const response = await original(...args);
                if (args[1]?.method === 'PATCH' && String(args[0]).includes('/writing-assets/')) {
                    await new Promise(resolve => { window.releaseAssetResponse = resolve; });
                }
                return response;
            };
        }""")
        custom.hover()
        custom.get_by_role('button', name='编辑素材 我的结尾', exact=True).click()
        page.locator('#draftAssetNameInput').fill('异步保存结尾')
        page.locator('#saveDraftAssetButton').click()
        page.wait_for_function('Boolean(window.releaseAssetResponse)')
        page.evaluate('id => selectAccount(id)', other)
        expect(page.locator('#draftEndingList article')).to_have_count(6)
        page.evaluate('window.releaseAssetResponse()')
        expect(page.locator('#draftSelectionSummary')).not_to_contain_text('异步保存结尾')
        expect(page.locator('#draftEndingList')).not_to_contain_text('异步保存结尾')
        expect(page.locator('#draftAssetModal')).to_be_hidden()
        page.reload()
        page.evaluate('id => selectAccount(id)', account)
        page.evaluate("window.selectWorkspaceModule('create')")
        expect(page.locator('#draftHookList article')).to_have_count(5)
        expect(page.locator('#draftEndingList')).to_contain_text('异步保存结尾')
        # Legacy descriptions are never presented as examples.
        legacy = store.create_writing_asset(account, {'kind': 'hook', 'name': '历史无示例', 'content': '历史内容', 'note': '保留历史说明'})
        page.evaluate('id => window.loadDraftPanelData(id)', account)
        page.locator('#draftHookTab').click()
        legacy_card = page.locator('#draftHookList article').filter(has_text='历史无示例')
        expect(legacy_card.locator('.asset-card-example')).to_have_text('暂无示例')
        legacy_card.hover()
        legacy_card.get_by_role('button', name='编辑素材 历史无示例', exact=True).click()
        page.locator('#saveDraftAssetButton').click()
        expect(page.locator('#draftAssetModalError')).to_have_text('请填写素材示例。')
        page.locator('#draftAssetExampleInput').fill('补充的示例')
        page.locator('#saveDraftAssetButton').click()
        expect(page.locator('#draftAssetModal')).to_be_hidden()
        expect(legacy_card.locator('.asset-card-example')).to_have_text('补充的示例')
        saved_legacy = next(item for item in store.list_writing_assets(account)['hooks'] if item['id'] == legacy['id'])
        assert saved_legacy['note'] == '保留历史说明'
        assert saved_legacy['content'] == saved_legacy['example'] == '补充的示例'
        for kind, tab, list_id, field, example in [
            ('Hook', 'draftHookTab', 'draftHookList', 'draftAssetExampleInput', '新增开头示例'),
            ('Structure', 'draftStructureTab', 'draftStructureList', 'draftAssetContentInput', '开场 → 方法 → 总结'),
        ]:
            page.locator('#' + tab).click()
            page.locator('#draftAddAssetButton').click()
            page.locator('#draftAssetNameInput').fill('新增' + kind)
            page.locator('#saveDraftAssetButton').click()
            expect(page.locator('#draftAssetModalError')).to_have_text('请填写素材示例。')
            page.locator('#' + field).fill(example)
            page.locator('#saveDraftAssetButton').click()
            expect(page.locator('#draftAssetModal')).to_be_hidden()
            new_card = page.locator('#' + list_id + ' article').filter(has_text='新增' + kind)
            expect(new_card.locator('.structure-steps' if kind == 'Structure' else '.asset-card-example')).to_be_visible()
            page.evaluate('id => window.loadDraftPanelData(id)', account)
            expect(new_card).to_contain_text('方法' if kind == 'Structure' else example)
        for item in store.list_writing_assets(account)['endings']:
            store.delete_account_writing_asset(account, item['id'])
        page.evaluate('id => window.loadDraftPanelData(id)', account)
        page.locator('#draftEndingTab').click()
        expect(page.locator('#draftEndingList article')).to_have_count(0)
        expect(page.locator('#draftEndingEmpty')).to_contain_text('还没有结尾引导')
        assert not errors, errors
        browser.close()
