"""Production collection markup + business JS, isolated API fixtures, Chromium/WebKit."""
import re
from pathlib import Path
import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]

MOCK = r"""() => {
  window.__requests=[]; window.__toasts=[]; window.__breakdowns=[]; window.__workLimit=null; window.__paginate=false;
  window.showToast=(...args)=>__toasts.push(args);
  window.confirm=()=>true;
  window.selectWorkspaceModule=module=>window.__selectedModule=module;
  window.breakdownModule={start:async(...args)=>__breakdowns.push(args)};
  const cover=(w,h)=>'data:image/svg+xml,'+encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}"><rect width="100%" height="100%" fill="#b7c4c0"/></svg>`);
  const keywords=[{id:'k1',text:'AI工具',enabled:true,workCount:12,dailyTime:'09:00',collection:{status:'success'},trend:{items:[]},suggestions:['AI效率']},{id:'k2',text:'短视频运营',enabled:true,workCount:12,dailyTime:'09:00',collection:{status:'success'},trend:{items:[]}}];
  const works=Array.from({length:24},(_,i)=>({id:'w'+i,title:i===0?'这是一个超长的视频标题，用于验证超过两行时必须截断并显示省略号，长标题不能撑高或挤出卡片边界，完整文案应保存在悬停提示中':'采集作品 '+i,kind:'video',coverSrc:i===22?'':i===23?'data:image/png;base64,broken':cover(i%3?1080:1440,i%3?1920:1080),durationSeconds:84,authorName:'示例作者',publishedAt:new Date().toISOString(),publishedText:'今天 09:00',authorFollowers:2180,metrics:{likes:[0,49,50,99,100,299,300,499,500,999,1000,null][i%12],comments:326},sources:i%2?['search']:['search','lowfans'],lowFans:i%2===0,keywords:[i<4?'AI工具':'短视频运营'],saved:false,shareUrl:'https://www.douyin.com/video/'+i}));
  window.__works=works;
  const overview=()=>({accountId:'acc-test',enabledKeywordCount:keywords.filter(k=>k.enabled).length,todayNewCount:24,lastSuccessText:'今天 09:30',health:{key:'ok'},usage:{chargedTotalPoints:'0',syncStatus:'ready'},keywords,groups:[],settings:{collectEnabled:true},trends:[{keyword:'AI工具',items:[{keyword:'AI智能体',score:99}],updatedText:'今天'}]});
  window.fetch=async(url,options={})=>{
    const u=new URL(url,'http://fixture.test'),body=options.body?JSON.parse(options.body):null;
    __requests.push({path:u.pathname,query:Object.fromEntries(u.searchParams),method:options.method||'GET',body});
    let data={};
    if(u.pathname.endsWith('/overview'))data=overview();
    else if(u.pathname==='/api/radar/works'){
      const minimum=Number(u.searchParams.get('minLikes')||0);
      const maximum=u.searchParams.has('maxLikes')?Number(u.searchParams.get('maxLikes')):null;
      const selected=(u.searchParams.get('keywordIds')||u.searchParams.get('keywordId')||'').split(',').filter(Boolean);
      let rows=works.filter(w=>(minimum===0&&maximum===null||w.metrics.likes!==null&&w.metrics.likes>=minimum&&(maximum===null||w.metrics.likes<=maximum))&&(u.searchParams.get('tab')!=='lowfans'||w.lowFans)&&(!selected.length||selected.some(id=>w.keywords.includes(keywords.find(k=>k.id===id)?.text)))&&(u.searchParams.get('filter')!=='saved'||w.saved));
      if(window.__workLimit!==null)rows=rows.slice(0,window.__workLimit);
      const offset=Number(u.searchParams.get('offset')||0),size=Number(u.searchParams.get('pageSize')||24);
      const items=window.__paginate?rows.slice(offset,offset+size):rows;
      data={items,total:rows.length,page:1,pageCount:1,nextOffset:offset+items.length,hasMore:window.__paginate&&offset+items.length<rows.length};
    } else if(u.pathname.endsWith('/saved')){works.find(w=>u.pathname.includes('/'+w.id+'/')).saved=body.saved;data={saved:body.saved};}
    else if(u.pathname.match(/\/works\/w\d+$/))data=works.find(w=>u.pathname.endsWith('/'+w.id));
    else if(u.pathname.match(/\/keywords\/k\d+$/)){
      const index=keywords.findIndex(k=>u.pathname.endsWith('/'+k.id));
      if(options.method==='DELETE')keywords.splice(index,1);else Object.assign(keywords[index],body);
      data={overview:overview()};
    } else if(u.pathname==='/api/radar/keywords'){keywords.push({id:'k3',text:body.text,enabled:true,collection:{},trend:{}});data={overview:overview()};}
    return {ok:true,json:async()=>data};
  };
}"""


