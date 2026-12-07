"""Real monitor layout and scroll loading with isolated API responses."""
import re
from pathlib import Path
import pytest
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_monitor_scroll_and_settings(engine):
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch()
        page = browser.new_page(viewport={'width': 1440, 'height': 900})
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        markup = (ROOT/'static/index.html').read_text()
        styles = re.findall(r'<link rel="stylesheet" href="([^?]+)', markup)
        markup = re.sub(r'<script\b[^>]*>.*?</script>', '', markup, flags=re.S)
        page.route('**/*', lambda route: route.abort())
        page.set_content(markup)
        for style in styles:
            page.add_style_tag(content=(ROOT/style.lstrip('/')).read_text())
        page.evaluate('''() => {
          document.body.classList.remove('is-app-loading');
          document.getElementById('workspaceGate').hidden=true;
          const layout=document.querySelector('.tool-layout');
          layout.hidden=false; layout.inert=false; layout.dataset.workspaceModule='monitor';
          for(const id of ['scriptSidebar','workspaceContent','homeContent','topicRecommendationsContent','radarContent']) {
            const n=document.getElementById(id); if(n)n.hidden=true;
          }
          document.getElementById('monitorContent').hidden=false;
          window.readJson=response=>response.json();
          window.fetch=async url=>{
            const u=new URL(url,'https://fixture.test');
            let data={};
            if(u.pathname.endsWith('/overview')) data={health:{key:'ok'},settings:{},usage:{}};
            if(u.pathname.endsWith('/works')) data={items:[],total:0,page:1,pageCount:1};
            if(u.pathname.endsWith('/bloggers')) {
              const page=Number(u.searchParams.get('page')), size=Number(u.searchParams.get('pageSize'));
              data={items:Array.from({length:45},(_,i)=>({id:'b'+i,name:'测试博主'+i,enabled:true,intervalMinutes:360})).slice((page-1)*size,page*size),total:45,page,pageCount:3,priorityCount:0};
            }
            return {ok:true,json:async()=>data};
          };
        }''')
        page.add_script_tag(content=(ROOT/'static/monitor.js').read_text())
        page.evaluate("monitorModule.onAccountChange('test')")
        rows = page.locator('#monitorBloggerList .monitor-blogger')
        expect(rows).to_have_count(20)
        expect(page.locator('#monitorBloggerPager')).to_have_count(0)
        settings = rows.first.locator('.monitor-blogger-settings')
        expect(settings).to_have_css('opacity', '0')
        rows.first.hover()
        expect(settings).to_have_css('opacity', '1')
        page.mouse.move(0, 0)
        settings.focus()
        expect(settings).to_have_css('opacity', '1')
        settings.click()
        expect(page.locator('#monitorBloggerModal')).to_be_visible()
        page.locator('#monitorBloggerCancelButton').click()
        listing = page.locator('#monitorBloggerList')
        for count in [40, 45]:
            listing.evaluate('e=>{e.scrollTop=e.scrollHeight}')
            expect(rows).to_have_count(count)
        previous = listing.evaluate('e=>e.scrollTop')
        page.evaluate("window.dispatchEvent(new Event('subscription-refreshed'))")
        expect(rows).to_have_count(45)
        page.wait_for_timeout(100)
        assert listing.evaluate('e=>e.scrollTop') == previous
        for width, height in [(1440, 650), (768, 900), (390, 700)]:
            page.set_viewport_size({'width': width, 'height': height})
            assert listing.evaluate('e=>e.scrollHeight>e.clientHeight && getComputedStyle(e).overflowY==="auto"')
        assert errors == []
        browser.close()
