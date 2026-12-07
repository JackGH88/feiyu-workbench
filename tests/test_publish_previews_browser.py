"""Exercise production thumbnail markup/controller/styles in both browser engines."""
from pathlib import Path
import subprocess
import re
from io import BytesIO
from PIL import Image
from app.ffmpeg import ffmpeg_path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def test_publish_previews_in_chromium_and_webkit(tmp_path):
    video_path = tmp_path / 'preview.mp4'
    subprocess.run([ffmpeg_path(), '-y', '-f', 'lavfi', '-i', 'color=c=blue:s=540x960:r=10:d=8', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=8', '-c:a', 'aac', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(video_path)], check=True, capture_output=True)
    video_bytes = video_path.read_bytes()
    posters = {}
    for size in [(300, 400), (400, 300), (540, 960)]:
        buffer = BytesIO()
        Image.new('RGB', size, '#52708f').save(buffer, format='JPEG')
        posters[size] = buffer.getvalue()
    index = (ROOT / 'static/index.html').read_text()
    section = index.split('<section class="publish-assets-panel"', 1)[1].split('</section>', 1)[0]
    markup = '<section class="publish-assets-panel"' + section + '</section>'
    styles = '\n'.join((ROOT / name).read_text() for name in ('ui-design-standard/apple-minimal.css', 'static/styles.css', 'packaging/macos/desktop.css'))
    controller = (ROOT / 'static/publish-previews.js').read_text()
    with sync_playwright() as playwright:
        for engine in (playwright.chromium, playwright.webkit):
            browser = engine.launch()
            page = browser.new_page(viewport={'width': 1000, 'height': 800})
            def respond(route):
                if '/missing/' in route.request.url:
                    route.fulfill(status=404, body='missing')
                    return
                if 'playback=true' in route.request.url:
                    match = re.fullmatch(r'bytes=(\d+)-(\d*)', route.request.headers.get('range', ''))
                    if match:
                        start = int(match[1])
                        end = min(int(match[2]) if match[2] else len(video_bytes)-1, len(video_bytes)-1)
                        route.fulfill(status=206, content_type='video/mp4', headers={'Accept-Ranges':'bytes', 'Content-Range':f'bytes {start}-{end}/{len(video_bytes)}'}, body=video_bytes[start:end+1])
                    else:
                        route.fulfill(content_type='video/mp4', body=video_bytes)
                    return
                width, height = (540, 960) if '/video?' in route.request.url else (400, 300) if 'landscape' in route.request.url else (300, 400)
                route.fulfill(content_type='image/jpeg', body=posters[(width, height)])
            page.route('**/api/**', respond)
            page.set_content('<base href="http://preview.test"><style>' + styles + '</style><style>body{margin:0}.publish-assets-panel{position:absolute;top:120px;right:24px;width:350px}</style>' + markup)
            page.add_script_tag(content=controller)
            page.evaluate('''() => {
                window.testAssets = {video:{path:'video.mp4'},covers:{'3:4':{path:'portrait.png'},'4:3':{path:'landscape.png'}}};
                window.renderTest = (scriptId='script', assets=testAssets) => WorkbenchPublishPreviews.render({accountId:'a',scriptId,assets});
                renderTest();
            }''')
            for kind in ('video', 'portrait', 'landscape'):
                thumb = page.locator(f'[data-publish-preview="{kind}"]')
                thumb.locator('img').wait_for()
                box = thumb.bounding_box()
                assert box['width'] == 48 and box['height'] == 48
                image_box = thumb.locator('img').bounding_box()
                assert image_box['width'] <= 48 and image_box['height'] <= 48
                assert thumb.locator('img').evaluate('(e)=>getComputedStyle(e).objectFit') == ('cover' if kind == 'video' else 'contain')
                assert thumb.evaluate('(e)=>getComputedStyle(e).borderTopWidth') == '0px'
                assert thumb.evaluate('(e)=>getComputedStyle(e).backgroundColor') == 'rgba(0, 0, 0, 0)'
                assert thumb.locator('img').evaluate('(e)=>getComputedStyle(e).borderRadius') == '7px'
                assert abs(image_box['width']/image_box['height'] - (4/3 if kind == 'landscape' else 3/4)) < 0.01
                thumb.hover()
                card = page.locator('.publish-preview-card')
                card.wait_for(state='visible')
                assert card.evaluate('(e)=>getComputedStyle(e).padding') == '0px'
                assert card.evaluate('(e)=>getComputedStyle(e).borderTopWidth') == '0px'
                assert card.evaluate('(e)=>getComputedStyle(e).backgroundColor') == 'rgba(0, 0, 0, 0)'
                assert card.evaluate('(e)=>getComputedStyle(e).borderRadius') == '20px'

                image = card.locator('video' if kind == 'video' else 'img')
                if kind == 'video':
                    page.wait_for_function('document.querySelector(".publish-preview-card video")?.currentTime > 0.1')
                    assert image.evaluate('(v)=>v.muted && !v.paused && v.playsInline')
                    image.evaluate('(v)=>window.lastPreviewVideo=v')
                    # Repeated hover/focus/load notifications must not recreate the player.
                    thumb.evaluate("""button => {
                        button.dispatchEvent(new FocusEvent('focus'));
                        button.dispatchEvent(new PointerEvent('pointerenter', {pointerType:'mouse'}));
                        button.querySelector('img').dispatchEvent(new Event('load'));
                    }""")
                    page.wait_for_timeout(250)
                    assert image.evaluate('(v)=>v === window.lastPreviewVideo'), 'Preview player was recreated during the same hover'
                    page.wait_for_function('lastPreviewVideo.currentTime > 0.5')
                    # Moving onto the floating player and back must keep playing too.
                    card.hover()
                    thumb.hover()
                    page.wait_for_timeout(250)
                    assert image.evaluate('(v)=>v === window.lastPreviewVideo && !v.paused')

                    sound = card.locator('.publish-preview-sound')
                    assert sound.get_attribute('aria-label') == '取消静音'
                    sb, vb = sound.bounding_box(), image.bounding_box()
                    assert sb['width'] == 28 and sb['height'] == 28
                    assert abs(vb['x'] + vb['width'] - sb['x'] - sb['width'] - 10) < 1
                    assert abs(vb['y'] + vb['height'] - sb['y'] - sb['height'] - 10) < 1
                    # A focused thumbnail must survive the focus transfer on click.
                    thumb.focus()
                    before_time = image.evaluate('(v)=>v.currentTime')
                    sound.click()
                    page.wait_for_timeout(200)
                    assert card.is_visible()
                    assert sound.get_attribute('aria-label') == '静音'
                    assert image.evaluate('(v)=>!v.muted && !v.paused && v === lastPreviewVideo')
                    assert image.evaluate('(v)=>v.currentTime') >= before_time
                    sound.click()
                    assert image.evaluate('(v)=>v.muted')
                    # Reach the sound control via Tab and activate it with the keyboard.
                    thumb.focus()
                    page.keyboard.press('Tab')
                    assert sound.evaluate('(b)=>document.activeElement === b')
                    page.keyboard.press('Enter')
                    assert image.evaluate('(v)=>!v.muted')
                    page.keyboard.press('Space')
                    assert image.evaluate('(v)=>v.muted')
                    page.keyboard.press('Shift+Tab')
                    assert thumb.evaluate('(b)=>document.activeElement === b')
                    page.keyboard.press('Tab')
                    page.keyboard.press('Enter')
                    card.hover()
                    page.mouse.move(0, 0)
                    card.wait_for(state='hidden')
                    assert page.evaluate('lastPreviewVideo.paused && !lastPreviewVideo.hasAttribute("src")')
                    thumb.hover()
                    card.wait_for(state='visible')
                    assert image.evaluate('(v)=>v.muted')
                    image.evaluate('(v)=>window.lastPreviewVideo=v')

                else:
                    assert card.locator('.publish-preview-sound').count() == 0
                    page.wait_for_function('document.querySelector(".publish-preview-card img")?.naturalWidth > 0')
                assert image.evaluate('(e)=>getComputedStyle(e).borderRadius') == '20px'
                geometry = image.bounding_box()
                expected = 9/16 if kind == 'video' else 4/3 if kind == 'landscape' else 3/4
                assert abs(geometry['width']/geometry['height'] - expected) < 0.01
                assert geometry['width'] <= 320 and geometry['height'] <= 420
                cb = card.bounding_box()
                assert cb['x'] + cb['width'] < box['x']
                assert cb['y'] >= 0 and cb['y'] + cb['height'] <= 800
                page.keyboard.press('Escape')
                assert card.is_hidden()
                if kind == 'video':
                    assert page.evaluate('lastPreviewVideo.paused && !lastPreviewVideo.hasAttribute("src")')
            # Keyboard preview and close.
            thumb = page.locator('[data-publish-preview="portrait"]')
            thumb.focus()
            page.locator('.publish-preview-card').wait_for(state='visible')
            page.keyboard.press('Escape')
            assert page.locator('.publish-preview-card').is_hidden()
            # Same file path, newly loaded asset object must refresh the URL.
            before = thumb.locator('img').get_attribute('src')
            retained = page.evaluate('''() => {const button=document.querySelector('[data-publish-preview="portrait"]'), image=button.querySelector('img');renderTest("script", JSON.parse(JSON.stringify(testAssets)));return button.querySelector('img')===image;}''')
            assert retained, "same-source refresh retains the decoded thumbnail while updating"
            page.evaluate('WorkbenchPublishPreviews.whenReady()')
            assert thumb.locator('img').get_attribute('src') != before
            # Narrow viewport and bottom edge must keep the card within the window.
            page.set_viewport_size({'width': 400, 'height': 500})
            page.evaluate('document.querySelector(".publish-assets-panel").style.top="230px"')
            thumb.hover()
            page.locator('.publish-preview-card').wait_for(state='visible')
            cb = page.locator('.publish-preview-card').bounding_box()
            assert cb['x'] >= 0 and cb['y'] >= 0
            assert cb['x'] + cb['width'] <= 400 and cb['y'] + cb['height'] <= 500
            # Navigation hiding an ancestor dismisses the shared card.
            page.evaluate('document.querySelector(".publish-assets-panel").hidden=true')
            page.locator('.publish-preview-card').wait_for(state='hidden')
            page.evaluate('document.querySelector(".publish-assets-panel").hidden=false;renderTest("missing")')
            page.wait_for_function('document.querySelectorAll(".is-preview-error").length===3')
            assert thumb.inner_text().strip() == '预览不可用'
            # Empty selection clears all prior thumbnails; default generated cover loads.
            page.evaluate('renderTest("empty", null)')
            assert page.locator('[data-publish-preview] img').count() == 0
            assert page.locator('[data-publish-preview]:disabled').count() == 3
            for kind, ratio in [('portrait', 3/4), ('landscape', 4/3)]:
                placeholder = page.locator(f'[data-publish-preview="{kind}"] .publish-preview-placeholder')
                box = placeholder.bounding_box()
                assert abs(box['width']/box['height'] - ratio) < 0.01
                assert placeholder.evaluate('(e)=>getComputedStyle(e).borderRadius') == '7px'
            page.evaluate('WorkbenchPublishPreviews.render({accountId:"a",scriptId:"generated",assets:null,generated:[{imageUrl:"/generated.png"}]})')
            thumb.locator('img').wait_for()
            assert page.locator('[data-publish-preview="video"]').is_disabled()
            # A late response for the previous script must not restore stale thumbnails.
            delayed = []
            page.route('**/api/scripts/slow/**', lambda route: delayed.append(route))
            page.evaluate('renderTest("slow")')
            page.wait_for_timeout(100)
            assert delayed
            page.evaluate('renderTest("empty", null)')
            for route in delayed:
                route.fulfill(content_type='image/svg+xml', body='<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"/>')
            page.wait_for_timeout(100)
            assert page.locator('[data-publish-preview] img').count() == 0
            assert page.locator('.publish-preview-card').is_hidden()
            # Input associations/drop targets remain intact.
            assert page.locator('[data-publish-asset-kind]').count() == 3
            assert page.locator('label[for="publishVideoInput"] input[type="file"]').count() == 1
            browser.close()


def test_cold_video_preview_has_final_geometry_before_media_load():
    index = (ROOT / 'static/index.html').read_text()
    section = index.split('<section class="publish-assets-panel"', 1)[1].split('</section>', 1)[0]
    markup = '<section class="publish-assets-panel"' + section + '</section>'
    css = '\n'.join((ROOT / p).read_text() for p in ['ui-design-standard/apple-minimal.css', 'static/styles.css'])
    buffer = BytesIO()
    Image.new('RGB', (540, 960), '#52708f').save(buffer, format='JPEG')
    with sync_playwright() as playwright:
        for engine in (playwright.chromium, playwright.webkit):
            browser = engine.launch()
            page = browser.new_page(viewport={'width': 660, 'height': 700})
            page.route('**/api/**', lambda route: route.fulfill(content_type='image/jpeg', body=buffer.getvalue()))
            page.set_content('<base href="http://preview.test"><style>' + css + '</style><style>.publish-assets-panel{position:absolute;left:270px;top:240px;width:350px}</style>' + markup)
            page.add_script_tag(content=(ROOT / 'static/publish-previews.js').read_text())
            page.evaluate('WorkbenchPublishPreviews.render({accountId:"a",scriptId:"cold",assets:{video:{path:"cold.mp4"}}})')
            thumb = page.locator('[data-publish-preview="video"]')
            thumb.locator('img').wait_for()
            held = []
            page.route('**/api/scripts/cold/**', lambda route: held.append(route))
            # Neither the video nor its poster can finish loading during these opens.
            for _ in range(3):
                thumb.dispatch_event('focus')
                page.wait_for_timeout(100)
                box = page.locator('.publish-preview-card').bounding_box()
                assert abs(box['width'] - 236.25) < 1, (engine.name, box)
                assert abs(box['height'] - 420) < 1, (engine.name, box)
                assert box['x'] >= 8 and box['x'] + box['width'] < thumb.bounding_box()['x']
                page.keyboard.press('Escape')
            # Horizontal video tiles must match the 4:3 cover, even for a 16:9 source.
            wide = BytesIO()
            Image.new('RGB', (960, 540), '#52708f').save(wide, format='JPEG')
            page.route('**/api/scripts/wide/**', lambda route: route.fulfill(content_type='image/jpeg', body=wide.getvalue()))
            page.evaluate('WorkbenchPublishPreviews.render({accountId:"a",scriptId:"wide",assets:{video:{path:"wide.mp4"}}})')
            thumb.locator('img').wait_for()
            box = thumb.locator('img').bounding_box()
            assert box['width'] == 48 and box['height'] == 36
            page.route('**/*playback=true', lambda route: None)
            thumb.hover()
            card = page.locator('.publish-preview-card')
            card.wait_for(state='visible')
            vb = card.locator('video').bounding_box()
            sb = card.locator('.publish-preview-sound').bounding_box()
            assert abs(vb['width']/vb['height'] - 16/9) < 0.01
            assert abs(vb['x'] + vb['width'] - sb['x'] - sb['width'] - 10) < 1
            assert abs(vb['y'] + vb['height'] - sb['y'] - sb['height'] - 10) < 1
            browser.close()
