from pathlib import Path
import re
import pytest
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]

def section(stage):
    html=(ROOT/'static/index.html').read_text();start=html.index('<section id="'+stage+'Stage"');depth=0
    for m in re.finditer(r'<(/?)section\b[^>]*>',html[start:]):
        depth+=-1 if m[1] else 1
        if depth==0:return html[start:start+m.end()]

@pytest.mark.parametrize('engine',['chromium','webkit'])
@pytest.mark.parametrize('width',[1280,680])
@pytest.mark.parametrize('stage',['title','publish'])
def test_native_snapshot(engine,width,stage):
    with sync_playwright() as pw:
        browser=getattr(pw,engine).launch();page=browser.new_page(viewport={'width':width,'height':1000})
        page.set_content('<main id="workspaceContent" class="workspace-content"><nav id="stageNavigator"><button data-stage="'+stage+'">阶段</button></nav><section id="taskWorkspace" class="task-workspace">'+section(stage)+'</section></main>')
        page.add_style_tag(path=str(ROOT/'static/styles.css'));page.add_script_tag(path=str(ROOT/'static/script-navigation.js'))
        result=page.evaluate('''async stage=>{
          const panel=document.getElementById(stage+'Stage');panel.hidden=false;
          window.context={accountId:'a',scriptId:'one',stage};window.WorkbenchScriptContext=()=>context;
          const geometry=root=>[root,...root.querySelectorAll('header,.title-platform-groups,.publish-workbench')].map(n=>{const r=n.getBoundingClientRect();return [r.x,r.y,r.width,r.height]});
          const before=geometry(panel);
          WorkbenchScriptNavigation.begin({accountId:'a',scriptId:'other'});WorkbenchScriptNavigation.finish();context.scriptId='other';panel.hidden=true;
          WorkbenchScriptNavigation.begin({accountId:'a',scriptId:'one',stage});
          const preview=document.querySelector('[data-native-preview="'+stage+'"]');
          const result={exists:!!preview,inert:preview?.inert,ids:preview?.querySelectorAll('[id]').length,before,after:preview?geometry(preview):null};
          if(stage==='publish'){
            context.scriptId='one';panel.hidden=false;document.querySelector('#publishAssetsStatus').dataset.state='loading';
            WorkbenchScriptNavigation.finish();result.retainedWhileLoading=preview.isConnected;
            WorkbenchScriptNavigation.publishReady({accountId:'a',scriptId:'other'});result.staleIgnored=preview.isConnected;
            let seeded=false;WorkbenchPublishPreviews={seedFromSnapshot:node=>{seeded=node===preview},whenReady:()=>new Promise(()=>{})};
            document.querySelector('#publishAssetsStatus').dataset.state='';WorkbenchScriptNavigation.publishReady(context);
            result.imageSeeded=seeded;result.finished=!preview.isConnected&&!panel.inert;
          }
          return result;
        }''',stage)
        assert result['exists'] and result['inert'] and result['ids']==0,result
        for a,b in zip(result['before'],result['after']):assert all(abs(x-y)<1 for x,y in zip(a,b)),result
        if stage=='publish':assert all(result[k] for k in ['retainedWhileLoading','staleIgnored','imageSeeded','finished']),result
        browser.close()

@pytest.mark.parametrize('engine',['chromium','webkit'])
def test_publish_thumbnail_refresh_keeps_visible_image(engine):
    with sync_playwright() as pw:
        browser=getattr(pw,engine).launch();page=browser.new_page(viewport={'width':1280,'height':900})
        page.route('**/publish-assets/preview/**',lambda route:route.fulfill(content_type='image/svg+xml',body='<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400"><rect width="300" height="400" fill="gray"/></svg>'))
        page.set_content('<base href="http://fixture.test">'+section('publish'))
        page.add_script_tag(path=str(ROOT/'static/publish-previews.js'))
        page.evaluate('''async()=>{window.assets={covers:{'3:4':{path:'a.png',name:'a.png'}}};WorkbenchPublishPreviews.render({accountId:'a',scriptId:'one',assets});await WorkbenchPublishPreviews.whenReady()}''')
        result=page.evaluate('''async()=>{const button=document.querySelector('[data-publish-preview="portrait"]'),before=button.querySelector('img'),url=before.src;WorkbenchPublishPreviews.render({accountId:'a',scriptId:'one',assets:structuredClone(assets)});const retained=button.querySelector('img')===before;await WorkbenchPublishPreviews.whenReady();return {retained,refreshed:button.querySelector('img').src!==url}}''')
        assert result['retained'] and result['refreshed'],result
        seeded=page.evaluate('''async()=>{const snapshot=document.querySelector('#publishStage').cloneNode(true),button=document.querySelector('[data-publish-preview="portrait"]');WorkbenchPublishPreviews.render({accountId:'a',scriptId:'two',assets});WorkbenchPublishPreviews.seedFromSnapshot(snapshot);const isolated=!button.querySelector('img');WorkbenchPublishPreviews.render({accountId:'a',scriptId:'one',assets});WorkbenchPublishPreviews.seedFromSnapshot(snapshot);const restored=!!button.querySelector('img');await WorkbenchPublishPreviews.whenReady();return {isolated,restored}}''')
        assert seeded['isolated'] and seeded['restored'],seeded
        browser.close()
