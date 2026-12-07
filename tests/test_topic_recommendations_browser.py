"""Offline DOM regression for recommendation ownership and reviewable actions."""
import re
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def test_recommendation_account_isolation_and_actions():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1100})
        page.route('**/*', lambda route: route.abort())
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        index = (ROOT / 'static/index.html').read_text()
        monitor_form = index[index.index('<div id="monitorTopicModal"'):index.index('<div id="radarKeywordModal"')]
        page.set_content('<section id="topicRecommendationsContent"></section>' + monitor_form)
        for path in ('ui-design-standard/apple-minimal.css', 'static/styles.css', 'static/topic-recommendations.css'):
            page.add_style_tag(content=(ROOT / path).read_text())
        page.evaluate('''() => {
          window.topicsState = {accountId:'B',stale:false}; window.topicsModule = {onAccountChange:id=>{if(id!==topicsState.accountId) topicsState.accountId=id;},invalidate:()=>{topicsState.stale=true;}};
          window.requests = []; window.pendingA = []; window.dismissedKeys = new Set();
          window.fetch = (url, opts = {}) => {
            requests.push({url, opts}); const u = new URL(url, 'http://offline');
            const account = u.searchParams.get('accountId');
            const itemKey = 'key/' + account;
            if (u.pathname.endsWith('/dismiss')) dismissedKeys.add(itemKey);
            if (u.pathname.endsWith('/restore')) dismissedKeys.delete(itemKey);
            const item = {key:itemKey,dismissed:dismissedKeys.has(itemKey),isNewRecommendation:true, title:'原始作品标题',generatedTitle:account+' 的原创选题',section:'today',category:'hot',hook:{name:'反差开场',content:'先展示结果'},reason:'来自真实采集',evidence:'作品明确演示了工具操作',reviewEvidence:'历史教程收藏表现较好',accountSnapshot:{id:account,profile:{businessPositioning:'独立创作者工具实操',targetAudience:'独立创作者'}},angle:'实际演示',sourceWork:{id:'work1',sources:['monitor','radar'],transcript:'<script>不执行</script>原始口播内容',title:'原始作品标题',shareUrl:'https://example.test/video',metrics:{likes:10},snapshots:[{at:'2026-10-19T10:00:00Z',metrics:{likes:10}}]}};
            let data = {items:[item,{...item,key:'more/'+account,dismissed:false,section:'more',generatedTitle:'不应显示的改写标题'},{...item,key:'adopted',dismissed:false,topicId:'topic-1',generatedTitle:'已采纳选题'}],history:[{key:'legacy',title:'旧推荐',section:'more'},{...item}],summary:{positioning:'AI 实操'},job:{status:'idle'}};
            if (u.pathname.endsWith('/feed')) data = {items:[item.sourceWork],page:1,pages:1,total:1};
            if (u.pathname.includes('/works/')) data = item.sourceWork;
            if (u.pathname.endsWith('/evidence')) data = {item};
            if (u.pathname.endsWith('/settings')) data = {aiEnabled:true,aiDailyTime:'10:30',sources:{monitor:true,radar:false}};
            const response = {ok:true,json:async()=>data};
            if (account==='A' && !opts.method) return new Promise(resolve=>pendingA.push(()=>resolve(response)));
            return Promise.resolve(response);
          };
          window.breakdownCalls = []; window.breakdownModule = {start:(...args)=>breakdownCalls.push(args)};
        }''')
        page.add_script_tag(content=(ROOT / 'static/topic-recommendations.js').read_text())
        page.evaluate("topicRecommendationsModule.onAccountChange('A')")
        page.evaluate("topicRecommendationsModule.onAccountChange('B')")
        page.get_by_role('heading', name='B 的原创选题').wait_for()
        page.evaluate('pendingA.forEach(resolve=>resolve())')
        assert page.get_by_role('heading', name='A 的原创选题').count() == 0
        assert page.evaluate('requests.every(r=>!r.opts.method)')
        assert page.locator('.tr-hook').count() == 0
        assert page.get_by_role('heading', name='今天拍什么').count() == 1
        assert page.locator('.tr-more-row h3').inner_text() == '原始作品标题'
        assert '不应显示的改写标题' not in page.locator('.tr-more').inner_text()
        assert not page.locator('.tr-basis').evaluate('(e)=>e.open')
        assert page.locator('.tr-kind small').inner_text() == '新推荐'
        assert '对标更新 · 关键词采集' in page.locator('.monitor-work-meta').inner_text()
        assert page.locator('[data-tr-action="evidence"]').count() == 0
        assert not page.evaluate("requests.some(r=>r.url.includes('/evidence'))")
        page.locator('.tr-more [data-tr-action="topic"]').click()
        assert page.locator('#trTitle').input_value() == '原始作品标题'
        assert page.locator('#trTopicModal select').count() == 0
        assert page.locator('#trTopicModal .home-field-row').count() == 1
        assert page.locator('#trTopicModal .modal-actions button').all_text_contents() == ['取消', '确认加入']
        assert page.locator('#trOutline').input_value() == '实际演示'
        # Compare the rendered shared form on desktop and narrow windows.
        for width in (1440, 600):
            page.set_viewport_size({'width': width, 'height': 1100})
            assert page.evaluate('''() => {
              const source = document.getElementById('monitorTopicModal'); source.hidden = false;
              const target = document.getElementById('trTopicModal');
              const selectors = ['.modal-card', '.modal-content', '.home-field-label', '.home-field-row', '.am-textarea', '.modal-actions'];
              const properties = ['width', 'fontSize', 'lineHeight', 'gap', 'padding', 'minHeight', 'gridTemplateColumns'];
              const same = selectors.every(selector => {
                const a = getComputedStyle(source.querySelector(selector));
                const b = getComputedStyle(target.querySelector(selector));
                return properties.every(property => a[property] === b[property]);
              });
              source.hidden = true; return same;
            }''')
        page.set_viewport_size({'width': 1440, 'height': 1100})
        page.get_by_role('button', name='计划安排', exact=True).click()
        page.keyboard.press('Escape')
        assert page.locator('#trTopicModal').is_visible()
        assert page.locator('#trWeekButton').get_attribute('aria-expanded') == 'false'
        page.get_by_role('button', name='取消', exact=True).click()
        # Seed a historical dismissal to verify restore without the removed evidence dialog.
        page.evaluate("dismissedKeys.add('key/B'); topicRecommendationsModule.onAccountChange('B')")
        page.wait_for_function("document.querySelector('.tr-today-card')===null")
        page.get_by_role('button', name='推荐历史', exact=True).click()
        assert page.locator('.tr-modal h3', has_text='B 的原创选题').count() == 1
        assert page.locator('[data-tr-action="evidence"]').count() == 0
        assert '旧推荐' in page.locator('.tr-modal').inner_text()
        assert '已采纳选题' in page.locator('.tr-modal').inner_text()
        assert '已加入选题库' in page.locator('.tr-modal').inner_text()
        assert '暂不考虑' in page.locator('.tr-modal').inner_text()
        page.get_by_role('button', name='恢复推荐', exact=True).click()
        page.get_by_role('heading', name='B 的原创选题').wait_for()
        page.locator('[data-tr-action="topic"]').first.click()
        page.locator('#trTitle').fill('编辑后的选题')
        page.get_by_role('button', name='计划安排', exact=True).click()
        page.get_by_role('menuitemradio', name='下周选题', exact=True).click()
        page.get_by_role('button', name='选题分类', exact=True).click()
        page.get_by_role('menuitemradio', name='系列', exact=True).click()
        page.get_by_role('button', name='确认加入').click()
        page.wait_for_function("requests.some(r=>r.url.includes('/key%2FB/topic'))")
        body = page.evaluate("JSON.parse(requests.find(r=>r.url.includes('/key%2FB/topic')).opts.body)")
        assert body['accountId'] == 'B' and body['title'] == '编辑后的选题' and body['weekPlan'] == 'next'
        assert body['category'] == 'series' and body['outline'] == '实际演示'
        assert page.evaluate('topicsState.stale'), 'Successful adoption must invalidate the same-account planner cache'
        page.locator('[data-tr-action="breakdown"]').first.click()
        assert page.evaluate('breakdownCalls[0]') == ['https://example.test/video', '原始作品标题']
        page.locator('[data-tr-action="settings"]').click()
        page.locator('#trAi').wait_for()
        page.locator('#trAi').uncheck()
        page.get_by_role('button', name='保存设置').click()
        page.wait_for_function("requests.some(r=>r.opts.method==='PATCH')")
        settings = page.evaluate("JSON.parse(requests.find(r=>r.opts.method==='PATCH').opts.body)")
        assert settings == {'aiEnabled': False, 'aiDailyTime': '10:30', 'sources': {'radar': False, 'monitor': True}, 'accountId': 'B'}
        page.locator('[data-tr-action="work"]').first.click()
        page.get_by_role('heading',name='点赞增长曲线').wait_for()
        assert page.locator('.tr-chart').count() == 0
        assert '1 次有效快照' in page.locator('.tr-modal').inner_text()
        page.evaluate("topicRecommendationsModule.onAccountChange('C')")
        assert page.locator('.tr-modal').count() == 0
        page.get_by_role('heading', name='C 的原创选题').wait_for()
        assert not errors
        browser.close()


