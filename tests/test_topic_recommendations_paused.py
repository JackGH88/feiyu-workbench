"""Product pause blocks all recommendation traffic without touching stored state."""
import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from app.topic_recommendation_routes import build_router
from app.topic_recommendation_runtime import TopicRecommendationRuntime


def test_all_registered_routes_are_paused_before_accessing_runtime():
    async def check():
        runtime = Mock()
        api = FastAPI()
        router = build_router(runtime)
        api.include_router(router)
        async with AsyncClient(transport=ASGITransport(app=api), base_url='http://test') as client:
            for route in router.routes:
                path = route.path
                for name in route.param_convertors:
                    path = path.replace('{' + name + '}', 'test')
                for method in route.methods:
                    response = await client.request(method, path, params={'accountId': 'a'}, json={
                        'accountId': 'a', 'title': 'test', 'saved': True,
                        'aiEnabled': True, 'aiDailyTime': '10:30', 'sources': {},
                    })
                    assert response.status_code == 503, (method, path, response.text)
                    assert response.json()['detail']['code'] == 'topic_recommendations_paused'
        assert runtime.mock_calls == []
    asyncio.run(check())


def test_schedule_recovery_and_direct_run_do_not_touch_host_or_store():
    async def check():
        host = Mock(side_effect=AssertionError('paused code must not read or mutate state'))
        runtime = TopicRecommendationRuntime(host)
        await runtime.schedule()
        await runtime.run('a', 'reconcile')
        try:
            await runtime.start('a')
        except HTTPException as exc:
            assert exc.status_code == 503
        else:
            raise AssertionError('start must reject while paused')
        assert runtime.jobs == {}
        host.assert_not_called()
    asyncio.run(check())


def test_legacy_generation_endpoints_are_paused():
    async def check():
        from app.main import generate_monitor_recommendations, refresh_radar_recommendation
        for call in (lambda: generate_monitor_recommendations('a'),
                     lambda: refresh_radar_recommendation(SimpleNamespace(accountId='a'))):
            try:
                await call()
            except HTTPException as exc:
                assert exc.status_code == 503
                assert exc.detail['code'] == 'topic_recommendations_paused'
            else:
                raise AssertionError('legacy endpoint must reject')
    asyncio.run(check())


def test_production_frontend_does_not_load_recommendation_module():
    markup = Path('static/index.html').read_text()
    assert 'data-workspace-module="topicRecommendations"' not in markup
    assert 'id="topicRecommendationsContent"' not in markup
    assert '/static/topic-recommendations.js' not in markup
    assert '/static/topic-recommendations.css' not in markup
    assert '"topicRecommendationsModule"' not in Path('static/app.js').read_text()
    assert 'topicRecommendations' not in Path('static/onboarding.js').read_text()
