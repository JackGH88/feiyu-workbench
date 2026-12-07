"""Offline subscription contract tests; no service requests or mutations."""
from pathlib import Path
from datetime import datetime, timezone
import pytest
import re
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]

@pytest.fixture
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.route('**/*', lambda route: route.abort())
        page.set_content('<div id="accountContent"></div><dialog id="subscriptionModal"></dialog>')
        page.evaluate('''() => {
          Object.defineProperty(window,'localStorage',{value:{getItem:()=>null,setItem:()=>{}}});
          window.pending=[]; window.events=[];
          window.addEventListener('creation-session-changed', e=>events.push(e.detail));
          window.fetch=(url,init)=>new Promise(resolve=>pending.push({url:String(url.url||url),init,resolve,done:false}));
          window.reply=(part,data,status=200)=>{
            const r=pending.find(r=>!r.done&&r.url.includes(part));
            if(!r) throw Error('Missing '+part); r.done=true;
            r.resolve({ok:status<400,status,json:async()=>data});
          };
          window.refresh=()=>window.dispatchEvent(new CustomEvent('workspace-module-change',{detail:{module:'account'}}));
        }''')
        page.add_script_tag(content=(ROOT/'static/subscription.js').read_text())
        yield page
        browser.close()

def reply(page, part, data, status=200):
    page.evaluate('a=>reply(...a)', [part,data,status])

def overview(owner='a', **extra):
    return dict(loggedIn=True,paymentOwner=owner,phone='138****0000',plans={'items':[]},points={'available':'12'}, **extra)

def ready(page):
    reply(page,'/session',overview())
    reply(page,'/overview',overview())
    reply(page,'/ledger',{'items':[]})

def test_authoritative_owner_and_stable_generation(page):
    ready(page)
    session=page.evaluate('accountModule.getSession()')
    assert session['owner']=='a' and session['loggedIn']
    assert page.evaluate('events.at(-1)')==session
    page.evaluate('refresh()')
    reply(page,'/overview',overview())
    reply(page,'/ledger',{'items':[]})
    assert page.evaluate('accountModule.getSession()')==session
    page.evaluate('accountModule.sessionInvalid()')
    assert page.evaluate('events.at(-1).loggedIn') is False
    assert page.evaluate('events.at(-1).generation')>session['generation']

def test_grant_waits_then_forces_new_overview(page):
    ready(page)
    page.evaluate("() => { refresh(); window.finished=false; accountModule.refreshBalanceAfterGrant('a').then(()=>finished=true); }")
    reply(page,'/overview',overview())
    assert not page.evaluate('finished')
    reply(page,'/ledger',{'items':[]})
    assert page.evaluate("pending.filter(r=>!r.done&&r.url.includes('/overview')).length")==1
    reply(page,'/overview',overview())
    reply(page,'/ledger',{'items':[]})
    assert page.evaluate('finished')

def test_stale_unowned_401_does_not_open_login(page):
    ready(page)
    page.evaluate("fetch('/old'); accountModule.sessionInvalid(); refresh()")
    reply(page,'/overview',overview('b'))
    reply(page,'/ledger',{'items':[]})
    reply(page,'/old',{},401)
    assert not page.locator('#subscriptionModal').evaluate('e=>e.open')
    assert page.evaluate('accountModule.getSession().owner')=='b'

def test_trial_balances_use_actual_grant_and_cycle_expiry(page):
    reply(page,'/session',overview())
    data=overview()
    data['points']={'available':'37','subscriptionAvailable':'7','trialAvailable':'30','cycles':[
        {'source':'trial_gift','granted':'125','available':'30','expiresAt':'2026-11-30T12:00:00Z'}]}
    reply(page,'/overview',data)
    summary=page.locator('.summary').inner_text()
    assert '订阅可用积分\n7' in summary
    assert '体验可用积分\n30' in summary
    assert '体验已发放\n125' in summary
    assert '体验到期时间\n2026.11.30 12:00' in summary
    assert '未订阅' in summary

