"""Account dialogs: offline browser layout, navigation and stale-response checks."""
import re
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def test_account_dialog_layout_and_order_lifecycle():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('**/*', lambda route: route.abort())
        html = (ROOT / 'static/index.html').read_text()
        page.set_content(re.sub(r'<script\b[^>]*>[\s\S]*?</script>', '', html))
        for css in ('ui-design-standard/apple-minimal.css', 'static/styles.css', 'static/subscription.css'):
            page.add_style_tag(content=(ROOT / css).read_text())
        page.evaluate('''() => {
          document.body.classList.remove('is-app-loading'); document.querySelector('.tool-layout').hidden = false; document.querySelector('.tool-layout').inert = false; document.querySelector('#workspaceGate').hidden = true;
          document.querySelector('#accountContent').hidden=false;
          document.querySelector('#workspaceContent').hidden=true;
          document.querySelector('.tool-layout').dataset.workspaceModule='account';
          document.querySelector('#scriptSidebar').hidden=true;
          Object.defineProperty(window,'localStorage',{value:{getItem:()=> 'orders',setItem:()=>{}}});
          window.pending=[]; window.calls=[];
          window.fetch=async url=>{
            calls.push(url);
            if(url.includes('/orders?')) return new Promise(resolve=>pending.push(resolve));
            let data={loggedIn:true,phone:'138****0000',paymentOwner:'owner-a',points:{available:100,frozen:2},
              subscription:{planName:'专业版',planId:'pro',periodPoints:990},plans:{items:[
                {planId:'pro',name:'专业版',priceText:'99.00',priceCents:9900,points:990}]}};
            if(url.includes('/ledger?')) data={items:[],page:2,pageCount:3,total:21};
            return {ok:true,status:200,json:async()=>data};
          };
          window.replyOrders=(data,ok=true)=>pending.shift()({ok,status:ok?200:503,json:async()=>data});
        }''')
        page.add_script_tag(content=(ROOT / 'static/subscription.js').read_text())
        page.locator('[data-sub-action="open-plans"]').wait_for()
        assert page.locator('[data-sub-tab]').count() == 0
        assert page.locator('.summary dt').all_text_contents() == ['当前套餐','可用积分','冻结积分','本周期发放','到期时间']
        assert not page.evaluate('calls.some(url=>url.includes("/orders?"))')
        assert page.locator('.account-subscribe').evaluate('e=>getComputedStyle(e).backgroundColor') == 'rgb(0, 0, 0)'
        assert page.locator('.account-subscribe').evaluate('e=>getComputedStyle(e).color') == 'rgb(255, 255, 255)'
        page.evaluate('window.selectWorkspaceModule = name => window.selectedModule = name')
        page.locator('#identityTrigger').click()
        assert page.locator('#accountSubscriptionButton').inner_text().strip().startswith('套餐积分')
        page.locator('#accountSubscriptionButton').click()
        assert page.evaluate('selectedModule') == 'account'
        assert not page.locator('#accountListModal').evaluate('e=>e.open')
        page.locator('[data-sub-action="open-plans"]').click()
        page.wait_for_function('!document.querySelector("#accountContent [role=status]")')
        dialog = page.locator('#accountListModal')
        close = dialog.locator('[data-sub-action="close-list"]')
        normal = close.evaluate('e=>getComputedStyle(e).backgroundColor')
        close.hover()
        assert close.evaluate('e=>getComputedStyle(e).backgroundColor') != normal
        assert close.locator('svg.am-modal-close-icon').count() == 1
        assert dialog.evaluate('e=>{const r=e.getBoundingClientRect();return r.x===0&&r.y===0&&r.width===innerWidth&&r.height===innerHeight}')
        for _ in range(8):
            page.keyboard.press('Tab')
            assert dialog.evaluate('e=>e.contains(document.activeElement)')
        page.locator('[data-sub-buy="pro"]').click()
        page.keyboard.press('Escape')
        assert dialog.evaluate('e=>e.open')
        assert not page.locator('#subscriptionModal').evaluate('e=>e.open')
        page.keyboard.press('Escape')
        assert not dialog.evaluate('e=>e.open')
        assert page.locator('[data-sub-action="open-plans"]').evaluate('e=>e===document.activeElement')
        page.locator('[data-sub-action="open-orders"]').click()
        page.evaluate('window.orderHeader = document.querySelector("#accountListModal .modal-head")')
        assert '正在加载订单记录' in dialog.inner_text()
        assert '暂无相关订单' not in dialog.inner_text()
        page.evaluate('replyOrders({detail:{message:"订单暂不可用"}},false)')
        page.locator('[data-sub-action="retry-orders"]').wait_for()
        assert page.evaluate('orderHeader === document.querySelector("#accountListModal .modal-head")')
        page.locator('[data-sub-action="retry-orders"]').click()
        page.evaluate('replyOrders({items:Array.from({length:4},(_,i)=>({orderId:"ROW"+i,planName:"专业版",status:"granted"})),page:1,pageCount:2,total:14})')
        four_rows_height = dialog.bounding_box()['height']
        assert four_rows_height < 760
        assert dialog.locator('.account-list-body').evaluate('e=>e.scrollHeight<=e.clientHeight+1')
        page.locator('#accountListModal [aria-label="下一页"]').click()
        assert page.evaluate('calls.at(-1).includes("page=2")')
        page.evaluate('replyOrders({items:Array.from({length:10},(_,i)=>({orderId:"ROW"+i,planName:"专业版",status:"granted"})),page:2,pageCount:2,total:14})')
        assert dialog.bounding_box()['height'] > four_rows_height
        assert dialog.bounding_box()['height'] <= 952
        page.set_viewport_size({'width':1440,'height':600})
        assert dialog.bounding_box()['height'] <= 552
        assert dialog.locator('.account-list-body').evaluate('e=>e.scrollHeight>e.clientHeight')
        page.set_viewport_size({'width':1440,'height':1000})
        assert page.locator('#accountContent [aria-current="page"]').inner_text() == '2'
        page.select_option('#orderStatus', 'closed', force=True)
        page.select_option('#orderStatus', 'granted', force=True)
        # Resolve newest request before the older filter request.
        page.evaluate('pending.reverse(); replyOrders({items:[{orderId:"NEW",planName:"最新订单",status:"granted"}],page:1,pageCount:1,total:1})')
        page.evaluate('replyOrders({items:[{orderId:"OLD",planName:"迟到订单"}],page:1,pageCount:1,total:1})')
        assert '最新订单' in dialog.inner_text() and '迟到订单' not in dialog.inner_text()
        page.set_viewport_size({'width':390,'height':844})
        assert dialog.evaluate('e=>{const r=e.getBoundingClientRect();return r.left>=0&&r.right<=innerWidth&&e.scrollWidth<=e.clientWidth+1}')
        page.select_option('#orderStatus', 'all', force=True)
        page.keyboard.press('Escape')
        page.evaluate('replyOrders({items:[],page:1,pageCount:1,total:0})')
        assert not dialog.evaluate('e=>e.open')
        page.locator('[data-sub-action="open-orders"]').click()
        page.evaluate('window.accountModule.sessionInvalid()')
        page.evaluate('replyOrders({items:[{planName:"旧账号订单"}],page:1,pageCount:1,total:1})')
        assert not dialog.evaluate('e=>e.open')
        assert '旧账号订单' not in page.locator('body').inner_text()
        assert not errors
        browser.close()
