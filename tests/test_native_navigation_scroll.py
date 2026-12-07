"""Cached native panels and committed panels must start at the same scroll position."""
from pathlib import Path
import re
import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
@pytest.mark.parametrize('stage', ['edit', 'title', 'cover', 'publish'])
def test_scrolled_panel_return(engine, stage):
    panel_id = 'rewriteStage' if stage == 'edit' else stage + 'Stage'
    html = (ROOT/'static/index.html').read_text()
    start = html.index('<section id="' + panel_id + '"')
    depth = 0
    for match in re.finditer(r'<(/?)section\b[^>]*>', html[start:]):
        depth += -1 if match[1] else 1
        if depth == 0:
            panel_html = html[start:start+match.end()]
            break
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch()
        page = browser.new_page(viewport={'width':1280, 'height':900})
        page.set_content('<main id="workspaceContent" class="workspace-content"><nav id="stageNavigator"></nav><section id="taskWorkspace" style="height:400px">'+panel_html+'</section></main>')
        for css in ['ui-design-standard/apple-minimal.css', 'static/styles.css', 'static/page-headers.css']:
            page.add_style_tag(path=str(ROOT/css))
        page.add_script_tag(path=str(ROOT/'static/script-navigation.js'))
        result = page.evaluate('''({panelId,stage})=>{
          const panel=document.getElementById(panelId);panel.hidden=false;
          // Simulate a populated long editor/results form without writing user data.
          const content=document.createElement('div');content.style.cssText='height:1800px;flex:none';panel.append(content);
          window.context={accountId:'a',scriptId:'one',stage};window.WorkbenchScriptContext=()=>context;
          panel.scrollTop=180;const scrolled=panel.scrollTop;
          WorkbenchScriptNavigation.begin({accountId:'a',scriptId:'two',stage});
          WorkbenchScriptNavigation.finish();context.scriptId='two';
          panel.scrollTop=120;
          WorkbenchScriptNavigation.begin({accountId:'a',scriptId:'one',stage});
          const preview=document.querySelector('[data-native-preview]');
          const cached=preview.querySelector('h2,h3').getBoundingClientRect().top;
          context.scriptId='one';
          const status=document.querySelector('#publishAssetsStatus');if(status)status.dataset.state='';
          WorkbenchScriptNavigation.finish();
          const committed=panel.querySelector('h2,h3').getBoundingClientRect().top;
          return {scrolled,cached,committed,scroll:panel.scrollTop};
        }''', {'panelId':panel_id,'stage':stage})
        assert result['scrolled']>0, result
        assert abs(result['cached']-result['committed'])<1, result
        assert result['scroll']==0, result
        browser.close()
