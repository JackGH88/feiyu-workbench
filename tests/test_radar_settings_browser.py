"""Exercise the real collection modal and shared time picker without live services."""
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_collection_modal_time_picker(engine, tmp_path):
    settings = {"collectEnabled": True, "collectDailyTime": "09:00"}
    writes = []
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch()
        page = browser.new_page(viewport={"width": 1100, "height": 850})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def route(r):
            path = urlsplit(r.request.url).path
            if path == "/":
                html = (ROOT / "static/index.html").read_text()
                html = re.sub(r'<script\b[^>]*src="([^"]+)"[^>]*></script>',
                              lambda m: m[0] if any(name in m[1] for name in ["/radar.js?", "/date-time-picker.js?"]) else "", html)
                return r.fulfill(body=html, content_type="text/html")
            if path.startswith(("/static/", "/ui-design-standard/")):
                f = ROOT / path.lstrip("/")
                if f.is_file():
                    return r.fulfill(body=f.read_bytes(), content_type="text/css" if f.suffix == ".css" else "text/javascript")
            if path == "/api/radar/settings" and r.request.method == "PUT":
                settings.update(r.request.post_data_json)
                writes.append(r.request.post_data_json)
            return r.fulfill(json={"settings": settings, "keywords": [], "items": [], "groups": [], "trends": [], "usage": {}})

        page.route("**/*", route)
        page.goto("http://radar.test/")
        page.wait_for_function("window.radarModule && window.WorkbenchDateTimePicker")
        with page.expect_response("**/api/radar/overview?*"):
            page.evaluate("document.getElementById('radarContent').hidden = false; window.radarModule.onAccountChange('test-account')")
        # The module may be hidden behind navigation in this isolated page; open via its real listener.
        page.evaluate("document.getElementById('radarSettingsButton').click()")
        expect(page.locator("#radarSettingsModalTitle")).to_have_text("采集设置")
        field = page.locator("#radarCollectTimeInput")
        trigger = page.locator('#radarSettingsModal .wb-datetime-trigger')
        trigger.click()
        expect(page.locator(".dt-date-panel")).to_have_count(0)
        expect(page.locator(".dt-time-panel")).to_be_visible()
        page.locator("[data-hour]").fill("22")
        page.locator("[data-minute]").fill("47")
        page.locator('[data-action="confirm"]').click()
        expect(field).to_have_value("22:47")
        page.locator("#radarCollectEnabled").uncheck()
        expect(field).to_be_disabled()
        expect(trigger).to_be_disabled()
        expect(field).to_have_value("22:47")
        page.locator("#radarCollectEnabled").check()
        trigger.click()
        page.locator("[data-hour]").fill("11")
        page.locator('[data-action="cancel"]').click()
        expect(field).to_have_value("22:47")
        page.screenshot(path=str(tmp_path / f"collection-settings-{engine}.png"))
        page.locator("#radarSettingsConfirmButton").click()
        expect(page.locator("#radarSettingsModal")).to_be_hidden()
        assert writes == [{"collectEnabled": True, "collectDailyTime": "22:47"}]
        page.reload()
        page.wait_for_function("window.radarModule")
        with page.expect_response("**/api/radar/overview?*"):
            page.evaluate("document.getElementById('radarContent').hidden = false; window.radarModule.onAccountChange('test-account')")
        page.evaluate("document.getElementById('radarSettingsButton').click()")
        expect(field).to_have_value("22:47")
        assert errors == []
        browser.close()
