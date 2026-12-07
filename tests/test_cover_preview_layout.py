"""Cover states share fixed geometry and retain loaded images across navigation."""
from pathlib import Path
import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
@pytest.mark.parametrize('width,height', [(1440, 900), (1920, 1080), (680, 700), (390, 500)])
def test_cover_geometry_and_switching(engine, width, height):
    html = (ROOT / 'static/index.html').read_text()
    cover = html[html.index('<section id="coverStage"'):html.index('<section id="publishStage"')]
    app = (ROOT / 'static/app.js').read_text()
    render = app[app.index('function renderCoverResults()'):app.index('function renderCoverTemplates()')]
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch()
        page = browser.new_page(viewport={'width': width, 'height': height})
        page.set_content('<main id="workspaceContent" class="workspace-content"><section id="taskWorkspace" style="height:600px">' + cover + '</section></main>')
        page.add_style_tag(path=str(ROOT / 'static/styles.css'))
        page.add_script_tag(content=render)
        result = page.evaluate('''() => {
          document.querySelector('#coverStage').hidden = false;
          window.coverResultList = document.querySelector('#coverResultList');
          window.coverResultsRegion = document.querySelector('#coverResultsRegion');
          window.coverGenerationItems = () => [];
          const url = n => 'data:image/svg+xml,' + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400"><text y="30">${n}</text></svg>`);
          const results = n => ['3:4','4:3'].map(aspect => ({aspect,status:'success',imageUrl:url(n)}));
          window.coverDemo = {pendingJobs:[],results:results('A'),selectedResult:'',generatedReference:''};
          const geometry = () => [...coverResultList.children].map(n => {const r=n.getBoundingClientRect();return {w:r.width,h:r.height,x:r.x,right:r.right}});
          renderCoverResults(); const first = coverResultList.querySelector('img'); const ready = geometry();
          coverDemo.results = results('B'); renderCoverResults();
          coverDemo.results = results('A'); renderCoverResults(); const retained = first === coverResultList.querySelector('img');
          coverDemo.results = ['3:4','4:3'].map(aspect => ({aspect,status:'error',message:'创作服务暂时不可用，请稍后重试。'}));
          renderCoverResults(); const failed = geometry();
          coverDemo.pendingJobs = [{aspect:'3:4'},{aspect:'4:3'}];renderCoverResults();const pending=geometry();
          return {ready,failed,pending,retained,reference:document.querySelector('.cover-upload-area').getBoundingClientRect().width,list:coverResultList.getBoundingClientRect().right};
        }''')
        for state in ['ready', 'failed', 'pending']:
            a, b = result[state]
            assert abs(a['h'] - b['h']) < 1, result
            assert abs(a['w'] / a['h'] - 3/4) < .01, result
            assert abs(b['w'] / b['h'] - 4/3) < .01, result
            assert b['right'] <= result['list'] + 1, result
            assert all(abs(card['h'] - result['ready'][i]['h']) < 1 for i, card in enumerate(result[state])), result
        if width > 900:
            assert abs(result['ready'][0]['w'] - result['reference']) < 1, result
        assert result['retained'], result
        browser.close()
