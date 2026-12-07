"""Shared focus policy across browser engines and plugin shadow boundaries."""
from pathlib import Path
import re
import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_shared_focus_policy(engine):
    index = (ROOT / 'static/index.html').read_text()
    with sync_playwright() as p:
        browser = getattr(p, engine).launch()
        page = browser.new_page()
        page.set_content('''<div id="breakdownResult"><button id="menu">加入爆款文案</button></div>
          <button id="next">下一项</button><input id="text"><div id="plugin"></div>''')
        for path in re.findall(r'<link rel="stylesheet" href="([^?]+)', index):
            page.add_style_tag(content=(ROOT / path.lstrip('/')).read_text())
        script = ROOT / 'static/focus-policy.js'
        if script.exists():
            page.add_script_tag(content=script.read_text())
        page.locator('#menu').focus()
        assert page.locator('#menu').evaluate('(e)=>getComputedStyle(e).outlineWidth') == '0px'
        page.locator('#menu').click()
        page.keyboard.press('Space')
        assert page.locator('#menu').evaluate('(e)=>getComputedStyle(e).outlineWidth') == '0px'
        page.keyboard.press('Tab')
        # WebKit follows the OS preference for whether Tab visits buttons.
        page.locator('#next').focus()
        assert page.locator('#next').evaluate('(e)=>getComputedStyle(e).textDecorationLine') == 'underline'
        page.locator('#next').click()
        assert page.locator('#next').evaluate('(e)=>getComputedStyle(e).textDecorationLine') == 'none'
        page.locator('#text').fill('hello world')
        assert page.locator('#text').input_value() == 'hello world'
        page.evaluate('''() => {
          const root = document.querySelector('#plugin').attachShadow({mode:'open'});
          root.innerHTML = '<style>button:focus{outline:3px solid black;box-shadow:0 0 0 3px black}</style><button>插件操作</button>';
          root.querySelector('button').focus();
        }''')
        plugin = page.locator('#plugin button')
        assert plugin.evaluate('(e)=>getComputedStyle(e).outlineWidth') == '0px'
        assert plugin.evaluate('(e)=>getComputedStyle(e).boxShadow') == 'none'
        browser.close()
