"""Render the production publishing markup in both supported browser engines."""
from pathlib import Path
import re
import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def publishing_preview():
    html = (ROOT / 'static/index.html').read_text()
    start = html.index('<section id="publishStage"')
    # Find this section's closing tag, accounting for nested asset/editor sections.
    depth = 0
    for match in re.finditer(r'</?section\b[^>]*>', html[start:]):
        depth += -1 if match.group().startswith('</') else 1
        if depth == 0:
            markup = html[start:start + match.end()]
            break
    markup = markup.replace('publish-stage" hidden', 'publish-stage"')
    styles = '\n'.join((ROOT / file).read_text() for file in ('ui-design-standard/apple-minimal.css', 'static/styles.css', 'packaging/macos/desktop.css'))
    return '<meta charset="utf-8"><style>' + styles + '</style><style>body{margin:0;padding:32px;background:white}#publishStage{width:100%;max-width:1280px;margin:auto} </style>' + markup


@pytest.mark.parametrize('engine_name', ['chromium', 'webkit'])
@pytest.mark.parametrize('width', [1280, 640, 390])
def test_single_publish_action(engine_name, width, tmp_path):
    with sync_playwright() as pw:
        browser = getattr(pw, engine_name).launch()
        page = browser.new_page(viewport={'width': width, 'height': 900})
        page.set_content(publishing_preview())
        for platform, label in [('douyin', 'Douyin'), ('channels', 'Channels')]:
            page.evaluate('''({platform,label}) => {
              for(const panel of document.querySelectorAll('.publish-draft-editor')) panel.hidden = panel.id !== `publish${label}DraftPanel`;
              const status = document.getElementById(`${platform}PublishStatus`);
              status.textContent = `${platform === 'douyin' ? '抖音' : '视频号'}已登录`;
              const name = document.createElement('span');
              name.className = 'publish-status-account-name';
              name.textContent = '（账号<&>' + 'LongNickname'.repeat(10) + '）';
              status.append(name);
              const detail = document.createElement('span');
              detail.className = 'publish-status-detail';
              detail.textContent = ' · 请补充视频和两张封面';
              status.append(detail);
              document.getElementById(`${platform}PublishStatus`).classList.add('is-logged-in');
              document.getElementById(`start${label}PublishFillButton`).disabled = false;
            }''', {'platform': platform, 'label': label})
            assert page.locator('[id$="PublishTitleError"], [id$="PublishDescriptionError"]').count() == 0
            assert page.locator('.publish-field-feedback:visible').count() == 0
            panel = page.locator(f'#publish{label}DraftPanel')
            status = panel.locator(f'#{platform}PublishStatus')
            colors = status.evaluate('(el) => [getComputedStyle(el).color, getComputedStyle(el, "::before").backgroundColor, getComputedStyle(el.querySelector(".publish-status-detail")).color]')
            assert colors[0] == colors[1], "login dot and label share the green color"
            assert colors[2] == 'rgb(134, 134, 140)', "missing-material feedback remains gray"
            assert colors[0] != colors[2]
            account_name = status.locator('.publish-status-account-name')
            assert account_name.evaluate('(el) => getComputedStyle(el).color') == 'rgb(134, 134, 140)'
            assert account_name.evaluate('(el) => getComputedStyle(el).fontWeight') == '400'
            assert account_name.locator('*').count() == 0

            assert panel.locator('.publish-platform-automation button:visible').count() == 1
            button = panel.locator('.publish-fill-action')
            assert button.inner_text() == '上传并填写发布信息'
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            status_box = panel.locator('.publish-platform-status').bounding_box()
            button_box = button.bounding_box()
            if width == 1280:
                assert abs(status_box['y'] + status_box['height']/2 - button_box['y'] - button_box['height']/2) < 2
            else:
                assert button_box['y'] >= status_box['y'] + status_box['height']
            button.focus()
            assert button.evaluate('(el) => document.activeElement === el')
            restore = panel.locator('.publish-restore-action')
            restore.evaluate('(el) => {el.hidden = false; el.disabled = false}')
            assert restore.evaluate('(el) => el.nextElementSibling.classList.contains("publish-fill-action")')
            assert restore.locator('..').get_attribute('class') == 'publish-draft-actions'
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            if width == 1280:
                restore_box = restore.bounding_box()
                main_box = button.bounding_box()
                assert restore_box['x'] + restore_box['width'] <= main_box['x']
                assert abs(restore_box['y'] + restore_box['height']/2 - main_box['y'] - main_box['height']/2) < 2
            # Error feedback introduces only a quiet save retry, not another main action.
            panel.locator('.publish-save-action').evaluate('(el) => {el.hidden = false; el.disabled = false}')
            assert panel.locator('.am-primary-action:visible').count() == 1
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            panel.locator('.publish-save-action').evaluate('(el) => el.hidden = true')
        page.locator('#channelsPublishStatus').evaluate('(el) => {el.textContent = "视频号已登录 · 请补充两张封面、短标题和视频描述"; el.classList.remove("is-logged-in")}')
        page.locator('#startChannelsPublishFillButton').evaluate('(el) => el.disabled = true')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.screenshot(path=str(tmp_path / f'publish-validation-{engine_name}-{width}.png'), full_page=True)
        browser.close()
