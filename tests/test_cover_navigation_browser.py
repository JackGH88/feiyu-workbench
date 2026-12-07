from pathlib import Path
import pytest
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('engine',['chromium','webkit'])
@pytest.mark.parametrize('width',[1280,680])
def test_cover_snapshot_and_image_retention(engine,width):
    html=(ROOT/'static/index.html').read_text()
    cover=html[html.index('<section id="coverStage"'):html.index('<section id="publishStage"')]
    app=(ROOT/'static/app.js').read_text()
    render=app[app.index('function renderCoverResults()'):app.index('function renderCoverTemplates()')]
    with sync_playwright() as pw:
        browser=getattr(pw,engine).launch();page=browser.new_page(viewport={'width':width,'height':1000})
        page.set_content('<main id="workspaceContent" class="workspace-content"><nav id="stageNavigator"><button data-stage="edit">编辑</button><button data-stage="cover">封面</button></nav><section id="taskWorkspace" class="task-workspace">'+cover+'</section></main>')
        page.add_style_tag(path=str(ROOT/'static/styles.css'))
        page.add_script_tag(path=str(ROOT/'static/script-navigation.js'))
        page.add_script_tag(content=render)
        result=page.evaluate('''()=>{
          window.coverResultList=document.querySelector('#coverResultList');window.coverResultsRegion=document.querySelector('#coverResultsRegion');
          window.coverGenerationItems=()=>[];
          const svg='data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400"><rect width="300" height="400" fill="gray"/></svg>';
          window.coverDemo={pendingJobs:[],results:[{aspect:'3:4',status:'success',imageUrl:svg}],selectedResult:'',generatedReference:''};
          renderCoverResults();const card=coverResultList.firstElementChild,image=card.querySelector('img');
          renderCoverResults();const retained=coverResultList.firstElementChild===card&&card.querySelector('img')===image;
          coverDemo.selectedResult='portrait';renderCoverResults();const selected=card.querySelector('.cover-result-select').getAttribute('aria-pressed');
          const panel=document.querySelector('#coverStage');panel.hidden=false;
          window.context={accountId:'a',scriptId:'cover',stage:'cover'};window.WorkbenchScriptContext=()=>context;
          const geometry=root=>['.am-section-title','.cover-input-grid','.cover-result-list'].map(q=>{const b=root.querySelector(q).getBoundingClientRect();return [b.x,b.y,b.width,b.height]});
          const before=geometry(panel);
          WorkbenchScriptNavigation.begin({accountId:'a',scriptId:'other'});WorkbenchScriptNavigation.finish();context.scriptId='other';panel.hidden=true;
          WorkbenchScriptNavigation.begin({accountId:'a',scriptId:'cover',stage:'cover'});
          const preview=document.querySelector('[data-native-preview="cover"]');
          return {retained,selected,preview:!!preview,locked:preview?.inert,duplicateIds:preview?.querySelectorAll('[id]').length,before,after:preview?geometry(preview):null,active:document.querySelector('#stageNavigator .is-active')?.dataset.stage};
        }''')
        assert result['preview'] and result['locked'] and result['active']=='cover',result
        assert result['duplicateIds']==0 and result['retained'] and result['selected']=='true',result
        for before,after in zip(result['before'],result['after']):
            assert all(abs(a-b)<1 for a,b in zip(before,after)),result
        browser.close()

