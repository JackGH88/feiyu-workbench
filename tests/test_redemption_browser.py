"""Real Chromium tests of redemption UI and its outbound contract."""
import json
from pathlib import Path
import pytest
from playwright.sync_api import sync_playwright
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('failure', ['unreachable','upstream_unavailable'])
def test_redemption_retry_and_confirmation(failure):
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 1280, 'height': 1000})
        page.route('http://127.0.0.1/test', lambda r: r.fulfill(body='<html></html>'))
        page.goto('http://127.0.0.1/test')
        page.set_content('<section id="accountContent" class="account-page"></section><dialog id="subscriptionModal"></dialog>')
        for css in ('ui-design-standard/apple-minimal.css','static/subscription.css'):
            page.add_style_tag(content=(ROOT/css).read_text())
        page.evaluate('''() => {
            Object.defineProperty(window,'localStorage',{value:{getItem:()=> 'plans',setItem:()=>{}}});
            window.calls=[]; window.redeems=0; window.fail='unreachable'; window.version=7;
            window.showToast=(m)=>window.lastToast=m;
            window.fetch=async(url,init)=>{
                calls.push({url,method:init?.method||'GET',body:init?.body,headers:init?.headers});
                let data={loggedIn:true,mode:'live',points:{available:99,frozen:2},subscription:{planName:'原套餐'},plans:{items:[{planId:'basic',name:'基础版',priceText:'69.90',points:699}]}};
                let status=200;
                if(url.endsWith('/preview')) data={plan:{code:'basic',name:'最新基础版',version,points:888,amountFen:7990,periodLabel:'自然月',benefits:['最新权益']},notice:{message:'新套餐立即生效，未到期的剩余积分继续保留，并按原有效期到期。使用时优先扣除即将到期的积分。'}};
                else if(url.endsWith('/redemptions')) {
                    redeems++;
                    if(fail==='unreachable') throw new Error('offline');
                    if(fail) {status=fail==='upstream_unavailable'?503:409;data={detail:{code:fail,message:'套餐权益已更新，请重新确认。',details:{orderId:'SUB-old',retryAfterSeconds:1}}};}
                    else data={order:{orderId:'SUB1',status:'paid',payChannel:'redeem_code',priceText:'0.00',points:888,planName:'最新基础版'}};
                } else if(url.includes('/orders?')) data={items:[{orderId:'SUB1',status:'paid',payChannel:'redeem_code',priceText:'0.00',points:888}],page:1,pageCount:1,total:1};
                else if(url.includes('/ledger?')) data={items:[],page:1,pageCount:1,total:0};
                return {ok:status===200,status,json:async()=>data};
            };
        }''')
        page.evaluate('(value)=>fail=value',failure)
        page.add_script_tag(content=(ROOT/'static/subscription.js').read_text())
        page.locator('[data-sub-action="open-plans"]').click()
        page.locator('[data-sub-buy="basic"]').click()
        page.locator('.payment-methods label').filter(has_text='兑换码支付').click()
        page.locator('#subRedeemCode').fill(' Secret-Code ')
        page.locator('#subRedeemPreview').click()
        page.get_by_text('最新权益',exact=True).wait_for()
        assert '888' in page.locator('#subscriptionModal').inner_text()
        assert '未到期的剩余积分继续保留' in page.locator('#subscriptionModal').inner_text()
        assert '旧周期剩余可用积分将失效' not in page.locator('#subscriptionModal').inner_text()
        assert page.locator('#subRedeemSubmit').is_disabled()
        for width in (390,1280):
            page.set_viewport_size({'width':width,'height':1000})
            assert page.locator('#subscriptionModal').evaluate('e=>e.scrollWidth<=e.clientWidth+1 && e.getBoundingClientRect().left>=0 && e.getBoundingClientRect().right<=innerWidth')
        page.locator('#subRedeemAgree').check()
        page.locator('#subRedeemSubmit').dblclick()
        page.wait_for_function('redeems===1')
        assert '重试' in page.locator('#subRedeemSubmit').inner_text()
        assert page.evaluate("()=>{const e=new Event('beforeunload',{cancelable:true});window.dispatchEvent(e);return e.defaultPrevented}")
        page.evaluate("fail=''")
        page.locator('#subRedeemSubmit').click()
        page.get_by_role('heading',name='兑换成功').wait_for()
        assert not page.evaluate("(window.lastToast||'').includes('暂未刷新')")
        posts=page.evaluate("calls.filter(c=>c.url.endsWith('/redemptions'))")
        assert len(posts)==2 and posts[0]['body']==posts[1]['body']
        assert posts[0]['headers']['Idempotency-Key']==posts[1]['headers']['Idempotency-Key']
        assert json.loads(posts[0]['body'])=={'code':' Secret-Code ','planCode':'basic','planVersion':7}
        assert not page.evaluate("calls.some(c=>c.url.includes('/purchase')||c.url.includes('mock-pay'))")
        assert page.evaluate("calls.some(c=>c.url.includes('/orders?'))")
        page.keyboard.press('Escape')
        page.locator('[data-sub-action="close-list"]').click()
        page.locator('[data-sub-action="open-orders"]').click()
        page.get_by_text('兑换码支付',exact=True).wait_for()
        assert '0.00' in page.locator('#accountListModal').inner_text()
        # A changed plan must be previewed and explicitly agreed to again.
        page.locator('[data-sub-action="close-list"]').click()
        page.locator('[data-sub-action="open-plans"]').click()
        page.locator('[data-sub-buy="basic"]').click()
        page.locator('.payment-methods label').filter(has_text='兑换码支付').click()
        page.locator('#subRedeemCode').fill('Second-Code')
        page.locator('#subRedeemPreview').click()
        page.locator('#subRedeemAgree').check()
        page.evaluate("fail='plan_changed';version=8")
        page.locator('#subRedeemSubmit').click()
        page.wait_for_function('document.querySelector("#subRedeemAgree") && !document.querySelector("#subRedeemAgree").checked')
        assert page.locator('#subRedeemSubmit').is_disabled()
        page.evaluate("fail=''")
        page.locator('#subRedeemAgree').check()
        page.locator('#subRedeemSubmit').click()
        page.get_by_role('heading',name='兑换成功').wait_for()
        changed=page.evaluate("calls.filter(c=>c.url.endsWith('/redemptions')).slice(-2)")
        assert changed[0]['headers']['Idempotency-Key']!=changed[1]['headers']['Idempotency-Key']
        assert json.loads(changed[1]['body'])['planVersion']==8
        page.keyboard.press('Escape')
        # Rate-limit retries must wait and retain their original key.
        page.locator('[data-sub-buy="basic"]').click()
        page.locator('.payment-methods label').filter(has_text='兑换码支付').click()
        page.locator('#subRedeemCode').fill('Limited-Code')
        page.locator('#subRedeemPreview').click()
        page.locator('#subRedeemAgree').check()
        page.evaluate("fail='rate_limited'")
        page.locator('#subRedeemSubmit').click()
        page.get_by_role('button',name='使用原请求重试').wait_for()
        count=page.evaluate('redeems')
        page.locator('#subRedeemSubmit').click()
        assert page.evaluate('redeems')==count
        assert '等待' in page.locator('#subRedeemError').inner_text()
        page.wait_for_timeout(1100)
        page.evaluate("fail=''")
        page.locator('#subRedeemSubmit').click()
        page.get_by_role('heading',name='兑换成功').wait_for()
        limited=page.evaluate("calls.filter(c=>c.url.endsWith('/redemptions')).slice(-2)")
        assert limited[0]['headers']['Idempotency-Key']==limited[1]['headers']['Idempotency-Key']
        assert limited[0]['body']==limited[1]['body']
        browser.close()


