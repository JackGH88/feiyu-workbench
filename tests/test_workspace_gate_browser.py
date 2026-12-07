"""Offline production DOM/JS lifecycle checks; never reads or mutates live accounts."""
import re
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
@pytest.mark.parametrize('width', [1280, 390])
def test_workspace_gate_lifecycle(engine, width, tmp_path):
    with sync_playwright() as p:
        browser = getattr(p, engine).launch()
        page = browser.new_page(viewport={'width': width, 'height': 850})
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('**/*', lambda route: route.abort())
        markup = (ROOT / 'static/index.html').read_text()
        markup = re.sub(r'<script\b[^>]*>[\s\S]*?</script>', '', markup)
        markup = re.sub(r'<link\b[^>]*>', '', markup)
        page.set_content(markup)
        for css in ['ui-design-standard/apple-minimal.css', 'static/styles.css', 'static/onboarding.css']:
            page.add_style_tag(content=(ROOT / css).read_text())
        page.evaluate('''() => {
          const saved = new Map([['workspaceModule.v1','scripts']]);
          Object.defineProperty(window, 'localStorage', {value:{getItem:k=>saved.get(k)||null,setItem:(k,v)=>saved.set(k,String(v)),removeItem:k=>saved.delete(k)}});
          window.db=[{id:'unclassified',name:'我的工作台',isSystem:false,platform:'both'}];
          window.failList=true; window.failCreate=false; window.calls=[]; window.cleared=[];
          window.homeModule={onAccountChange:id=>cleared.push(id)};
          window.onboardingModule={onAccountChange:()=>{},accountCreated:async a=>{window.onboarded=a.id;}};
          window.fetch=async (url,options={})=>{
            calls.push([url,options.method||'GET']);
            const reply=(data,ok=true)=>({ok,json:async()=>data});
            if(url==='/api/accounts'){
              if(options.method==='POST'){
                if(failCreate)return reply({message:'创建失败'},false);
                const a={id:'created',name:JSON.parse(options.body).name,isSystem:false,platform:'both'};db.push(a);return reply(a);
              }
              return failList?reply({message:'读取失败'},false):reply({items:db});
            }
            if(url.endsWith('/deletion-summary'))return reply({account:db.find(a=>url.includes(a.id)),scriptCount:0});
            if(options.method==='DELETE'){db=db.filter(a=>!url.endsWith('/'+a.id));return reply({deletedScriptIds:[]});}
            if(url.endsWith('/name')){const a=db.find(a=>url.includes(a.id));a.name=JSON.parse(options.body).name;return reply(a);}
            if(url.endsWith('/scripts'))return reply({items:[]});
            if(url.endsWith('/rewrite-prompt'))return reply({systemPrompt:'测试提示词'});
            throw new Error('Unexpected API '+url);
          };
        }''')
        page.add_script_tag(content=(ROOT / 'static/app.js').read_text())
        page.add_script_tag(content=(ROOT / 'static/workspace-navigation.js').read_text())
        expect(page.locator('#workspaceGateTitle')).to_have_text('工作台读取失败')
        expect(page.locator('.tool-layout')).to_be_hidden()
        expect(page.locator('#workspaceGateCreate')).to_be_hidden()
        page.evaluate('failList=false')
        page.locator('#workspaceGateRetry').click()
        expect(page.locator('.tool-layout')).to_be_visible()
        expect(page.locator('#workspaceGate')).to_be_hidden()
        page.locator('#accountSwitcherButton').click()
        record=page.locator('.account-record')
        record.dispatch_event('pointerdown', {'pointerId': 1, 'pointerType': 'mouse', 'button': 0})
        expect(page.locator('.account-record-row')).to_have_class(re.compile('is-delete-revealed'), timeout=7000)
        record.dispatch_event('pointerup', {'pointerId': 1, 'pointerType': 'mouse'})
        page.locator('.account-record-edit').click()
        page.locator('#accountEditNameInput').fill('个性工作台')
        page.locator('#saveAccountEditButton').click()
        expect(page.locator('#currentAccountName')).to_have_text('个性工作台')
        # Open the same production deletion flow without a second five-second hold.
        page.evaluate('openAccountDeleteModal("unclassified")')
        expect(page.locator('#accountDeleteModalDescription')).to_contain_text('删除后，需要创建新的工作台才能继续使用。')
        page.locator('#confirmAccountDeleteButton').click()
        expect(page.locator('#workspaceGateTitle')).to_have_text('创建你的工作台')
        expect(page.locator('.tool-layout')).to_be_hidden()
        page.screenshot(path=str(tmp_path / f'empty-{engine}-{width}.png'))
        assert page.evaluate('activeAccountId === null && activeScriptId === null && cleared.includes(null)')
        count = page.evaluate('calls.length')
        page.evaluate('selectWorkspaceModule("scripts")')
        assert page.evaluate('calls.length') == count
        expect(page.locator('.tool-layout')).to_be_hidden()
        page.evaluate('bootstrapWorkspace()')
        expect(page.locator('#workspaceGateTitle')).to_have_text('创建你的工作台')
        page.locator('#workspaceGateCreate').click()
        page.locator('#cancelAccountCreateButton').click()
        expect(page.locator('#workspaceGateCreate')).to_be_focused()
        page.locator('#workspaceGateCreate').click()
        page.locator('#accountNameInput').fill('重新出发')
        page.evaluate('failCreate=true')
        page.locator('#saveAccountCreateButton').click()
        expect(page.locator('#saveAccountCreateButton')).to_be_enabled()
        expect(page.locator('#accountCreateModal')).to_be_visible()
        expect(page.locator('.tool-layout')).to_be_hidden()
        page.evaluate('failCreate=false')
        page.locator('#saveAccountCreateButton').click()
        expect(page.locator('.tool-layout')).to_be_visible()
        expect(page.locator('#workspaceGate')).to_be_hidden()
        expect(page.locator('.tool-layout')).to_have_attribute('data-workspace-module','today')
        expect(page.locator('#currentAccountName')).to_have_text('重新出发')
        assert page.evaluate('onboarded') == 'created'
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert not errors, errors
        browser.close()