def test_recommendation_navigation_and_old_ai_removal():
    html = (ROOT / 'static/index.html').read_text()
    nav = re.findall(r'data-workspace-module="([^"]+)"', html)
    assert nav[nav.index('monitor') + 1] == 'topicRecommendations'
    assert 'id="topicRecommendationsContent"' in html
    for old in ('monitorAiHeading','radarAiHeading','monitorSettingsAiInput','radarAiEnabled'):
        assert f'id="{old}"' not in html


def test_three_cards_long_summary_and_responsive_layout():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width':1440,'height':1000})
        page.route('**/*', lambda route: route.abort())
        page.set_content('<section id="topicRecommendationsContent"></section>')
        for path in ('ui-design-standard/apple-minimal.css','static/styles.css','static/topic-recommendations.css'):
            page.add_style_tag(content=(ROOT/path).read_text())
        page.evaluate('''() => {
          const items = ['hot','continuation','evergreen'].map((category,i)=>({key:String(i),section:'today',category,
             generatedTitle:'让AI帮我完成一整天的内容工作，究竟哪些环节值得交给它？'.repeat(i===1?2:1),
             hook:{name:'先展示真实结果再提出反差问题'},reason:'基于已采集作品和当前账号定位',angle:'统一素材对照演示，并展示遇到的问题',
             sourceWork:{id:String(i),title:'原始标题',shareUrl:'https://example.test/video'},production:'录屏加口播'}));
          window.fetch=async(url)=>({ok:true,json:async()=>url.includes('/feed?')?{items:[],total:0,pages:1}:{items,summary:{positioning:'这是较长的账号定位说明'.repeat(80)},job:{status:'idle'}}});
        }''')
        page.add_script_tag(content=(ROOT/'static/topic-recommendations.js').read_text())
        page.evaluate("topicRecommendationsModule.onAccountChange('a')")
        page.locator('.tr-today-card').first.wait_for()
        assert page.locator('.tr-today-card').count()==3
        summary=page.locator('.tr-basis summary>strong').bounding_box()
        assert summary['height'] < 40
        cards=[page.locator('.tr-today-card').nth(i).bounding_box() for i in range(3)]
        assert cards[0]['x'] < cards[1]['x'] < cards[2]['x']
        assert max(c['y'] for c in cards)-min(c['y'] for c in cards)<2
        for width in (900,390):
            page.set_viewport_size({'width':width,'height':1000})
            cards=[page.locator('.tr-today-card').nth(i).bounding_box() for i in range(3)]
            assert cards[0]['y'] < cards[1]['y'] < cards[2]['y']
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        browser.close()