def test_preserved_batches_show_independent_expiry_and_exclude_unavailable(page):
    page.clock.install(time=datetime(2026, 10, 31, 12, tzinfo=timezone.utc))
    reply(page, '/session', overview())
    data = overview()
    data['subscription'] = {'planName': '新套餐', 'currentPeriodEnd': '2026-11-30T12:00:00Z'}
    data['points'] = {'available': '1092.25', 'cycles': [
        {'id': 'new', 'source': 'subscription', 'status': 'active', 'planName': '新套餐', 'available': '1000', 'expiresAt': '2026-11-30T12:00:00Z'},
        {'id': 'old', 'source': 'subscription', 'status': 'active', 'planName': '旧套餐', 'available': '92.25', 'expiresAt': '2026-11-10T12:00:00Z'},
        {'id': 'refunding', 'status': 'refund_pending', 'planName': '退款套餐', 'available': '500', 'expiresAt': '2026-12-01T12:00:00Z'},
        {'id': 'expired', 'status': 'active', 'planName': '过期套餐', 'available': '200', 'expiresAt': '2026-10-01T12:00:00Z'},
    ]}
    reply(page, '/overview', data)
    assert '当前套餐到期时间' in page.locator('.summary').inner_text()
    batches = page.get_by_role('region', name='积分到期时间')
    text = batches.inner_text()
    assert text.index('旧套餐') < text.index('新套餐')
    assert '92.25' in text and '1000' in text
    assert '2026.11.10 12:00' in text and '2026.11.30 12:00' in text
    assert '退款套餐' not in text and '过期套餐' not in text
    for path in ('ui-design-standard/apple-minimal.css', 'static/subscription.css'):
        page.add_style_tag(content=(ROOT / path).read_text())
    for width in (390, 1280):
        page.set_viewport_size({'width': width, 'height': 1000})
        assert batches.evaluate('e => e.scrollWidth <= e.clientWidth + 1')

def test_purchase_prompts_preserve_points_and_require_confirmation(page):
    data = overview()
    data['plans'] = {'items': [{'planId': 'basic', 'name': '基础版', 'priceText': '99', 'points': '1000'}]}
    reply(page, '/session', data)
    reply(page, '/overview', data)
    reply(page, '/ledger', {'items': []})
    page.locator('[data-sub-action="open-plans"]').click()
    reply(page, '/overview', data)
    rules = page.locator('.plan-rules').inner_text()
    assert '未到期的剩余积分继续保留' in rules and '清零' not in rules
    page.locator('[data-sub-buy="basic"]').click()
    modal = page.locator('#subscriptionModal')
    assert '优先扣除即将到期的积分' in modal.inner_text()
    assert '清零' not in modal.inner_text()
    assert page.locator('#subPaySubmit').is_disabled()
    page.locator('#subPayAgree').check()
    assert page.locator('#subPaySubmit').is_enabled()

def test_late_local_session_cannot_replace_authoritative_owner(page):
    reply(page,'/overview',overview('b'))
    before=page.evaluate('accountModule.getSession()')
    reply(page,'/session',overview('a'))
    assert page.evaluate('accountModule.getSession()')==before
    assert before['owner']=='b'

def test_owner_arriving_after_local_session_emits_event(page):
    reply(page,'/session',{'loggedIn':True,'phone':'138****0000'})
    first=page.evaluate('accountModule.getSession()')
    assert first['owner']==''
    reply(page,'/overview',overview())
    assert page.evaluate('events.at(-1).owner')=='a'
    assert page.evaluate('events.at(-1).generation')>first['generation']

def test_grant_wait_aborts_after_identity_change(page):
    ready(page)
    page.evaluate("() => { refresh(); window.finished=null; accountModule.refreshBalanceAfterGrant('a').then(r=>finished=r); accountModule.sessionInvalid(); }")
    reply(page,'/overview',overview())
    assert page.evaluate('finished') is False
    assert not page.evaluate("pending.some(r=>!r.done&&r.url.includes('/overview'))")

def test_login_emits_before_request_finishes(page):
    ready(page)
    old=page.evaluate('accountModule.getSession().generation')
    page.evaluate('accountModule.openLogin()')
    page.locator('#subPhone').fill('13800000000')
    page.locator('#subCode').fill('123456')
    page.locator('#subAgree').check()
    page.locator('#subLogin').click()
    assert page.evaluate("pending.some(r=>!r.done&&r.url.endsWith('/login'))")
    assert page.evaluate('events.at(-1).generation')>old
    assert page.evaluate('events.at(-1).owner')==''
    assert page.evaluate('events.at(-1).loggedIn') is False

