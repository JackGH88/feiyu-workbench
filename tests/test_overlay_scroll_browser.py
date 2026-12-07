"""Real wheel input must stay within floating surfaces, including at boundaries."""
from pathlib import Path
import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('kind', ['switcher', 'dialog', 'modal', 'menu', 'popover'])
def test_overlay_scroll_isolation(kind):
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 1000, 'height': 700})
        tag = 'dialog' if kind == 'dialog' else 'div'
        attrs = {'switcher': 'class="account-switcher-popover"', 'dialog': '',
                 'modal': 'class="prompt-modal"', 'menu': 'role="menu"',
                 'popover': 'popover="manual"'}[kind]
        page.set_content(f'''<style>body{{margin:0;height:3000px}}#surface{{position:fixed;top:80px;left:100px;margin:0;width:300px;padding:20px;background:white;border:1px solid}}
        #list{{height:150px;overflow:auto}}#content{{height:1000px}}header{{height:50px}}</style>
        <div id="background">Page content</div><{tag} id="surface" {attrs}><header>Header</header><div id="list"><div id="content">Scrollable content</div></div></{tag}>''')
        css = ROOT / 'static/overlay-scroll.css'
        if css.exists():
            page.add_style_tag(content=css.read_text())
        script = ROOT / 'static/overlay-scroll.js'
        if script.exists():
            page.add_script_tag(content=script.read_text())
        if kind == 'dialog':
            page.evaluate('surface.showModal()')
        if kind == 'popover':
            page.evaluate('surface.showPopover()')
        def wheel(selector, dy):
            page.locator(selector).hover()
            page.mouse.wheel(0, dy)
            page.wait_for_timeout(180)  # Wait for browser wheel animation to settle.
        wheel('header', 400)
        assert page.evaluate('scrollY') == 0, 'Header wheel leaked to page'
        wheel('#list', 100)
        assert page.evaluate('list.scrollTop') > 0
        page.evaluate('list.scrollTop=list.scrollHeight')
        wheel('#list', 500)
        assert page.evaluate('scrollY') == 0, 'Bottom boundary leaked to page'
        page.evaluate('list.scrollTop=0; window.scrollTo(0,300)')
        wheel('#list', -500)
        assert page.evaluate('scrollY') == 300, 'Top boundary leaked to page'
        page.evaluate('content.style.height="20px"')
        wheel('#list', 500)
        assert page.evaluate('scrollY') == 300, 'Short content leaked to page'
        if kind in ('dialog', 'modal'):
            page.mouse.move(800, 500)
            page.mouse.wheel(0, 400)
            page.wait_for_timeout(180)
            assert page.evaluate('scrollY') == 300, 'Modal backdrop leaked'
        page.evaluate('surface.remove()')
        page.mouse.move(800, 500)
        page.mouse.wheel(0, 300)
        page.wait_for_timeout(180)
        assert page.evaluate('scrollY') > 300, 'Page stayed locked after close'
        browser.close()


