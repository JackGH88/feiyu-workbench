"""Isolated browser checks; every HTTP request is mocked, no real grants."""
import re
import os
import unittest
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]

class TrialGiftBrowserTests(unittest.TestCase):
    def setUp(self):
        self.p = sync_playwright().start()
        self.addCleanup(self.p.stop)
        self.browser = getattr(self.p, os.environ.get("TEST_BROWSER", "chromium")).launch()
        self.addCleanup(self.browser.close)
        self.page = self.browser.new_page(viewport={"width": 1280, "height": 900})
        self.page.route('**/*', lambda route: route.abort())
        html = (ROOT / 'static/index.html').read_text()
        self.page.set_content(re.sub(r'<script\b[^>]*>[\s\S]*?</script>', '', html))
        self.page.evaluate('''() => {
          document.body.classList.remove('is-app-loading');
          document.querySelector('.tool-layout').hidden = false;
          document.querySelector('.tool-layout').inert = false;
          document.querySelector('#workspaceGate').hidden = true;
          document.querySelector('#homeContent').hidden = false;
          window.session = {loggedIn:true, owner:'owner-A', generation:1};
          window.balanceRefreshes = 0; window.pending = []; window.requests = 0;
          window.accountModule = {getSession:()=>session, sessionInvalid:()=>{
            session={loggedIn:false,owner:'',generation:session.generation+1};
            dispatchEvent(new CustomEvent('creation-session-changed',{detail:session}));
          }, refreshBalanceAfterGrant:async()=>{balanceRefreshes++;}};
          window.fetch = (url, init) => new Promise(resolve => {requests++; pending.push({url,init,resolve});});
          window.reply = (data, status=200) => pending.shift().resolve({ok:status===200,status,json:async()=>data});
          window.guide = {visible:true,claimed:false,amount:'123.450',validityMonths:1,
            qrCodeUrl:'/api/trial-gift/qrcodes/example.png',guideText:'<b>请添加微信</b>',grant:null,userId:'U-A'};
        }''')
        self.page.clock.install()
        self.page.clock.pause_at(self.page.evaluate("Date.now()") + 10)
        self.page.add_script_tag(content=(ROOT/'static/trial-gift.js').read_text())
        self.reply()

    def tearDown(self):
        self.doCleanups()

    def reply(self, patch=None, status=200):
        self.page.evaluate('(args)=>reply({...guide,...args[0]},args[1])', [patch or {}, status])
        self.page.wait_for_timeout(20)

    def refresh(self, patch=None, status=200):
        self.page.evaluate("dispatchEvent(new Event('focus'))")
        self.reply(patch, status)

    def test_card_selection_and_server_changes(self):
        p=self.page
        self.assertEqual(p.locator('#trialGiftTitle').inner_text(),'新用户注册赠送123.45积分')
        p.locator('#trialGiftTodayTab').click()
        self.refresh({'amount':'250.000'})
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        self.assertFalse(p.locator('#trialGiftPanel').is_visible())
        self.refresh({'visible':False})
        self.assertFalse(p.locator('#trialGiftTabs').is_visible())
        self.refresh({'amount':'0.125'})
        self.assertTrue(p.locator('#trialGiftPanel').is_visible())
        self.assertIn('0.125',p.locator('#trialGiftTitle').inner_text())

    def test_modal_plain_text_keyboard_image_failure_and_claim(self):
        p=self.page
        p.locator('#trialGiftOpen').click()
        self.reply()
        self.assertEqual(p.locator('#trialGiftGuide').inner_text(),'<b>请添加微信</b>')
        self.assertEqual(p.locator('#trialGiftGuide b').count(),0)
        self.assertIn('owner=owner-A',p.locator('#trialGiftQr').get_attribute('src'))
        self.assertEqual(p.locator('#trialGiftRules').count(),0)
        self.assertEqual(p.locator('#trialGiftModal').get_attribute('aria-describedby'),'trialGiftGuide')
        p.locator('#trialGiftQr').dispatch_event('error')
        self.assertIn('二维码加载失败',p.locator('#trialGiftImageStatus').inner_text())
        p.locator('#trialGiftClose').focus()
        p.keyboard.press('Shift+Tab')
        self.assertTrue(p.evaluate("document.querySelector('#trialGiftModal').contains(document.activeElement)"))
        self.refresh({'claimed':True,'visible':False,'grant':{'amount':'88.000'}})
        self.assertFalse(p.locator('#trialGiftModal').is_visible())
        self.assertFalse(p.locator('#trialGiftPanel').is_visible())
        self.assertEqual(p.evaluate('balanceRefreshes'),1)
        self.refresh({'claimed':True,'visible':False})
        self.assertEqual(p.evaluate('balanceRefreshes'),1)

    def test_stale_response_and_401_cannot_cross_identity(self):
        p=self.page
        p.evaluate("dispatchEvent(new Event('focus'))")
        p.evaluate("session={loggedIn:true,owner:'owner-B',generation:2}; dispatchEvent(new CustomEvent('creation-session-changed',{detail:session}))")
        self.assertFalse(p.locator('#trialGiftPanel').is_visible())
        self.reply({'visible':True,'userId':'U-A'},401)
        self.reply({'userId':'U-B','amount':'42.000'})
        p.locator('#trialGiftOpen').click()
        self.reply({'userId':'U-B'})
        self.assertEqual(p.locator('#trialGiftUserId').input_value(),'U-B')

    def test_failure_does_not_change_selection_or_hide_today(self):
        p=self.page
        p.locator('#trialGiftTodayTab').click()
        self.refresh({},503)
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        self.refresh()
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        self.refresh({},401)
        self.assertTrue(p.locator('#trialGiftPanel').is_visible())
        self.assertEqual(p.locator('#trialGiftOpen').inner_text(),'立即领取 100 积分')

    def test_polling_cleanup_and_deduplication(self):
        p=self.page
        for _ in range(3):
            p.locator('#trialGiftOpen').click()
            self.reply()
            p.keyboard.press('Escape')
            self.reply()
        before=p.evaluate('requests')
        p.clock.run_for(91000)
        self.assertEqual(p.evaluate('requests'),before)
        p.locator('#trialGiftOpen').click()
        self.reply()
        p.clock.run_for(30001)
        p.evaluate("dispatchEvent(new Event('focus'))")
        self.assertEqual(p.evaluate('pending.length'),1)
        self.reply()
        p.evaluate("dispatchEvent(new CustomEvent('workspace-module-change',{detail:{module:'scripts'}}))")
        # Closing a dialog refreshes once but must never restart polling.
        if p.evaluate('pending.length'): self.reply()
        before=p.evaluate('requests')
        p.clock.run_for(91000)
        self.assertEqual(p.evaluate('requests'),before)
        self.assertFalse(p.locator('#trialGiftModal').is_visible())

    def test_failed_post_grant_balance_refresh_retries_until_success(self):
        p=self.page
        p.evaluate("() => { accountModule.refreshBalanceAfterGrant=async()=>{balanceRefreshes++;return balanceRefreshes>1}; }")
        self.refresh({'visible':False,'claimed':True})
        self.assertEqual(p.evaluate('balanceRefreshes'),1)
        self.refresh({'visible':False,'claimed':True})
        self.assertEqual(p.evaluate('balanceRefreshes'),2)
        self.refresh({'visible':False,'claimed':True})
        self.assertEqual(p.evaluate('balanceRefreshes'),2)

    def test_modal_updates_copy_fallback_and_backdrop(self):
        p=self.page
        p.locator('#trialGiftOpen').click()
        self.reply()
        self.refresh({'amount':'210.010','qrCodeUrl':'/api/trial-gift/qrcodes/changed.png','guideText':'新引导'})
        self.assertIn('210.01',p.locator('#trialGiftModalTitle').inner_text())
        self.assertIn('changed.png',p.locator('#trialGiftQr').get_attribute('src'))
        self.assertEqual(p.locator('#trialGiftGuide').inner_text(),'新引导')
        p.locator('#trialGiftQr').dispatch_event('load')
        self.assertEqual(p.locator('#trialGiftImageStatus').inner_text(),'')
        p.locator('#trialGiftCopy').click()
        self.assertIn('自动复制失败',p.locator('#trialGiftCopyStatus').inner_text())
        self.assertEqual(p.locator('#trialGiftUserId').evaluate('(el)=>el.value.slice(el.selectionStart,el.selectionEnd)'),'U-A')
        p.mouse.click(1,1)
        self.reply()
        self.assertFalse(p.locator('#trialGiftModal').is_visible())

    def test_disconnect_and_operating_account_switch(self):
        p=self.page
        p.locator('#trialGiftTodayTab').click()
        p.evaluate("dispatchEvent(new CustomEvent('workspace-module-change',{detail:{module:'today'}}))")
        self.reply()
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        p.evaluate("window.fetch=async()=>{throw new TypeError('Failed to fetch')}; dispatchEvent(new Event('focus'))")
        p.wait_for_timeout(20)
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        self.assertFalse(p.locator('#trialGiftPanel').is_visible())

    def rotate_ready(self):
        p=self.page
        p.mouse.move(0,0)
        p.locator('#homeNewScriptButton').focus()
        p.evaluate("dispatchEvent(new Event('blur')); dispatchEvent(new Event('focus'))")
        self.reply()

    def test_rotation_8_seconds_and_refresh_does_not_reset(self):
        p=self.page
        self.rotate_ready()
        p.clock.run_for(4000)
        self.refresh()
        self.assertFalse(p.locator('#trialGiftPanel').get_attribute('hidden'))
        p.clock.run_for(4100)
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        p.clock.run_for(8000)
        self.assertTrue(p.locator('#trialGiftPanel').is_visible())

    def test_manual_switch_hover_and_keyboard_pause(self):
        p=self.page
        self.rotate_ready()
        p.clock.run_for(4000)
        p.locator('#trialGiftTodayTab').click()
        p.mouse.move(0,0)
        p.locator('#homeNewScriptButton').focus()
        p.clock.run_for(7800)
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        p.clock.run_for(400)
        self.assertTrue(p.locator('#trialGiftPanel').is_visible())
        p.locator('#trialGiftTitle').hover()
        p.clock.run_for(20000)
        self.assertTrue(p.locator('#trialGiftPanel').is_visible())
        p.mouse.move(0,0)
        p.clock.run_for(7800)
        self.assertTrue(p.locator('#trialGiftPanel').is_visible())
        p.clock.run_for(400)
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        p.locator('#trialGiftTodayTab').focus()
        p.keyboard.press('ArrowLeft')
        p.mouse.move(0,0)
        p.clock.run_for(20000)
        self.assertTrue(p.locator('#trialGiftPanel').is_visible())
        p.locator('#homeNewScriptButton').focus()
        p.clock.run_for(8100)
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())

    def test_rotation_stops_for_modal_hidden_window_and_reduced_motion(self):
        p=self.page
        self.rotate_ready()
        p.locator('#trialGiftOpen').click()
        self.reply()
        p.mouse.move(0,0)
        p.clock.run_for(16000)
        self.assertEqual(p.locator('#trialGiftOfferTab').get_attribute('aria-pressed'),'true')
        p.keyboard.press('Escape')
        self.reply()
        p.locator('#homeNewScriptButton').focus()
        p.evaluate("dispatchEvent(new Event('blur'))")
        p.clock.run_for(20000)
        self.assertTrue(p.locator('#trialGiftPanel').is_visible())
        p.evaluate("dispatchEvent(new Event('focus'))")
        self.reply()
        p.clock.run_for(8100)
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        p.evaluate("Object.defineProperty(document,'hidden',{configurable:true,value:true});document.dispatchEvent(new Event('visibilitychange'))")
        p.clock.run_for(20000)
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        p.evaluate("Object.defineProperty(document,'hidden',{configurable:true,value:false});document.dispatchEvent(new Event('visibilitychange'))")
        p.clock.run_for(8100)
        self.assertTrue(p.locator('#trialGiftPanel').is_visible())
        p.emulate_media(reduced_motion='reduce')
        p.wait_for_timeout(50)
        p.clock.run_for(20000)
        self.assertTrue(p.locator('#trialGiftPanel').is_visible())
        p.emulate_media(reduced_motion='no-preference')
        p.wait_for_timeout(50)
        p.clock.run_for(8100)
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())

    def test_rotation_lifecycle_and_no_duplicate_timers(self):
        p=self.page
        self.rotate_ready()
        for _ in range(3):
            p.evaluate("dispatchEvent(new CustomEvent('workspace-module-change',{detail:{module:'scripts'}}))")
            p.clock.run_for(16000)
            self.assertTrue(p.locator('#trialGiftPanel').is_visible())
            p.evaluate("dispatchEvent(new CustomEvent('workspace-module-change',{detail:{module:'today'}}))")
            self.reply()
        p.clock.run_for(8100)
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        self.refresh({'visible':False})
        p.clock.run_for(24000)
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        self.assertFalse(p.locator('#trialGiftTabs').is_visible())
        self.refresh()
        p.evaluate("dispatchEvent(new Event('pagehide'))")
        p.clock.run_for(24000)
        self.assertTrue(p.locator('#trialGiftPanel').is_visible())

    def test_other_modal_and_explicit_pause_keep_slide(self):
        p=self.page
        self.rotate_ready()
        p.evaluate("() => { const d=document.createElement('dialog'); d.id='anotherModal'; d.textContent='其他弹窗'; document.body.append(d); d.showModal(); }")
        p.clock.run_for(20000)
        self.assertEqual(p.locator('#trialGiftOfferTab').get_attribute('aria-pressed'),'true')
        p.evaluate("document.getElementById('anotherModal').close()")
        p.clock.run_for(8100)
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        p.locator('#trialGiftRotationControl').focus()
        p.keyboard.press('Enter')
        p.locator('#homeNewScriptButton').focus()
        self.refresh()
        p.clock.run_for(24000)
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        self.assertEqual(p.locator('#trialGiftRotationControl').get_attribute('aria-pressed'),'true')
        p.locator('#trialGiftRotationControl').focus()
        p.keyboard.press('Enter')
        p.locator('#homeNewScriptButton').focus()
        p.clock.run_for(8100)
        self.assertTrue(p.locator('#trialGiftPanel').is_visible())

    def test_dots_layout_fixed_height_and_close_icon(self):
        p=self.page
        for file in ['ui-design-standard/apple-minimal.css','static/home-dashboard.css','static/trial-gift.css','static/page-headers.css']:
            p.add_style_tag(content=(ROOT/file).read_text())
        for width in (1280,375):
            p.set_viewport_size({'width':width,'height':900})
            p.locator('#trialGiftOfferTab').click()
            card=p.locator('.home-focus').bounding_box()
            dot=p.locator('#trialGiftOfferTab').bounding_box()
            self.assertGreaterEqual(dot['width'],28)
            self.assertGreater(dot['x'],card['x']+card['width']/2)
            self.assertEqual(p.locator('#trialGiftOfferTab').inner_text(),'')
            self.assertEqual(p.locator('#trialGiftOfferTab span').bounding_box()['width'],7)
            p.locator('#trialGiftTodayTab').click()
            self.assertAlmostEqual(card['height'],p.locator('.home-focus').bounding_box()['height'],delta=1)
            self.assertEqual(p.locator('.home-focus').evaluate("el=>getComputedStyle(el,'::after').display"),'block')
            p.locator('#trialGiftOfferTab').click()
            self.assertEqual(p.locator('.home-focus').evaluate("el=>getComputedStyle(el,'::after').display"),'none')
        p.locator('#trialGiftOpen').click()
        self.reply()
        p.mouse.move(0,0)
        button=p.locator('#trialGiftClose').bounding_box()
        icon=p.locator('#trialGiftClose svg').bounding_box()
        self.assertAlmostEqual(button['x']+button['width']/2,icon['x']+icon['width']/2,delta=1)
        self.assertAlmostEqual(button['y']+button['height']/2,icon['y']+icon['height']/2,delta=1)
        self.assertEqual(p.locator('#trialGiftClose').inner_text(),'')

    def guest(self):
        self.page.evaluate("session={loggedIn:false,owner:'',generation:session.generation+1};dispatchEvent(new CustomEvent('creation-session-changed',{detail:session}))")

    def login(self, owner='owner-B'):
        self.page.evaluate("owner=>{session={loggedIn:true,owner,generation:session.generation+1};dispatchEvent(new CustomEvent('creation-session-changed',{detail:session}));}",owner)

    def test_guest_advertisement_login_cancel_and_authoritative_transition(self):
        p=self.page
        self.guest()
        self.assertEqual(p.locator('#trialGiftTitle').inner_text(),'新用户注册赠送100积分')
        self.assertEqual(p.locator('#trialGiftOpen').inner_text(),'立即领取 100 积分')
        self.assertIn('具体活动与领取资格以登录后页面为准',p.locator('#trialGiftDescription').inner_text())
        before=p.evaluate('requests')
        p.evaluate("() => { window.loginOpens=0; accountModule.openLogin=()=>{loginOpens++;document.getElementById('subscriptionModal').showModal()}; }")
        p.locator('#trialGiftOpen').click()
        self.assertEqual(p.evaluate('loginOpens'),1)
        self.assertFalse(p.locator('#trialGiftModal').is_visible())
        p.clock.run_for(16000)
        self.assertEqual(p.locator('#trialGiftOfferTab').get_attribute('aria-pressed'),'true')
        p.evaluate("document.getElementById('subscriptionModal').close()")
        p.locator('#trialGiftTodayTab').click()
        p.evaluate("dispatchEvent(new Event('focus'))")
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        self.assertEqual(p.evaluate('requests'),before)
        self.login()
        self.assertFalse(p.locator('#trialGiftPanel').is_visible())
        self.assertEqual(p.locator('#trialGiftTitle').inner_text(),'')
        self.reply({'amount':'66.600','userId':'U-B'})
        self.assertEqual(p.locator('#trialGiftTitle').inner_text(),'新用户注册赠送66.6积分')
        self.assertEqual(p.locator('#trialGiftOpen').inner_text(),'立即领取积分')

    def test_guest_to_claimed_closed_failure_and_logout_clear_private_state(self):
        p=self.page
        p.locator('#trialGiftOpen').click()
        self.reply()
        self.guest()
        self.assertFalse(p.locator('#trialGiftModal').is_visible())
        self.assertIsNone(p.locator('#trialGiftQr').get_attribute('src'))
        self.assertEqual(p.locator('#trialGiftUserId').input_value(),'')
        for patch, status in [({'visible':False,'claimed':True},200),({'visible':False},200),({},503)]:
            self.login()
            self.reply(patch,status)
            self.assertTrue(p.locator('#homeTodayFocus').is_visible())
            self.assertFalse(p.locator('#trialGiftPanel').is_visible())
            self.guest()
            self.assertTrue(p.locator('#trialGiftPanel').is_visible())
            self.assertEqual(p.locator('#trialGiftTitle').inner_text(),'新用户注册赠送100积分')

    def test_guest_carousel_without_authenticated_requests(self):
        p=self.page
        self.guest()
        p.mouse.move(0,0)
        p.locator('#homeNewScriptButton').focus()
        p.evaluate("dispatchEvent(new Event('blur'));dispatchEvent(new Event('focus'))")
        before=p.evaluate('requests')
        p.clock.run_for(8100)
        self.assertTrue(p.locator('#homeTodayFocus').is_visible())
        p.clock.run_for(8000)
        self.assertTrue(p.locator('#trialGiftPanel').is_visible())
        self.assertEqual(p.evaluate('requests'),before)

    def test_logged_out_and_both_authenticated_pages_use_original_today_height(self):
        p=self.page
        for file in ['ui-design-standard/apple-minimal.css','static/styles.css','static/home-dashboard.css','static/trial-gift.css','static/page-headers.css']:
            p.add_style_tag(content=(ROOT/file).read_text())
        p.evaluate(r"""() => {
          document.getElementById('homeFocusTitle').textContent='先推进手里的内容，再开始新创作。';
          document.getElementById('homeFocusDescription').textContent='当前有 3 项待办需要处理，其中 3 项已逾期。\n先确认发布安排，让积累的想法变成真正发布的作品。';
        }""")
        for width in (1440,620,375):
            p.set_viewport_size({'width':width,'height':1000})
            self.refresh({'visible':False})
            baseline=p.locator('.home-focus').bounding_box()['height']
            self.guest()
            for selector in ('#trialGiftOfferTab','#trialGiftTodayTab'):
                p.locator(selector).click()
                self.assertAlmostEqual(baseline,p.locator('.home-focus').bounding_box()['height'],delta=1)
            p.locator('#trialGiftOfferTab').click()
            card=p.locator('.home-focus').bounding_box()
            guest_left=[p.locator(selector).bounding_box()['x'] for selector in ('#trialGiftPanel .home-focus-eyebrow','#trialGiftTitle','#trialGiftDescription','#trialGiftOpen')]
            first=p.locator('#trialGiftOfferTab span').bounding_box()
            second=p.locator('#trialGiftTodayTab span').bounding_box()
            self.assertAlmostEqual(second['x']-first['x'],20,delta=1)
            p.locator('#trialGiftTodayTab').click()
            today_left=[p.locator(selector).bounding_box()['x'] for selector in ('#homeTodayFocus .home-focus-eyebrow','#homeFocusTitle','#homeFocusDescription','#homeFocusAction')]
            for gift_x,today_x in zip(guest_left,today_left):
                self.assertAlmostEqual(gift_x,today_x,delta=1)
            p.locator('#trialGiftOfferTab').click()
            button=p.locator('#trialGiftOpen').bounding_box()
            self.assertLessEqual(button['y']+button['height'],card['y']+card['height'])
            self.login()
            self.reply()
            for selector in ('#trialGiftOfferTab','#trialGiftTodayTab'):
                p.locator(selector).click()
                self.assertAlmostEqual(baseline,p.locator('.home-focus').bounding_box()['height'],delta=1)

    def test_narrow_screen_close_restores_focus(self):
        p=self.page
        p.set_viewport_size({'width':375,'height':812})
        for file in ['home-dashboard.css','trial-gift.css']:
            p.add_style_tag(content=(ROOT/'static'/file).read_text())
        p.locator('#trialGiftOpen').click()
        self.reply()
        rect=p.locator('#trialGiftModal').bounding_box()
        self.assertGreaterEqual(rect['x'],0)
        self.assertLessEqual(rect['x']+rect['width'],375)
        p.keyboard.press('Escape')
        self.reply()
        self.assertTrue(p.locator('#trialGiftOpen').evaluate('(el)=>el===document.activeElement'))

if __name__ == '__main__': unittest.main()