def test_subscription_notice_layout_and_refresh():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        page.set_content('<section id="topicRecommendationsContent"></section>')
        for path in ('ui-design-standard/apple-minimal.css', 'static/styles.css', 'static/topic-recommendations.css'):
            page.add_style_tag(content=(ROOT / path).read_text())
        page.evaluate('''() => {
          window.notice = '积分不足，请补充积分后再更新推荐。';
          window.requests = [];
          window.fetch = async (url, opts = {}) => {
            requests.push({url, opts});
            return {ok:true,json:async()=>url.includes('/feed?') ? {items:[],total:0,pages:1} :
              {items:[],job:{status:'failed',error:'积分不足，请先订阅套餐。'},notice:window.notice}};
          };
        }''')
        page.add_script_tag(content=(ROOT / 'static/topic-recommendations.js').read_text())
        page.evaluate("topicRecommendationsModule.onAccountChange('A')")
        page.wait_for_function("document.querySelector('#trMessage').textContent === window.notice")
        for width in (1440, 390):
            page.set_viewport_size({'width': width, 'height': 1000})
            bounds = page.locator('#trMessage').evaluate('''e => {
              const r=e.getBoundingClientRect(), h=e.closest('.tr-header').getBoundingClientRect();
              return {inside:r.left>=h.left && r.right<=h.right && r.top>=h.top && r.bottom<=h.bottom,
                      color:getComputedStyle(e).color};
            }''')
            assert bounds == {'inside': True, 'color': 'rgb(166, 58, 49)'}
            page.evaluate("window.notice='';window.dispatchEvent(new Event('subscription-refreshed'))")
            page.wait_for_function("document.querySelector('#trMessage').hidden")
            assert page.locator('#trMessage').evaluate('e=>e.getBoundingClientRect().height') == 0
            page.evaluate("window.notice='积分不足，请补充积分后再更新推荐。';window.dispatchEvent(new Event('subscription-refreshed'))")
            page.wait_for_function("!document.querySelector('#trMessage').hidden")
        page.evaluate("document.querySelector('#topicRecommendationsContent').hidden=true;window.count=requests.length;window.dispatchEvent(new Event('subscription-refreshed'))")
        assert page.evaluate('requests.length === count')
        page.evaluate("window.notice='';document.querySelector('#topicRecommendationsContent').hidden=false;window.dispatchEvent(new CustomEvent('workspace-module-change',{detail:{module:'topicRecommendations'}}))")
        page.wait_for_function("document.querySelector('#trMessage').hidden")
        assert page.evaluate('requests.every(r=>!r.opts.method)')
        browser.close()