@pytest.mark.parametrize('method',['微信支付'])
def test_existing_cash_payment_entry(method):
    with sync_playwright() as p:
        browser=p.chromium.launch()
        page=browser.new_page()
        page.route('**/*', lambda r: r.fulfill(body='<html></html>') if r.request.url == 'http://127.0.0.1/test' else r.abort())
        page.goto('http://127.0.0.1/test')
        page.set_content('<section id="accountContent"></section><dialog id="subscriptionModal"></dialog>')
        page.evaluate("""() => {
          Object.defineProperty(window,'localStorage',{value:{getItem:()=> 'plans',setItem:()=>{}}});
          window.calls=[];
          window.fetch=async(url,options)=>{
            calls.push({url,body:options?.body});
            let data={loggedIn:true,mode:'live',paymentOwner:'offline-cash',plans:{items:[{planId:'basic',name:'基础版',priceText:'69.90',points:699}]}};
            if(url.endsWith('/purchase')) data={orderId:'cash1',status:'created',priceText:'69.90'};
            return {ok:true,json:async()=>data};
          };
        }""")
        page.add_script_tag(content=(ROOT/'static/subscription.js').read_text())
        page.locator('[data-sub-action="open-plans"]').click()
        page.locator('[data-sub-buy="basic"]').click()
        page.locator('.payment-methods label').filter(has_text=method).click()
        page.locator('#subPayAgree').check()
        page.locator('#subPaySubmit').click()
        page.get_by_role('heading',name='微信扫码支付').wait_for()
        assert page.locator('input[value=支付宝]').count()==0
        posted=page.evaluate('calls.filter(c=>c.body)')
        assert len(posted)==1 and posted[0]['url']=='/api/subscription/purchase'
        assert json.loads(posted[0]['body'])=={'planId':'basic','method':method}
        browser.close()
