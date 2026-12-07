"""Native EventSource recovery using isolated route responses; no HTTP server."""
import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from playwright.async_api import async_playwright

from app.plugins.events import EventHub, build_router


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_paused_events_retry_and_resume_without_reload(engine):
    async def scenario():
        hub = EventHub()
        hub.pause()
        attempts = []
        documents = []
        unexpected = []
        with patch('app.plugins.events.hub', hub):
            endpoint = build_router(SimpleNamespace(
                account_dependency=lambda: None, account_id='isolated'
            )).routes[0].endpoint
            async with async_playwright() as pw:
                browser = await getattr(pw, engine).launch()
                try:
                    page = await browser.new_page(service_workers='block')

                    async def serve(route):
                        url = route.request.url
                        if url == 'http://restart-events.invalid/':
                            documents.append(url)
                            await route.fulfill(content_type='text/html', body='<html><body>Isolated SSE fixture</body></html>')
                        elif url == 'http://restart-events.invalid/api/plugin-events':
                            paused = not hub.accepting
                            attempts.append(paused)
                            try:
                                response = await endpoint()
                            except HTTPException as exc:
                                await route.fulfill(status=exc.status_code, body=str(exc.detail))
                                return
                            if paused:
                                body = response.body
                                assert hub.subscribers == {}
                            else:
                                # Fulfill a finite snapshot of the real ready stream.
                                stream = response.body_iterator
                                try:
                                    body = await stream.__anext__()
                                finally:
                                    await stream.aclose()
                            await route.fulfill(status=response.status_code,
                                                headers=dict(response.headers), body=body)
                        else:
                            unexpected.append(url)
                            await route.abort()

                    await page.route('**/*', serve)
                    await page.goto('http://restart-events.invalid/')
                    await page.evaluate("""() => {
                        window.readyCount = 0;
                        window.errors = [];
                        window.source = new EventSource('/api/plugin-events');
                        window.originalSource = window.source;
                        source.addEventListener('ready', () => readyCount++);
                        source.onerror = () => errors.push(source.readyState);
                    }""")
                    # A second paused request proves native retry survives the response.
                    await page.wait_for_function('errors.length >= 2', timeout=6000)
                    assert len(attempts) >= 2 and all(attempts)
                    assert hub.subscribers == {}
                    assert await page.evaluate('errors.every(state => state === EventSource.CONNECTING)')
                    hub.resume()
                    await page.wait_for_function('readyCount === 1', timeout=6000)
                    assert attempts[-1] is False
                    assert await page.evaluate('source === originalSource')
                    assert len(documents) == 1
                    assert unexpected == []
                    await page.evaluate('source.close()')
                    assert hub.subscribers == {}
                finally:
                    await browser.close()
    asyncio.run(scenario())
