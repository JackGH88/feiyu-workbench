"""Module title geometry using the real page, stylesheet order and navigation."""
from pathlib import Path
import re
from playwright.sync_api import sync_playwright
R=Path(__file__).resolve().parents[1]
html=(R/'static/index.html').read_text()
css=re.findall(r'<link rel="stylesheet" href="([^?]+)',html)
html=re.sub(r'<script\b[^>]*>.*?</script>','',html,flags=re.S)
modules={'today':'.home-header-copy','radar':'#radarContent .radar-header-copy','monitor':'.monitor-header-copy','review':'.review-header-copy','settings':'.project-settings-head','topics':'#topicForm .radar-header-copy','split':'#breakdownIntro','create':'#downloadForm .radar-header-copy','scripts':'.workspace-header-copy'}
roots={'today':'homeContent','radar':'radarContent','monitor':'monitorContent','review':'reviewContent','settings':'settingsContent','topics':'topicsContent','split':'breakdownContent','create':'workspaceContent','scripts':'workspaceContent'}
def test_module_heading_geometry():
    with sync_playwright() as p:
        for engine in (p.chromium,p.webkit):
            b=engine.launch(); page=b.new_page(); page.route('**/*',lambda r:r.abort());page.set_content(html)
            for f in css:page.add_style_tag(content=(R/f.lstrip('/')).read_text())
            page.evaluate('document.body.classList.remove("is-app-loading");document.getElementById("workspaceGate").hidden=true;document.querySelector(".tool-layout").hidden=false')
            page.add_script_tag(content=(R/'static/workspace-navigation.js').read_text())
            page.evaluate('window.fetch=async()=>({ok:true,json:async()=>({items:[],summary:{},job:{status:"idle"}})})')
            for w in (1440,900,650,600):
                page.set_viewport_size({'width':w,'height':1000})
                for m,s in modules.items():
                    page.evaluate('(m)=>selectWorkspaceModule(m)',m)
                    page.evaluate('(m)=>{document.getElementById("workspaceStageHeader").hidden=m!=="scripts";document.getElementById("downloadForm").hidden=m!=="create"}',m)
                    data=page.locator(s).first.evaluate('''(e)=>{let t=e.querySelector('h2'),p=e.querySelector(':scope > p') || e.querySelector('.review-subtitle');return [t,p].map(n=>{let r=n.getBoundingClientRect(),s=getComputedStyle(n);return {x:r.x,y:r.y,font:s.fontSize,line:s.lineHeight,margin:s.margin}})}''')
                    root=page.locator('.breakdown-main' if m == 'split' else '#'+roots[m]).bounding_box()
                    # Shared page headers keep 20px horizontal alignment at every width;
                    # only the vertical inset becomes 14px on narrow screens.
                    inset_x, inset_y = 20, (14 if w <= 640 else 18)
                    assert data[0] == {'x':root['x']+inset_x,'y':root['y']+inset_y,'font':'20px','line':'28px','margin':'0px'}, (engine.name,w,m,data)
                    assert data[1] == {'x':data[0]['x'],'y':data[0]['y']+34,'font':'13px','line':'normal','margin':'6px 0px 0px'}, (engine.name,w,m,data)
            b.close()