def test_logout_emits_before_request_finishes(page):
    ready(page)
    old=page.evaluate('accountModule.getSession().generation')
    page.evaluate("() => { const b=document.createElement('button'); b.dataset.subAction='logout'; document.body.append(b); b.click(); }")
    assert page.evaluate("pending.some(r=>!r.done&&r.url.endsWith('/logout'))")
    assert page.evaluate('events.at(-1).generation')>old
    assert page.evaluate('events.at(-1).loggedIn') is False

def test_server_grant_fallback_and_legacy_event(page):
    page.evaluate("window.refreshed=0; addEventListener('subscription-refreshed',()=>refreshed++)")
    data=overview(trialGift={'grant':{'amount':'80','expiresAt':'2026-12-01T10:00:00Z'}})
    reply(page,'/overview',data)
    assert '体验已发放\n80' in page.locator('.summary').inner_text()
    assert page.evaluate('refreshed')==1

def test_request_header_owner_rejects_current_generation_stale_401(page):
    ready(page)
    page.evaluate("() => { fetch(new Request('https://example.test/old',{headers:{'X-Payment-Owner':'old'}})); }")
    reply(page,'/old',{},401)
    assert not page.locator('#subscriptionModal').evaluate('e=>e.open')
    page.evaluate("() => { fetch('/current',{headers:{'X-Payment-Owner':'a'}}); }")
    reply(page,'/current',{},401)
    assert page.locator('#subscriptionModal').evaluate('e=>e.open')

def test_guide_snapshot_owner_guard_persists_refresh_and_clears_on_switch(page):
    ready(page)
    page.evaluate("accountModule.updateTrialGift({amount:'999',grant:{amount:'80',expiresAt:'2026-12-01T10:00:00Z'}},'a')")
    assert '体验已发放\n80' in page.locator('.summary').inner_text()
    page.evaluate("accountModule.updateTrialGift({grant:{amount:'999'}},'b'); refresh()")
    reply(page,'/overview',overview())
    reply(page,'/ledger',{'items':[]})
    assert '体验已发放\n80' in page.locator('.summary').inner_text()
    page.evaluate('refresh()')
    reply(page,'/overview',overview('b'))
    assert '体验已发放' not in page.locator('.summary').inner_text()

def test_generation_rejects_old_401_even_after_same_owner_relogin(page):
    ready(page)
    page.evaluate("() => { fetch('/old'); accountModule.sessionInvalid(); refresh(); }")
    reply(page,'/overview',overview())
    reply(page,'/ledger',{'items':[]})
    reply(page,'/old',{},401)
    assert not page.locator('#subscriptionModal').evaluate('e=>e.open')

def test_offer_amount_is_not_a_grant_and_actual_grant_takes_priority(page):
    ready(page)
    page.evaluate("accountModule.updateTrialGift({amount:'999',grant:null},'a')")
    assert '体验已发放' not in page.locator('.summary').inner_text()
    page.evaluate("accountModule.updateTrialGift({grant:{amount:'80'}},'a'); refresh()")
    data=overview()
    data['points']['cycles']=[{'source':'trial_gift','granted':'125','expiresAt':'2026-11-30T12:00:00Z'}]
    reply(page,'/overview',data)
    summary=page.locator('.summary').inner_text()
    assert '体验已发放\n80' in summary
    assert '体验已发放\n125' not in summary


