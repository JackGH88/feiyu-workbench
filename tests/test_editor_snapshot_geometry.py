"""The inert editor snapshot must use the same geometry as the committed editor."""
from pathlib import Path
import pytest
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('engine',['chromium','webkit'])
@pytest.mark.parametrize('width',[1280,680])
def test_snapshot_geometry(engine,width):
    html=(ROOT/'static/index.html').read_text()
    editor=html[html.index('<section id="rewriteStage"'):html.index('<section id="splitStage"')]
    with sync_playwright() as pw:
        browser=getattr(pw,engine).launch()
        page=browser.new_page(viewport={'width':width,'height':900})
        page.set_content('<main id="workspaceContent" class="workspace-content"><nav id="stageNavigator"><button data-stage="edit">编辑</button></nav><section id="taskWorkspace" class="task-workspace">'+editor+'</section></main>')
        page.add_style_tag(path=str(ROOT/'static/styles.css'))
        page.add_script_tag(path=str(ROOT/'static/script-navigation.js'))
        result=page.evaluate('''()=>{
          window.context={accountId:'a',scriptId:'555'};window.WorkbenchScriptContext=()=>context;
          document.querySelector('#workspaceTitle').textContent='555';
          document.querySelector('#workspaceMeta').textContent='创建时间：2026/10/31/ 18:57';
          document.querySelector('#editorPendingExperiencesButton').hidden=false;
          document.querySelector('#editorPendingExperiencesButton').textContent='待确认经验 7';
          document.querySelector('#rewriteDraft').value='555';
          document.querySelector('.script-editor-grid').classList.add('is-blank-editor');
          document.querySelector('#sourceTranscript').parentElement.hidden=true;
          document.querySelector('#scrollSyncButton').hidden=true;
          document.querySelector('.editor-content-actions').hidden=true;
          const measure=root=>['.am-section-title','.workspace-meta-row','.workspace-meta-row p','.rewrite-editor-panel textarea'].map(q=>{
            const n=root.querySelector(q),r=n.getBoundingClientRect();return {q,x:r.x,y:r.y,width:r.width,height:r.height};
          });
          const before=measure(document.querySelector('#rewriteStage'));
          WorkbenchScriptNavigation.begin({accountId:'a',scriptId:'other'});
          WorkbenchScriptNavigation.finish();context.scriptId='other';document.querySelector('#rewriteStage').hidden=true;
          WorkbenchScriptNavigation.begin({accountId:'a',scriptId:'555',stage:'edit'});
          const clone=document.querySelector('[data-native-preview]');
          return {before,during:measure(clone),duplicateIds:clone.querySelectorAll('[id]').length,inert:clone.inert};
        }''')
        assert result['duplicateIds']==0 and result['inert']
        for a,b in zip(result['before'],result['during']):
            for prop in ['x','y','width','height']:
                assert abs(a[prop]-b[prop])<1,(engine,width,a,b)
        browser.close()
