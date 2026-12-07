"""The diagnostic route is additive and never slows lightweight health checks."""
import asyncio
from unittest.mock import patch
from app import main


def test_dependency_route_reports_missing_capabilities():
    expected={'schemaVersion':1,'ok':False,'status':'degraded','dependencies':{'chrome':{'ok':False}}}
    with patch('app.dependency_diagnostics.collect', return_value=expected) as collect:
        result=asyncio.run(main.dependency_diagnostics())
    assert result == expected
    collect.assert_called_once_with(main.PROJECT_ROOT)


def test_health_does_not_execute_dependency_probes():
    with patch('app.dependency_diagnostics.collect') as collect:
        result=asyncio.run(main.health())
    collect.assert_not_called()
    assert 'runningVersion' in result
    assert 'plugins' in result
