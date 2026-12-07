"""Real editor polling against isolated storage, with no external generation."""
import json
import re
import pytest
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect
from test_writing_endings import library, api


@pytest.mark.parametrize("audio_available", [True, False])
def test_repeated_returns_replace_editor_without_adoption(api, audio_available):
    client, store, account, _ = api
    script = store.create_script_draft(account, {"topic": "回传验证"})
    store.apply_script_content(script["id"], "已有内容")
    store.create_writing_agent_task(script["id"], task_id="browser-return", endpoint="http://localhost/return", token="test")
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.add_init_script("""(() => {
            window.returnTones = [];
            window.noticeEvents = [];
            document.addEventListener('DOMContentLoaded', () => {
                const toast = document.querySelector('#toast');
                let visible = false;
                new MutationObserver(() => {
                    const next = toast.classList.contains('is-visible');
                    if (next !== visible) {
                        noticeEvents.push({visible: next, text: toast.textContent, at: performance.now()});
                        visible = next;
                    }
                }).observe(toast, {attributes: true, attributeFilter: ['class']});
            });
            const start = OscillatorNode.prototype.start;
            OscillatorNode.prototype.start = function(at) {
                window.returnTones.push({content: document.querySelector('#rewriteDraft').value,
                    at, frequency: this.frequency.value, state: this.context.state});
                return start.call(this, at);
            };
        })();""")
        if not audio_available:
            page.add_init_script("window.AudioContext = undefined; window.webkitAudioContext = undefined;")

        def route(r):
            path = urlsplit(r.request.url).path
            if path == "/":
                html = Path("static/index.html").read_text()
                keep = ["app.js", "draft-panel.js", "workspace-navigation.js", "return-feedback.js", "return-sounds.js", "writing-return-notifications.js"]
                html = re.sub(r'<script\b[^>]*src="([^"]+)"[^>]*></script>', lambda m: m[0] if any("/" + name + "?" in m[1] for name in keep) else "", html)
                return r.fulfill(body=html, content_type="text/html")
            if path.startswith(("/static/", "/ui-design-standard/")):
                file = Path(path.lstrip("/"))
                if file.is_file():
                    return r.fulfill(body=file.read_bytes(), content_type="text/css" if file.suffix == ".css" else "text/javascript")
            if path.startswith("/api/"):
                response = client.request(r.request.method, path, content=r.request.post_data, headers={"content-type": "application/json"})
                return r.fulfill(status=response.status_code, body=response.content, content_type="application/json")
            return r.fulfill(body=json.dumps({"items": []}), content_type="application/json")

        page.route("**/*", route)
        page.goto("http://127.0.0.1/")
        page.evaluate("id => selectAccount(id)", account)
        page.evaluate("id => selectScript(id)", script["id"])
        page.evaluate("window.selectWorkspaceModule('scripts')")
        editor = page.locator("#rewriteDraft")
        expect(editor).to_have_value("已有内容")
        editor.click()  # A real gesture unlocks native Web Audio before leaving for an assistant.
        assert page.evaluate("returnTones.length") == 0
        for number in (1, 2):
            store.submit_writing_agent_return("browser-return", {"submissionId": str(number), "content": f"最新回传{number}"})
            expect(editor).to_have_value(f"最新回传{number}", timeout=10000)
            toast = page.locator("#toast")
            expect(toast).to_have_text("✓《回传验证》脚本已回传")
            expect(toast).to_be_visible()
            expect(editor).to_be_focused()
            page.wait_for_timeout(220)  # Let the existing entrance transition settle.
            box = toast.bounding_box()
            assert abs(box["x"] + box["width"] / 2 - 720) < 2
            assert 0 <= box["y"] <= 24
            expect(toast).to_be_hidden(timeout=3000)
            events = page.evaluate("noticeEvents.filter(e => e.text.includes('脚本已回传')).slice(-2)")
            assert [e["visible"] for e in events] == [True, False]
            assert 1800 <= events[1]["at"] - events[0]["at"] <= 2400
            expect(editor).to_be_focused()
            if audio_available:
                page.wait_for_function("n => returnTones.length === n", arg=number * 2)
                tones = page.evaluate("returnTones.slice(-2)")
                assert all(t["state"] == "running" for t in tones)
                assert tones[1]["at"] - tones[0]["at"] == pytest.approx(0.12)
            else:
                assert page.evaluate("returnTones.length") == 0
            page.evaluate("window.dispatchEvent(new Event('focus'))")
            page.wait_for_timeout(100)
            assert page.evaluate("returnTones.length") == (number * 2 if audio_available else 0)
            expect(toast).to_be_hidden()
        expect(page.locator("#writingReturnNotice, #adoptWritingReturnButton")).to_have_count(0)
        page.evaluate("window.selectWorkspaceModule('create')")
        expect(page.get_by_text("采用回传稿", exact=True)).to_have_count(0)
        page.reload()
        page.evaluate("id => selectAccount(id)", account)
        page.evaluate("id => selectScript(id)", script["id"])
        expect(editor).to_have_value("最新回传2")
        page.evaluate("window.selectWorkspaceModule('scripts')")
        editor.click()
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        page.wait_for_timeout(150)
        assert page.evaluate("returnTones.length") == 0, "刷新或打开历史脚本不播放旧回传提示"
        expect(page.locator("#toast")).to_be_hidden()
        assert page.evaluate("noticeEvents.filter(e => e.text.includes('脚本已回传')).length") == 0
        # Stay on the home page with a different script/account selected.
        other_account = api[3]
        other = store.create_blank_script(other_account, "另一账号的脚本")
        store.create_writing_agent_task(other["id"], task_id="other-return", endpoint="http://localhost/return", token="test")
        page.evaluate("window.selectWorkspaceModule('today')")
        with page.expect_response("**/api/writing-return-notifications"):
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        store.submit_writing_agent_return("other-return", {"submissionId": "other-1", "content": "跨账号回传"})
        expect(page.locator("#toast")).to_have_text("✓《另一账号的脚本》脚本已回传", timeout=10000)
        expect(page.locator("#toast")).to_be_visible()
        assert page.evaluate("activeScriptId") == script["id"]
        assert page.evaluate("activeAccountId") == account
        expect(editor).to_have_value("最新回传2")
        if audio_available:
            page.wait_for_function("returnTones.length === 2")
        expect(page.locator("#toast")).to_be_hidden(timeout=3000)
        page.evaluate("showToast('默认时长验证')")
        expect(page.locator("#toast")).to_be_visible()
        expect(page.locator("#toast")).to_be_hidden(timeout=3500)
        events = page.evaluate("noticeEvents.slice(-2)")
        assert 2400 <= events[1]["at"] - events[0]["at"] <= 3000
        assert not errors
        browser.close()
