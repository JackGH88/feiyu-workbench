"""Offline Chromium verification of discount display and purchase confirmation."""
import unittest
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


class SubscriptionDiscountBrowserTests(unittest.TestCase):
    def test_discount_and_regular_prices(self):
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page(viewport={'width': 1340, 'height': 1000})
                page.route('**/*', lambda route: route.fulfill(body='<html></html>') if route.request.url == 'http://127.0.0.1/test' else route.abort())
                page.goto('http://127.0.0.1/test')
                page.set_content('<section id="accountContent" class="account-page"></section><dialog id="subscriptionModal"></dialog>')
                for path in ('ui-design-standard/apple-minimal.css', 'static/subscription.css'):
                    page.add_style_tag(content=(ROOT / path).read_text())
                page.evaluate('''() => {
                    Object.defineProperty(window, 'localStorage', {value:{getItem:()=> 'plans',setItem:()=>{}}});
                    window.calls=[];
                    window.plans=[
                        {planId:'basic',name:'基础版',priceCents:5512,priceText:'55.12',originalPriceCents:6890,points:689},
                        {planId:'professional',name:'专业版',priceCents:9900,priceText:'99.00',points:990},
                        {planId:'premium',name:'高级版',priceCents:19900,priceText:'199.00',originalPriceCents:10000,points:1990}
                    ];
                    window.order={orderId:'WB-old',planId:'basic',planName:'基础版',priceText:'70.00',points:689,status:'created'};
                    window.fetch=async (url,init)=>{
                        calls.push({url,method:init?.method||'GET',body:init?.body});
                        let data={loggedIn:true,mode:'live',paymentOwner:'offline-discount',points:{available:10},plans:{items:plans}};
                        if(url.includes('/purchase') || url.includes('/orders/WB-old')) data=order;
                        else if(url.includes('/orders?')) data={items:[order],page:1,pageCount:1,total:1};
                        else if(url.includes('/ledger?')) data={items:[],page:1,pageCount:1,total:0};
                        return {ok:true,status:200,json:async()=>data};
                    };
                }''')
                page.add_script_tag(content=(ROOT / 'static/subscription.js').read_text())
                page.locator('[data-sub-action="open-plans"]').click()
                page.locator('.discount-badge').wait_for()
                self.assertEqual(page.locator('.discount-badge').count(), 1)
                self.assertEqual(page.locator('.discount-badge').inner_text(), '8 折')
                self.assertEqual(page.locator('.original-price del').inner_text(), '¥68.9 / 月')
                self.assertEqual(page.locator('.price .sale-label').count(), 1)
                for width in (1600, 1340, 1280, 768, 390):
                    page.set_viewport_size({'width': width, 'height': 1000})
                    self.assertTrue(page.locator('.plan-grid').evaluate("e=>[e,...e.querySelectorAll('*')].every(n=>!n.clientWidth||n.scrollWidth<=n.clientWidth+1)"))
                page.locator('[data-sub-buy="basic"]').click()
                self.assertEqual(page.locator('#subscriptionModal .buy-summary .price b').inner_text(), '55.12')
                page.locator('#subPayAgree').check()
                page.locator('#subPaySubmit').click()
                page.get_by_text('微信扫码支付', exact=True).wait_for()
                self.assertIn('¥70.00', page.locator('#subscriptionModal').inner_text())
                self.assertNotIn('支付成功', page.locator('#subscriptionModal').inner_text())
                posted = page.evaluate('calls.filter(c=>c.method==="POST")')
                self.assertEqual(len(posted), 1)
                import json
                self.assertEqual(json.loads(posted[0]['body']), {'planId': 'basic', 'method': '微信支付'})
                page.keyboard.press('Escape')
                # Each return to plans reads the latest catalogue, including cancellation.
                for cents, label in ((7000, '7.87 折'), (8000, '6.89 折'), (None, None)):
                    page.evaluate('(value)=>plans[0].originalPriceCents=value', cents)
                    page.locator('[data-sub-action="close-list"]').click()
                    page.locator('[data-sub-action="open-plans"]').click()
                    if label:
                        page.wait_for_function('(text)=>document.querySelector(".discount-badge")?.textContent===text', arg=label)
                    else:
                        page.wait_for_function('!document.querySelector(".discount-badge")')
                page.locator('[data-sub-action="close-list"]').click()
                page.locator('[data-sub-action="open-orders"]').click()
                page.locator('[data-sub-order="WB-old"]').first.click()
                self.assertIn('¥70.00', page.locator('#subscriptionModal').inner_text())
                self.assertEqual(len(page.evaluate('calls.filter(c=>c.url.endsWith("/purchase"))')), 1)
                page.keyboard.press('Escape')
                page.evaluate('order.status="granted";order.priceText="99.00"')
                page.locator('[data-sub-order="WB-old"]').first.click()
                self.assertIn('¥ 99.00', page.locator('#subscriptionModal').inner_text())
            finally:
                browser.close()
