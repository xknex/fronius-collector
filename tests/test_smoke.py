"""Smoke tests — fast checks that don't require InfluxDB."""


def test_collector_module_imports():
    import importlib

    mod = importlib.import_module("collector_docker")
    assert mod is not None


def test_dashboard_app_imports():
    import importlib

    mod = importlib.import_module("dashboard.app")
    app = getattr(mod, "app", None)
    assert app is not None, "dashboard.app must expose `app`"
    paths = {r.path for r in app.routes}
    assert "/api/health" in paths, "Dashboard must expose /api/health route"