"""Cover cards retain left-to-right order even when column heights differ."""
import pytest
from playwright.sync_api import sync_playwright
from test_radar_layout_browser import load_page


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_partial_last_row_starts_at_left_after_resize_and_view_switch(engine):
    with sync_playwright() as p:
        browser = getattr(p, engine).launch()
        page, errors = load_page(browser, before_load='() => { __workLimit=7; }', wait_ready=False)
        page.wait_for_function("document.querySelectorAll('.radar-work').length===7 && !document.querySelector('#radarWorkList .is-loading')")
        for width in (1440, 1100, 650, 1440):
            page.set_viewport_size({'width': width, 'height': 1100})
            page.wait_for_timeout(100)
            boxes = page.locator('.radar-work').evaluate_all('cards => cards.map(c => ({left: c.offsetLeft, top: c.offsetTop, bottom: c.offsetTop+c.offsetHeight}))')
            columns = len(set(b['left'] for b in boxes))
            for i, box in enumerate(boxes):
                assert box['left'] == boxes[i % columns]['left'], (width, i, boxes)
                if i >= columns:
                    assert box['top'] >= boxes[i-columns]['bottom'] + 23
            page.locator('#radarViewTabs [data-view="list"]').click()
            page.locator('#radarViewTabs [data-view="cover"]').click()
        assert not errors, errors
        browser.close()