def test_real_modules_startup_claim_refresh_and_today_selection():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={"width":1280,"height":1000})
            errors=[]
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('**/*', lambda route: route.abort())
            html=(ROOT/'static/index.html').read_text()
            page.set_content(re.sub(r'<script\b[^>]*>[\s\S]*?</script>', '', html))
            for css in ('ui-design-standard/apple-minimal.css','static/styles.css','static/subscription.css','static/home-dashboard.css','static/trial-gift.css'):
                page.add_style_tag(content=(ROOT/css).read_text())
            page.evaluate("""() => {
              document.body.classList.remove('is-app-loading');
              document.querySelector('.tool-layout').hidden=false;
              document.querySelector('.tool-layout').inert=false;
              document.querySelector('#workspaceGate').hidden=true;
              document.querySelector('#homeContent').hidden=false;
              Object.defineProperty(window,'localStorage',{value:{getItem:()=>null,setItem:()=>{}}});
              window.pending=[];
              window.fetch=(url,init)=>new Promise(resolve=>pending.push({url,init,resolve,done:false}));
              window.reply=(part,data,status=200)=>{
                const r=pending.find(r=>!r.done&&r.url.includes(part));
                if(!r) throw Error('Missing '+part); r.done=true;
                r.resolve({ok:status===200,status,json:async()=>data});
              };
            }""")
            for script in ('subscription.js','trial-gift.js'):
                page.add_script_tag(content=(ROOT/'static'/script).read_text())
            # Local startup identity is provisional: guide starts only when owner is known.
            reply(page,'/session',{'loggedIn':True,'phone':'138****0000'})
            assert not page.evaluate("pending.some(r=>r.url.endsWith('/trial-gift'))")
            reply(page,'/overview',overview())
            reply(page,'/ledger',{'items':[]})
            assert page.evaluate("pending.find(r=>r.url.endsWith('/trial-gift')).init.headers['X-Payment-Owner']")=='a'
            guide={'visible':True,'claimed':False,'amount':'125','validityMonths':1,
                   'qrCodeUrl':'/api/trial-gift/qrcodes/example.png','guideText':'添加微信','grant':None,'userId':'U-A'}
            reply(page,'/trial-gift',guide)
            assert page.locator('#trialGiftPanel').is_visible()
            page.locator('#trialGiftTodayTab').click()
            generation=page.evaluate('accountModule.getSession().generation')
            page.evaluate("dispatchEvent(new CustomEvent('workspace-module-change',{detail:{module:'account'}}))")
            reply(page,'/overview',overview())
            reply(page,'/ledger',{'items':[]})
            assert page.evaluate('accountModule.getSession().generation')==generation
            assert page.locator('#trialGiftTodayTab').get_attribute('aria-pressed')=='true'
            assert page.locator('#homeTodayFocus').is_visible()
            assert not page.locator('#trialGiftPanel').is_visible()
            assert page.evaluate("pending.filter(r=>r.url.endsWith('/trial-gift')).length")==1
            # The real trial module must initiate a fresh overview after detecting a grant.
            page.evaluate("dispatchEvent(new Event('focus'))")
            reply(page,'/trial-gift',{**guide,'visible':False,'claimed':True,
                  'grant':{'amount':'80','expiresAt':'2026-12-01T10:00:00Z'}})
            assert page.evaluate("pending.filter(r=>!r.done&&r.url.includes('/overview')).length")==1
            granted=overview()
            granted['points']={'available':'67','subscriptionAvailable':'7','trialAvailable':'60',
                'cycles':[{'source':'trial_gift','granted':'125','expiresAt':'2026-12-01T10:00:00Z'}]}
            reply(page,'/overview',granted)
            reply(page,'/ledger',{'items':[]})
            page.evaluate("""() => {
                document.querySelector('#accountContent').hidden=false;
                document.querySelector('#homeContent').hidden=true;
                document.querySelector('#workspaceContent').hidden=true;
                document.querySelector('#scriptSidebar').hidden=true;
                document.querySelector('.tool-layout').dataset.workspaceModule='account';
            }""")
            summary=page.locator('.summary')
            assert '体验可用积分\n60' in summary.inner_text()
            assert '体验已发放\n80' in summary.inner_text()
            assert '未订阅' in summary.inner_text()
            assert not page.locator('#trialGiftPanel').is_visible()
            for width in (1280,700,390):
                page.set_viewport_size({'width':width,'height':1000})
                assert summary.evaluate('e=>e.scrollWidth<=e.clientWidth+1'), f'summary overflow at {width}: {summary.evaluate("e=>({width:e.clientWidth,scroll:e.scrollWidth})")}'
                assert summary.evaluate("e=>[...e.querySelectorAll('dd')].every(d=>d.scrollWidth<=d.clientWidth+1)"), f'value overflow at {width}'
            assert errors==[]
        finally:
            browser.close()