@pytest.mark.parametrize('engine',['chromium','webkit'])
def test_cover_switch_keeps_live_panel_and_toolbar_stable(engine):
    html=(ROOT/'static/index.html').read_text()
    cover=html[html.index('<section id="coverStage"'):html.index('<section id="publishStage"')]
    with sync_playwright() as pw:
        browser=getattr(pw,engine).launch()
        page=browser.new_page(viewport={'width':1440,'height':900})
        page.set_content('<main id="workspaceContent" class="workspace-content"><div class="workspace-script-actions"><button class="script-move-button" id="action">操作</button></div><section id="taskWorkspace">'+cover+'</section></main>')
        page.add_style_tag(path=str(ROOT/'ui-design-standard/apple-minimal.css'))
        page.add_style_tag(path=str(ROOT/'static/styles.css'))
        page.add_script_tag(path=str(ROOT/'static/script-navigation.js'))
        # Let initial stylesheet transitions settle before measuring navigation.
        page.wait_for_timeout(250)
        result=page.evaluate('''()=>{
          const panel=document.querySelector('#coverStage');panel.hidden=false;
          window.WorkbenchScriptContext=()=>({accountId:'a',scriptId:'A',stage:'cover'});
          const read=()=>['#coverRatioButton','#coverTitleGenerateButton','#coverGenerateButton','#action'].map(s=>{
            const n=document.querySelector(s),b=n.getBoundingClientRect(),c=getComputedStyle(n);
            return [b.x,b.y,b.width,b.height,c.opacity,c.backgroundColor,c.color];});
          const before=read();WorkbenchScriptNavigation.begin({accountId:'a',scriptId:'B',stage:'cover'});
          document.querySelector('#action').disabled=true;
          const during=read(),locked=panel.inert&&document.querySelector('.workspace-script-actions').inert;
          const preview=!!document.querySelector('.script-stage-preview');
          document.querySelector('#action').disabled=false;WorkbenchScriptNavigation.finish();
          return {before,during,after:read(),locked,preview,unlocked:!panel.inert};
        }''')
        assert result['before']==result['during']==result['after'],result
        assert result['locked'] and result['unlocked'] and not result['preview'],result
        browser.close()

@pytest.mark.parametrize('engine',['chromium','webkit'])
def test_plugin_preview_releases_retained_cover_before_measuring(engine):
    host=(ROOT/'static/plugin-host.js').read_text()
    prepare=host[host.index('  async function prepareScriptContext('):host.index('  function showStage(')]
    with sync_playwright() as pw:
        browser=getattr(pw,engine).launch()
        page=browser.new_page(viewport={'width':1440,'height':900})
        page.set_content('''<main id="workspaceContent" class="workspace-content"><nav id="stageNavigator"><button data-stage="cover">封面</button><button id="pluginButton">AI 视频工作流</button></nav><section id="taskWorkspace" style="display:grid;height:600px"><section id="coverStage" class="workflow-stage cover-stage">封面</section><section id="pluginPanel" class="pm-stage-host" data-script-preview="true" hidden>视频</section></section></main>''')
        page.add_style_tag(path=str(ROOT/'static/styles.css'))
        page.add_script_tag(path=str(ROOT/'static/script-navigation.js'))
        page.add_script_tag(content=prepare)
        result=page.evaluate('''async()=>{
          window.context={accountId:'a',scriptId:'cover',stage:'cover'};
          window.WorkbenchScriptContext=()=>context;
          window.stageSelections=new Map([['video','heygen']]);window.stageSelectionKey=c=>c.scriptId;window.isAvailable=()=>true;
          const panel=document.querySelector('#pluginPanel'),button=document.querySelector('#pluginButton'),cover=document.querySelector('#coverStage');
          const visible=()=>[cover,panel].filter(n=>n.getBoundingClientRect().height>0).map(n=>n.id);
          const measurements=[];
          window.stages=new Map([['heygen',{pluginId:'heygen',panel,button,previewContext(){measurements.push({visible:visible(),height:panel.getBoundingClientRect().height,top:panel.getBoundingClientRect().top});},prepareContext:async()=>{},hide(){}}]]);
          for(let i=0;i<3;i++){
            WorkbenchScriptNavigation.begin({accountId:'a',scriptId:'video',stage:'cover'});
            await prepareScriptContext({accountId:'a',scriptId:'video',stage:'cover'});
            context.scriptId='video';cover.hidden=true;WorkbenchScriptNavigation.finish();
            measurements.push({visible:visible(),height:panel.getBoundingClientRect().height,top:panel.getBoundingClientRect().top});
            WorkbenchScriptNavigation.begin({accountId:'a',scriptId:'cover',stage:'cover'});
            await prepareScriptContext({accountId:'a',scriptId:'cover',stage:'cover'});
            context.scriptId='cover';cover.hidden=false;WorkbenchScriptNavigation.finish();
          }
          return {measurements,final:visible(),locked:cover.inert};
        }''')
        assert all(m['visible']==['pluginPanel'] for m in result['measurements']),result
        assert all(m['height']==result['measurements'][0]['height'] and m['top']==result['measurements'][0]['top'] for m in result['measurements']),result
        assert result['final']==['coverStage'] and not result['locked'],result
        browser.close()