def test_empty_guidance_and_navigation():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content('<section id="topicRecommendationsContent"></section><button id="radarAddKeywordButton"></button><button id="monitorAddBloggerButton"></button>')
        page.evaluate('''() => {
          window.calls=[]; window.selectWorkspaceModule=m=>calls.push(m);
          window.settingsModule={openPositioning:()=>calls.push('positioning')};
          document.querySelector('#radarAddKeywordButton').onclick=()=>calls.push('keyword');
          document.querySelector('#monitorAddBloggerButton').onclick=()=>calls.push('blogger');
          window.mode='new'; window.fetch=async url=>({ok:true,json:async()=>url.includes('/feed')?{items:[],total:0,page:1,pages:1}:{items:[],summary:{setup:{profileReady:mode!=='new',keywordCount:mode==='new'?0:1,bloggerCount:0,workCount:mode==='ready'?2:0}}}});
        }''')
        page.add_script_tag(content=(ROOT / 'static/topic-recommendations.js').read_text())
        page.evaluate("topicRecommendationsModule.onAccountChange('A')")
        page.locator('.tr-today [data-tr-action="guide-positioning"]').click()
        page.locator('.tr-today [data-tr-action="guide-radar"]').click()
        page.locator('.tr-today [data-tr-action="guide-monitor"]').click()
        assert page.evaluate('calls') == ['positioning', 'radar', 'keyword', 'monitor', 'blogger']
        page.locator('[data-tr-action="source"][data-key="monitor"]').click()
        assert page.locator('#trFeedRows [data-tr-action="guide-radar"]').count() == 0
        assert page.locator('#trFeedRows [data-tr-action="guide-monitor"]').count() == 1
        page.evaluate("mode='waiting';topicRecommendationsModule.refresh()")
        page.get_by_text('内容来源已添加，等待首批作品采集', exact=True).wait_for()
        assert page.locator('.tr-today [data-tr-action="guide-radar"]').count() == 0
        page.evaluate("mode='ready';topicRecommendationsModule.refresh()")
        page.get_by_text('内容已就绪，可以生成今日推荐', exact=True).wait_for()
        browser.close()


def test_update_feedback_subscription_and_request_error_survive_render():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content('<section id="topicRecommendationsContent"></section>')
        page.evaluate('''() => {
          window.plansOpened = 0; window.generateCalls = 0;
          window.accountModule = {openPlans: async () => { plansOpened++; }};
          window.view = {items:[],job:{status:'unconfirmed'},notice:'积分已用完，请订阅积分套餐',noticeCode:'insufficient_points',noticeAction:'subscribe'};
          window.fetch = async (url, opts={}) => {
            if (url.includes('/feed?')) return {ok:true,json:async()=>({items:[]})};
            if (opts.method === 'POST') {
              generateCalls++;
              return new Promise(resolve => { window.finishUpdate = resolve; });
            }
            return {ok:true,json:async()=>window.view};
          };
        }''')
        page.add_script_tag(content=(ROOT / 'static/topic-recommendations.js').read_text())
        page.evaluate("topicRecommendationsModule.onAccountChange('A')")
        page.get_by_role('button', name='订阅积分套餐', exact=True).click()
        assert page.evaluate('plansOpened') == 1
        page.get_by_role('button', name='更新推荐', exact=True).first.click()
        assert page.get_by_role('button', name='正在检查…', exact=True).is_disabled()
        assert page.evaluate('generateCalls') == 1
        page.evaluate("finishUpdate({ok:false,json:async()=>({detail:'网络连接失败，请重试'})})")
        page.wait_for_function("document.querySelector('#trMessage').textContent.includes('网络连接失败')")
        page.evaluate('topicRecommendationsModule.render()')
        assert page.locator('#trMessage').inner_text() == '网络连接失败，请重试'
        assert page.get_by_role('button', name='更新推荐', exact=True).first.is_enabled()
        page.evaluate("window.dispatchEvent(new Event('subscription-refreshed'))")
        page.wait_for_function("document.querySelector('#trMessage').textContent.includes('积分已用完')")
        assert page.evaluate('generateCalls') == 1
        page.get_by_role('button', name='更新推荐', exact=True).first.click()
        page.evaluate("finishUpdate({ok:true,json:async()=>({items:[],job:{status:'skipped'},notice:'输入未变化，已保留上次结果。',noticeCode:'',noticeAction:''})})")
        page.wait_for_function("document.querySelector('#trMessage').textContent.includes('输入未变化')")
        page.evaluate("view={items:[],job:{status:'idle'},notice:''};topicRecommendationsModule.onAccountChange('B')")
        page.wait_for_function("document.querySelector('#trMessage').hidden")
        browser.close()