def test_pending_login_cannot_be_superseded_by_old_account_overview(page):
    ready(page)
    page.evaluate("window.toasts=[]; window.showToast=message=>toasts.push(message)")
    page.evaluate('accountModule.openLogin()')
    page.locator('#subPhone').fill('13900000000')
    page.locator('#subCode').fill('123456')
    page.locator('#subAgree').check()
    page.locator('#subLogin').click()
    page.keyboard.press('Escape')
    page.evaluate('refresh()')
    # Before the fix this request accepts A and invalidates B's pending login.
    if page.evaluate("pending.some(r=>!r.done&&r.url.includes('/overview'))"):
        reply(page,'/overview',overview('a'))
        reply(page,'/ledger',{'items':[]})
    reply(page,'/login',{'registered':True})
    assert page.evaluate("pending.some(r=>!r.done&&r.url.includes('/overview'))"), 'login B must read its authoritative overview'
    reply(page,'/overview',overview('b'))
    reply(page,'/ledger',{'items':[]})
    assert page.evaluate('accountModule.getSession().owner')=='b'
    assert page.evaluate('accountModule.getSession().loggedIn')
    assert page.evaluate('toasts.at(-1)')=='注册成功。'

def test_guest_offer_opens_existing_login_and_uses_server_amount_after_login():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={'width':1280,'height':1000})
            page.route('**/*', lambda route: route.abort())
            page.set_content(re.sub(r'<script\b[^>]*>[\s\S]*?</script>', '', (ROOT/'static/index.html').read_text()))
            page.evaluate('''() => {
              document.body.classList.remove('is-app-loading');
              document.querySelector('.tool-layout').hidden=false;
              document.querySelector('.tool-layout').inert=false;
              document.querySelector('#workspaceGate').hidden=true;
              document.querySelector('#homeContent').hidden=false;
              Object.defineProperty(window,'localStorage',{value:{getItem:()=>null,setItem:()=>{}}});
              window.pending=[];
              window.fetch=(url,init)=>new Promise(resolve=>pending.push({url,init,resolve,done:false}));
              window.reply=(part,data,status=200)=>{
                const r=pending.find(r=>!r.done&&r.url.includes(part));
                if(!r) throw Error('Missing '+part); r.done=true;
                r.resolve({ok:status===200,status,json:async()=>data});
              };
            }''')
            for script in ('subscription.js','trial-gift.js'):
                page.add_script_tag(content=(ROOT/'static'/script).read_text())
            reply(page,'/session',{'loggedIn':False})
            reply(page,'/overview',{'loggedIn':False,'plans':{'items':[]}})
            assert page.locator('#trialGiftTitle').inner_text()=='新用户注册赠送100积分'
            assert not page.evaluate("pending.some(r=>r.url.endsWith('/trial-gift'))")
            page.locator('#trialGiftOpen').click()
            assert page.locator('#subscriptionModal').is_visible()
            assert page.locator('#subPhone').is_visible()
            assert not page.locator('#trialGiftModal').is_visible()
            page.keyboard.press('Escape')
            assert page.locator('#trialGiftPanel').is_visible()
            page.locator('#trialGiftOpen').click()
            page.locator('#subPhone').fill('13800000000')
            page.locator('#subCode').fill('123456')
            page.locator('#subAgree').check()
            page.locator('#subLogin').click()
            reply(page,'/login',{'registered':True})
            reply(page,'/overview',overview('new-user'))
            reply(page,'/ledger',{'items':[]})
            assert not page.locator('#trialGiftPanel').is_visible()
            reply(page,'/trial-gift',{'visible':True,'claimed':False,'amount':'75.000',
                  'qrCodeUrl':'/api/trial-gift/qrcodes/mock.png','guideText':'管理员审核发放',
                  'userId':'U-new','grant':None,'validityMonths':1})
            assert page.locator('#trialGiftTitle').inner_text()=='新用户注册赠送75积分'
            assert page.locator('#trialGiftOpen').inner_text()=='立即领取积分'
            assert not page.locator('#subscriptionModal').is_visible()
        finally:
            browser.close()