def test_nested_overlay_touch_and_zoom():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content('''<div class="prompt-modal"><div style="height:150px;overflow:auto" id="outer">
          <div style="height:1000px"><div role="menu" id="menu">Nested menu</div></div>
        </div></div>''')
        page.add_script_tag(content=(ROOT / 'static/overlay-scroll.js').read_text())
        result = page.evaluate('''() => {
          const menu = document.getElementById('menu');
          const r = menu.getBoundingClientRect();
          const opts = {bubbles:true,cancelable:true,clientX:r.x+2,clientY:r.y+2,deltaY:100};
          const wheel = new WheelEvent('wheel',opts);menu.dispatchEvent(wheel);
          const zoom = new WheelEvent('wheel',{...opts,ctrlKey:true});menu.dispatchEvent(zoom);
          function touch(y){return new Touch({identifier:1,target:menu,clientX:r.x+2,clientY:y});}
          menu.dispatchEvent(new TouchEvent('touchstart',{bubbles:true,touches:[touch(r.y+12)]}));
          const move = new TouchEvent('touchmove',{bubbles:true,cancelable:true,touches:[touch(r.y+2)]});menu.dispatchEvent(move);
          const outer = document.getElementById('outer');
          const inside = new WheelEvent('wheel',{...opts,clientX:20,clientY:20});outer.dispatchEvent(inside);
          return {nested:wheel.defaultPrevented,zoom:zoom.defaultPrevented,touch:move.defaultPrevented,inner:inside.defaultPrevented};
        }''')
        assert result == {'nested': True, 'zoom': False, 'touch': True, 'inner': False}
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_positioning_focused_textarea_scrolls_dialog(engine):
    import re
    html = (ROOT / 'static/index.html').read_text()
    dialog = re.search(r'<dialog id="positioningModal".*?</dialog>', html, re.S).group()
    with sync_playwright() as p:
        browser = getattr(p, engine).launch()
        page = browser.new_page(viewport={'width': 900, 'height': 700})
        page.set_content('<style>body{height:3000px}</style>' + dialog)
        for path in ['ui-design-standard/apple-minimal.css', 'static/styles.css',
                     'static/onboarding.css', 'static/overlay-scroll.css']:
            page.add_style_tag(content=(ROOT / path).read_text())
        page.add_script_tag(content=(ROOT / 'static/overlay-scroll.js').read_text())
        page.evaluate('''() => {
          positioningModal.showModal();
          document.querySelectorAll('.project-settings-textarea').forEach(field => {
            field.value = '长内容用于验证输入框内滚动。\\n'.repeat(40);
            field.style.height = '0px';
            field.style.height = field.scrollHeight + 'px';
          });
        }''')
        for selector in ['#projectSettingsBusinessPositioning', '#projectSettingsAudience']:
            page.locator(selector).evaluate('e=>e.focus({preventScroll:true})')
            page.locator(selector).evaluate('e=>{positioningModal.scrollTop=e.offsetTop-100}')
            box = page.locator(selector).bounding_box()
            page.mouse.click(box['x'] + 30, box['y'] + 40)
            before = page.evaluate('positioningModal.scrollTop')
            page.mouse.wheel(0, 200)
            page.wait_for_timeout(250)
            after = page.evaluate('positioningModal.scrollTop')
            assert after > before, 'Focused textarea swallowed downward wheel'
            page.mouse.wheel(0, -100)
            page.wait_for_timeout(250)
            assert page.evaluate('positioningModal.scrollTop') < after
            assert page.locator(selector).evaluate('e=>document.activeElement===e')
            assert page.evaluate('scrollY') == 0
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_home_task_focused_note_scrolls_form(engine):
    import re
    html = (ROOT / 'static/index.html').read_text()
    modal = html[html.index('<div id="homeTaskModal"'):html.index('<div id="homeTaskListModal"')]
    source = (ROOT / 'static/home.js').read_text()
    resize = re.search(r'  function resizeTaskNote\(\) \{.*?\n  \}', source, re.S).group()
    with sync_playwright() as p:
        browser = getattr(p, engine).launch()
        page = browser.new_page(viewport={'width': 900, 'height': 600})
        page.set_content('<style>body{height:3000px}</style>' + modal)
        for path in ['ui-design-standard/apple-minimal.css', 'static/styles.css', 'static/overlay-scroll.css']:
            page.add_style_tag(content=(ROOT / path).read_text())
        page.add_script_tag(content=(ROOT / 'static/overlay-scroll.js').read_text())
        page.add_script_tag(content='const dom={taskNote:document.getElementById("homeTaskNoteInput"),taskModal:document.getElementById("homeTaskModal")};' + resize)
        page.evaluate('''() => {
          dom.taskModal.hidden=false;
          dom.taskNote.value='长备注滚动验证\\n'.repeat(40);
          resizeTaskNote();
          dom.taskNote.focus({preventScroll:true});
        }''')
        field = page.locator('#homeTaskNoteInput')
        form = page.locator('#homeTaskModal .modal-content')
        box = field.bounding_box()
        page.mouse.move(box['x'] + 40, box['y'] + 30)
        before = form.evaluate('e=>e.scrollTop')
        page.mouse.wheel(0, 200)
        page.wait_for_timeout(250)
        after = form.evaluate('e=>e.scrollTop')
        assert after > before, 'Focused task note swallowed downward wheel'
        page.mouse.wheel(0, -100)
        page.wait_for_timeout(250)
        assert form.evaluate('e=>e.scrollTop') < after
        assert field.evaluate('e=>document.activeElement===e')
        form.evaluate('e=>e.scrollTop=e.scrollHeight')
        page.mouse.wheel(0, 500)
        page.wait_for_timeout(250)
        assert page.evaluate('scrollY') == 0
        browser.close()