def load_page(browser, before_load=None, wait_ready=True):
    page = browser.new_page(viewport={"width": 1440, "height": 1100})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    markup = (ROOT/'static/index.html').read_text()
    styles = re.findall(r'<link rel="stylesheet" href="([^?]+)', markup)
    markup = re.sub(r'<script\b[^>]*>.*?</script>', '', markup, flags=re.S)
    page.route('**/*', lambda route: route.abort())
    page.set_content(markup)
    for style in styles:
        page.add_style_tag(content=(ROOT/style.lstrip('/')).read_text())
    page.evaluate("""() => {
      document.body.classList.remove('is-app-loading');
      document.getElementById('workspaceGate').hidden=true;
      const layout=document.querySelector('.tool-layout');layout.hidden=false;layout.inert=false;layout.dataset.workspaceModule='radar';
      for(const id of ['scriptSidebar','workspaceContent','homeContent','topicRecommendationsContent','monitorContent']){const n=document.getElementById(id);if(n)n.hidden=true}
      document.getElementById('radarContent').hidden=false;
    }""")
    page.evaluate(MOCK)
    if before_load:
        page.evaluate(before_load)
    page.add_script_tag(content=(ROOT/'static/topic-entry-modal.js').read_text())
    page.add_script_tag(content=(ROOT/'static/radar.js').read_text())
    page.evaluate("radarModule.onAccountChange('acc-test')")
    if wait_ready:
        page.wait_for_function("document.querySelectorAll('.radar-work').length===24")
        page.wait_for_function("document.querySelectorAll('#radarWorkList .is-loading').length===0")
        page.wait_for_function("document.querySelector('#radarContent').getAttribute('aria-busy')!=='true'")
    return page, errors


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_collection_masonry_and_business_controls(engine):
    with sync_playwright() as p:
        browser = getattr(p, engine).launch()
        page, errors = load_page(browser)
        assert page.locator('#radarSyncButton').evaluate("e=>e.parentElement.className") == 'radar-head-actions'
        assert page.locator('#radarAddKeywordButton').evaluate("e=>e.closest('.radar-filter-row').querySelector('.radar-filter-label').textContent") == '关键词'
        for width in (1440, 1920, 2560, 650, 390):
            page.set_viewport_size({'width':width,'height':1100})
            page.wait_for_timeout(80)
            info = page.evaluate("""() => {
              const host=document.querySelector('#radarWorkList').getBoundingClientRect();
              const cards=[...document.querySelectorAll('.radar-work')], boxes=cards.map(c=>c.getBoundingClientRect());
              return {gap:host.right-Math.max(...boxes.map(b=>b.right)),overlap:boxes.some((a,i)=>boxes.some((b,j)=>j>i&&Math.min(a.right,b.right)-Math.max(a.left,b.left)>1&&Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>1)),overflow:document.documentElement.scrollWidth>innerWidth,titleHeight:document.querySelector('.radar-work-title').getBoundingClientRect().height,coverGap:[...document.querySelectorAll('.radar-thumb-image')].filter(img=>img.naturalWidth).some(img=>Math.abs(img.getBoundingClientRect().height-img.parentElement.getBoundingClientRect().height)>1)};
            }""")
            assert not info['overlap'], (width,info)
            assert abs(info['gap']) < 1, (width,info)
            assert not info['overflow'], (width,info)
            assert info['titleHeight'] <= 42
            assert not info['coverGap']
        page.set_viewport_size({'width':1440,'height':1100})
        page.wait_for_timeout(80)
        assert page.locator('.radar-thumb.is-placeholder').count() == 2
        assert page.locator('.radar-work').first.locator('.radar-tag-latest').count() == 1
        assert page.locator('.radar-work').first.locator('.radar-tag-lowfans').count() == 1
        card = page.locator('.radar-work').first
        before = card.bounding_box()['height']
        card.locator('.radar-thumb').hover()
        page.wait_for_timeout(180)
        assert card.locator('.radar-work-actions').evaluate('e=>getComputedStyle(e).opacity') == '1'
        assert abs(card.bounding_box()['height'] - before) < 1
        assert card.evaluate("e=>e.getBoundingClientRect().bottom-e.querySelector('.radar-work-metrics').getBoundingClientRect().bottom") < 1
        assert card.locator('.radar-work-actions').evaluate("e=>e.getBoundingClientRect().top-e.parentElement.getBoundingClientRect().top") == 8
        card.get_by_role('button',name='收藏',exact=True).click()
        page.wait_for_function("__requests.some(r=>r.path.endsWith('/saved')&&r.body.accountId==='acc-test')")
        card.locator('.radar-thumb').click()
        page.wait_for_function("!document.getElementById('radarDetailModal').hidden")
        assert page.locator('#radarDetailBody').inner_text()
        page.locator('#radarDetailCloseButton').click()
        card.locator('.radar-thumb').hover()
        card.get_by_role('button',name='加入选题',exact=True).click()
        assert page.locator('#radarTopicModal').is_visible()
        page.locator('#radarTopicConfirmButton').click()
        page.wait_for_function("__requests.some(r=>r.path.endsWith('/topic')&&r.body.accountId==='acc-test')")
        page.locator('#radarViewTabs [data-view="list"]').click()
        assert page.locator('#radarWorkList').evaluate("e=>e.classList.contains('is-list-view')")
        page.locator('#radarViewTabs [data-view="cover"]').click()
        page.locator('#radarKeywordFilters [data-keyword-id="k1"]').click()
        page.wait_for_function("document.querySelectorAll('.radar-work').length===4")
        page.wait_for_timeout(80)
        assert page.locator('#radarWorkList').evaluate("e=>Math.abs(e.getBoundingClientRect().right-Math.max(...[...e.children].map(c=>c.getBoundingClientRect().right)))<1")
        page.locator('#radarResetFiltersButton').click()
        page.locator('#radarManageKeywordsButton').click()
        assert page.locator('#radarManageKeywordsModal').is_visible()
        manager = page.locator('#radarManageKeywordsModal')
        manager.get_by_role('button',name='暂停',exact=True).first.click()
        page.wait_for_function("__requests.some(r=>r.method==='PATCH'&&r.body.enabled===false)")
        manager.get_by_role('button',name='取消订阅',exact=True).first.click()
        page.wait_for_function("__requests.some(r=>r.method==='DELETE')")
        manager.locator('[data-radar-panel-close]').click()
        page.locator('#radarTrendsButton').click()
        assert page.locator('#radarTrendsModal').is_visible()
        page.locator('#radarTrendsModal').get_by_role('button',name='订阅话题').click()
        assert page.locator('#radarTrendsModal').is_hidden()
        assert page.locator('#radarTrendSubscribeModal').is_visible()
        page.locator('#radarTrendSubscribeCancel').click()
        page.locator('#radarAddKeywordButton').click()
        assert page.locator('#radarKeywordModal [data-radar-picker="keywordKind"]').count() == 0
        assert page.locator('#radarKeywordModal #radarKeywordGroupInput').count() == 0
        page.locator('#radarKeywordInput').fill('新关键词')
        page.locator('#radarKeywordConfirmButton').click()
        page.wait_for_function("__requests.some(r=>r.path==='/api/radar/keywords'&&r.body.text==='新关键词'&&r.body.kind==='normal'&&r.body.group==='')")
        page.locator('#radarSyncButton').click()
        page.wait_for_function("__requests.some(r=>r.path==='/api/radar/collect')")
        page.locator('.radar-work').first.locator('.radar-thumb').hover()
        page.locator('.radar-work').first.get_by_role('button',name='拆解视频',exact=True).click()
        page.wait_for_function('__breakdowns.length===1')
        assert page.evaluate('__selectedModule') == 'split'
        assert not errors, errors
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_sparse_videos_keep_four_column_card_size(engine):
    with sync_playwright() as p:
        browser = getattr(p, engine).launch()
        page, errors = load_page(browser)
        for width in (1440, 1920, 2560, 650, 390):
            page.set_viewport_size({'width': width, 'height': 1100})
            page.evaluate('window.__workLimit=4')
            page.locator('#radarResetFiltersButton').click()
            page.wait_for_function("document.querySelectorAll('.radar-work').length===4")
            page.wait_for_timeout(80)
            baseline = page.locator('.radar-work').first.bounding_box()['width']
            for count in (1, 2, 3):
                page.evaluate('(count)=>window.__workLimit=count', count)
                page.locator('#radarResetFiltersButton').click()
                page.wait_for_function('(count)=>document.querySelectorAll(".radar-work").length===count', arg=count)
                page.wait_for_timeout(80)
                assert abs(page.locator('.radar-work').first.bounding_box()['width'] - baseline) < 1, (engine, width, count, baseline)
                assert page.locator('.radar-work').count() == count
                assert page.locator('#radarWorkList').evaluate('e=>e.getBoundingClientRect().bottom<=document.querySelector(".radar-list-foot").getBoundingClientRect().top')
                assert not page.evaluate('document.documentElement.scrollWidth>innerWidth')
                assert page.locator('.radar-work-title').first.evaluate('e=>getComputedStyle(e).webkitLineClamp') == '2'
                assert page.locator('.radar-thumb').first.evaluate('e=>getComputedStyle(e).borderRadius') == '14px'
        page.evaluate('window.__workLimit=0')
        page.locator('#radarResetFiltersButton').click()
        page.wait_for_function("document.querySelectorAll('.radar-work').length===0")
        assert page.locator('#radarWorkList').evaluate('e=>e.offsetHeight') == 0
        assert page.locator('#radarFeedMessage').is_visible()
        assert not errors, errors
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_likes_filter_combines_resets_and_wraps_without_overflow(engine):
    with sync_playwright() as p:
        browser = getattr(p, engine).launch()
        page, errors = load_page(browser)
        likes = page.locator('#radarLikesTabs')
        assert likes.get_by_role('button').all_text_contents() == ['不限', '0–49', '50–99', '100–299', '300–499', '500–999', '1千及以上']
        assert likes.get_by_role('button', name='不限', exact=True).get_attribute('aria-pressed') == 'true'
        assert page.locator('.radar-filter-label').all_text_contents() == ['类型', '时间', '点赞数', '状态', '关键词']
        for label, minimum, maximum, count in [('0–49', 0, 49, 4), ('50–99', 50, 99, 4), ('100–299', 100, 299, 4), ('300–499', 300, 499, 4), ('500–999', 500, 999, 4), ('1千及以上', 1000, None, 2)]:
            likes.get_by_role('button', name=label, exact=True).click()
            page.wait_for_function('(count)=>document.querySelectorAll(".radar-work").length===count', arg=count)
            assert page.locator('#radarWorkCount').inner_text() == f'共 {count} 条'
            query = page.evaluate("__requests.filter(r=>r.path==='/api/radar/works').at(-1).query")
            assert query['minLikes'] == str(minimum) and query['page'] == '1'
            assert query.get('maxLikes') == (None if maximum is None else str(maximum))
        page.locator('#radarKeywordFilters').get_by_role('button', name='短视频运营', exact=True).click()
        page.locator('#radarTabs').get_by_role('tab', name='低粉爆款', exact=True).click()
        page.wait_for_function("__requests.filter(r=>r.path==='/api/radar/works').at(-1).query.tab==='lowfans'")
        query = page.evaluate("__requests.filter(r=>r.path==='/api/radar/works').at(-1).query")
        assert query['minLikes'] == '1000' and query['keywordIds'] == 'k2'
        before = page.evaluate('__requests.length')
        page.locator('#radarViewTabs').get_by_role('button', name='列表', exact=True).click()
        assert page.evaluate('__requests.length') == before
        assert likes.get_by_role('button', name='1千及以上', exact=True).get_attribute('aria-pressed') == 'true'
        page.locator('#radarViewTabs').get_by_role('button', name='封面', exact=True).click()
        for width in (1920, 1440, 650, 390, 320):
            page.set_viewport_size({'width': width, 'height': 1100})
            page.wait_for_timeout(50)
            assert not page.evaluate('document.documentElement.scrollWidth>innerWidth'), (engine, width)
            assert likes.get_by_role('button').evaluate_all('buttons=>buttons.every(b=>b.getBoundingClientRect().right<=innerWidth)')
        page.locator('#radarResetFiltersButton').click()
        page.wait_for_function("document.querySelectorAll('.radar-work').length===24")
        assert likes.get_by_role('button', name='不限', exact=True).get_attribute('aria-pressed') == 'true'
        assert page.locator('#radarDayTabs').get_by_role('button', name='全部日期', exact=True).get_attribute('aria-pressed') == 'true'
        likes.get_by_role('button', name='500–999', exact=True).click()
        page.wait_for_function("document.querySelectorAll('.radar-work').length===4")
        page.evaluate("radarModule.onAccountChange('acc-other')")
        page.wait_for_function("document.querySelector('#radarContent').getAttribute('aria-busy')==='false' && document.querySelectorAll('.radar-work').length===24")
        assert likes.get_by_role('button', name='不限', exact=True).get_attribute('aria-pressed') == 'true'
        assert not errors, errors
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_keyword_multi_selection_toggle_keyboard_and_combination(engine):
    with sync_playwright() as p:
        browser = getattr(p, engine).launch()
        page, errors = load_page(browser)
        chips = page.locator('#radarKeywordFilters')
        first = chips.get_by_role('button', name='AI工具', exact=True)
        second = chips.get_by_role('button', name='短视频运营', exact=True)
        all_button = chips.get_by_role('button', name='全部', exact=True)
        first.click()
        page.wait_for_function("document.querySelectorAll('.radar-work').length===4")
        second.click()
        page.wait_for_function("document.querySelectorAll('.radar-work').length===24")
        assert first.get_attribute('aria-pressed') == 'true'
        assert second.get_attribute('aria-pressed') == 'true'
        assert all_button.get_attribute('aria-pressed') == 'false'
        assert page.evaluate("__requests.filter(r=>r.path==='/api/radar/works').at(-1).query.keywordIds") == 'k1,k2'
        assert page.locator('.radar-work').evaluate_all('cards=>new Set(cards.map(c=>c.dataset.workId)).size') == 24
        # Toggle with keyboard and preserve focus when buttons are rerendered.
        second.focus()
        second.press('Space')
        page.wait_for_function("document.querySelectorAll('.radar-work').length===4")
        assert second.evaluate('e=>e===document.activeElement')
        second.press('Space')
        page.wait_for_function("document.querySelectorAll('.radar-work').length===24")
        page.locator('#radarLikesTabs').get_by_role('button', name='100–299', exact=True).click()
        page.wait_for_function("document.querySelectorAll('.radar-work').length===4")
        page.locator('#radarViewTabs').get_by_role('button', name='列表', exact=True).click()
        assert first.get_attribute('aria-pressed') == second.get_attribute('aria-pressed') == 'true'
        query = page.evaluate("__requests.filter(r=>r.path==='/api/radar/works').at(-1).query")
        assert query['keywordIds'] == 'k1,k2' and query['maxLikes'] == '299' and query['page'] == '1'
        all_button.click()
        page.wait_for_function("!('keywordIds' in __requests.filter(r=>r.path==='/api/radar/works').at(-1).query)")
        assert all_button.get_attribute('aria-pressed') == 'true'
        page.locator('#radarResetFiltersButton').click()
        page.wait_for_function("document.querySelectorAll('.radar-work').length===24")
        assert not errors, errors
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_scroll_loading_appends_four_rows_and_exhausts_all_results(engine):
    setup = """() => {
      __paginate=true;
      const template=__works[1];
      __works.splice(0,__works.length,...Array.from({length:67},(_,i)=>({...template,id:'scroll-'+i,title:'滚动作品 '+i})));
    }"""
    with sync_playwright() as p:
        browser = getattr(p, engine).launch()
        page, errors = load_page(browser, before_load=setup, wait_ready=False)
        page.wait_for_function("document.querySelectorAll('.radar-work').length===20 && document.querySelector('#radarContent').getAttribute('aria-busy')==='false'")
        assert page.evaluate("__requests.find(r=>r.path==='/api/radar/works').query.pageSize") == '20'
        page.evaluate("window.__firstCard=document.querySelector('.radar-work')")
        footer = page.locator('#radarLoadMoreFooter')
        footer.scroll_into_view_if_needed()
        page.wait_for_function("document.querySelectorAll('.radar-work').length===40")
        assert page.evaluate("__firstCard===document.querySelector('.radar-work')")
        page.set_viewport_size({'width': 390, 'height': 1100})
        page.wait_for_timeout(100)
        footer.scroll_into_view_if_needed()
        page.wait_for_function("document.querySelectorAll('.radar-work').length===44")
        query = page.evaluate("__requests.filter(r=>r.path==='/api/radar/works').at(-1).query")
        assert query['offset'] == '40' and query['pageSize'] == '4'
        for count in (48, 52, 56, 60, 64, 67):
            footer.scroll_into_view_if_needed()
            page.wait_for_function('(count)=>document.querySelectorAll(".radar-work").length===count', arg=count)
        assert page.locator('.radar-work').evaluate_all('cards=>new Set(cards.map(c=>c.dataset.workId)).size') == 67
        assert page.locator('#radarLoadMoreButton').is_disabled()
        assert page.locator('#radarLoadMoreButton').inner_text() == '已全部加载'
        assert page.locator('#radarFeedTotal').inner_text() == '已加载 67 条 · 共 67 条'
        assert page.locator('#radarFeedPager').count() == 0
        assert footer.evaluate("e=>Math.abs((e.getBoundingClientRect().left+e.getBoundingClientRect().right)/2-(e.parentElement.getBoundingClientRect().left+e.parentElement.getBoundingClientRect().right)/2)<1")
        assert not errors, errors
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_scroll_loading_retries_without_losing_cards_or_leaking_stale_batches(engine):
    setup = """() => {
      __paginate=true;__appendAttempts=0;__failNext=true;__hold=false;
      const template=__works[1];
      __works.splice(0,__works.length,...Array.from({length:67},(_,i)=>({...template,id:'retry-'+i,title:'重试作品 '+i,keywords:['AI工具']})));
      const original=fetch;
      window.fetch=async(url,options)=>{
        if(url.includes('/api/radar/works?')&&Number(new URL(url,'http://test').searchParams.get('offset'))>0){
          __appendAttempts++;
          if(__failNext){__failNext=false;throw new Error('稍后重试')}
          if(__hold)await new Promise(resolve=>window.__release=resolve);
        }
        return original(url,options);
      };
    }"""
    with sync_playwright() as p:
        browser = getattr(p, engine).launch()
        page, errors = load_page(browser, before_load=setup, wait_ready=False)
        page.wait_for_function("document.querySelectorAll('.radar-work').length===20 && document.querySelector('#radarContent').getAttribute('aria-busy')==='false'")
        footer = page.locator('#radarLoadMoreFooter')
        footer.scroll_into_view_if_needed()
        page.wait_for_function("document.querySelector('#radarLoadMoreButton').textContent==='加载失败，点击重试'")
        page.wait_for_timeout(150)
        assert page.evaluate('__appendAttempts') == 1
        assert page.locator('.radar-work').count() == 20
        page.locator('#radarLoadMoreButton').click()
        page.wait_for_function("document.querySelectorAll('.radar-work').length===40")
        page.evaluate('window.__hold=true')
        footer.scroll_into_view_if_needed()
        page.wait_for_function('typeof __release==="function"')
        assert page.locator('#radarLoadMoreButton').is_disabled()
        page.locator('#radarLikesTabs').get_by_role('button', name='100–299', exact=True).click()
        page.wait_for_function("document.querySelectorAll('.radar-work').length===0")
        page.evaluate('__release()')
        page.wait_for_timeout(100)
        assert page.locator('.radar-work').count() == 0
        assert page.locator('#radarFeedTotal').inner_text() == '已加载 0 条 · 共 0 条'
        assert not errors, errors
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_initial_loading_does_not_flash_empty_results_and_keeps_existing_cards(engine):
    delay = """() => {
      const original=window.fetch;window.__release={};
      window.fetch=async (url, options)=>{
        const key=url.includes('/overview?')?'overview':url.includes('/works?')?'works':null;
        if(key)await new Promise(resolve=>window.__release[key]=resolve);
        return original(url,options);
      };
    }"""
    with sync_playwright() as p:
        browser = getattr(p, engine).launch()
        page, errors = load_page(browser, before_load=delay, wait_ready=False)
        assert page.locator('#radarContent').get_attribute('aria-busy') == 'true'
        assert page.locator('#radarLoadingState').is_visible()
        assert page.locator('#radarContent > .radar-header').evaluate("e=>getComputedStyle(e).visibility") == 'hidden'
        assert page.locator('#radarContent > .radar-directions').evaluate("e=>getComputedStyle(e).visibility") == 'hidden'
        assert page.locator('#radarContent .radar-directions').evaluate('e=>e.inert')
        assert not page.locator('#radarFeedMessage').is_visible()
        assert not page.locator('#radarWorkCount').is_visible()
        # Both initial requests must start together; overview alone cannot reveal empty works.
        page.wait_for_function('!!__release.overview && !!__release.works')
        page.evaluate('__release.overview()')
        page.wait_for_function("document.querySelectorAll('#radarKeywordFilters button').length===3")
        assert page.locator('#radarContent').get_attribute('aria-busy') == 'true'
        assert not page.locator('#radarFeedMessage').is_visible()
        page.evaluate('__release.works()')
        page.wait_for_function("document.querySelector('#radarContent').getAttribute('aria-busy')==='false'")
        assert page.locator('.radar-work').count() == 24
        assert not page.locator('#radarLoadingState').is_visible()
        assert not page.locator('#radarContent .radar-directions').evaluate('e=>e.inert')
        # Revalidation with unchanged data preserves image nodes and their decoded covers.
        page.evaluate("window.__firstCard=document.querySelector('.radar-work');window.__firstCover=__firstCard.querySelector('img');window.dispatchEvent(new Event('focus'))")
        page.wait_for_function("typeof __release.overview==='function'")
        page.evaluate('__release.overview()')
        page.wait_for_timeout(30)
        page.evaluate('__release.works()')
        page.wait_for_timeout(100)
        assert page.evaluate("__firstCard===document.querySelector('.radar-work') && __firstCover===document.querySelector('.radar-work img')")
        assert page.locator('#radarContent').get_attribute('aria-busy') == 'false'
        assert not errors, errors
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_initial_loading_failure_is_recoverable(engine):
    fail = """() => {
      const original=window.fetch;window.__failWorks=true;
      window.fetch=async(url,options)=>{
        if(window.__failWorks&&url.includes('/works?'))throw new Error('测试网络异常');
        return original(url,options);
      };
    }"""
    with sync_playwright() as p:
        browser = getattr(p, engine).launch()
        page, errors = load_page(browser, before_load=fail, wait_ready=False)
        page.wait_for_function("document.querySelector('#radarContent').getAttribute('aria-busy')==='false'")
        assert page.locator('#radarLoadingState').is_hidden()
        assert page.locator('#radarFeedMessage').inner_text() == '测试网络异常'
        page.evaluate("window.__failWorks=false;window.dispatchEvent(new CustomEvent('workspace-module-change',{detail:{module:'radar'}}))")
        page.wait_for_function("document.querySelector('#radarContent').getAttribute('aria-busy')==='false' && document.querySelectorAll('.radar-work').length===24")
        assert page.locator('#radarFeedMessage').is_hidden()
        assert not errors, errors
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_cached_cover_ratio_reserves_correct_height_before_pixels_load(engine):
    cached = """() => {
      const entries=Array.from({length:24},(_,i)=>['/api/radar/covers/'+(1000+i),{width:i%3?1080:1440,height:i%3?1920:1080}]);
      const stored=JSON.stringify(entries);
      Object.defineProperty(window,'sessionStorage',{configurable:true,value:{getItem:key=>key==='radar.coverDimensions.v1'?stored:null,setItem:()=>{}}});
      const original=window.fetch;
      window.fetch=async(url,options)=>{
        const response=await original(url,options);
        if(url.includes('/works?')){const json=response.json;response.json=async()=>{const data=await json();data.items=data.items.map((w,i)=>({...w,coverSrc:'/api/radar/covers/'+(1000+i)}));return data}}
        return response;
      };
    }"""
    with sync_playwright() as p:
        browser=getattr(p,engine).launch()
        page, errors=load_page(browser,before_load=cached)
        card=page.locator('.radar-work').first
        size=card.locator('.radar-thumb').bounding_box()
        assert abs(size['width']/size['height']-4/3) < .01
        assert not errors, errors
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
@pytest.mark.parametrize('prefix', ['radar', 'monitor'])
def test_topic_field_wheel_scrolls_modal_body(engine, prefix):
    with sync_playwright() as p:
        browser = getattr(p, engine).launch()
        page, errors = load_page(browser)
        page.add_script_tag(content=(ROOT/'static/overlay-scroll.js').read_text())
        page.set_viewport_size({'width': 1000, 'height': 650})
        page.evaluate(r"""prefix => {
          const modal = document.getElementById(prefix + 'TopicModal');
          modal.hidden = false;
          const field = document.getElementById(prefix + 'TopicOutlineInput');
          field.value = '长内容用于测试滚动\n'.repeat(70);
          window.topicEntryModal.resize(modal);
        }""", prefix)
        field = page.locator('#' + prefix + 'TopicOutlineInput')
        content = page.locator('#' + prefix + 'TopicModal .modal-content')
        field.focus()
        # WebKit reveals the caret asynchronously after focus. Let it settle
        # before positioning the scroll body for the wheel gesture.
        page.wait_for_timeout(200)
        content.evaluate('e => e.scrollTop = 300')
        page.wait_for_timeout(100)
        a, b = field.bounding_box(), content.bounding_box()
        page.mouse.move(a['x'] + 80, max(a['y'], b['y']) + 80)
        before = content.evaluate('e => e.scrollTop')
        page.mouse.wheel(0, 160)
        page.wait_for_function('([id, last]) => document.querySelector(id).scrollTop > last',
                               arg=['#' + prefix + 'TopicModal .modal-content', before])
        after = content.evaluate('e => e.scrollTop')
        assert after > before
        page.mouse.wheel(0, -120)
        page.wait_for_function('([id, last]) => document.querySelector(id).scrollTop < last',
                               arg=['#' + prefix + 'TopicModal .modal-content', after])
        assert field.evaluate('e => document.activeElement === e')
        assert content.evaluate('e => getComputedStyle(e).overscrollBehaviorY') == 'contain'
        assert not errors
        browser.close()
