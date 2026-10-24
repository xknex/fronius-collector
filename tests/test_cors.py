"""Tests for the dashboard's CORS configuration.

The dashboard previously used allow_origins=["*"] together with
allow_credentials=True. That combination is invalid per the CORS spec:
browsers reject a wildcard origin on a credentialed request, and the
server was sending both headers at once.

The dashboard serves its own frontend from the same origin, so CORS is
only needed for explicitly listed origins.
"""

import os


def _cors_kwargs():
    """Reconstruct the CORS kwargs the app was built with.

    Starlette 0.27 stores them in Middleware.options; older/newer versions
    use Middleware.kwargs. Support both.
    """
    import dashboard.app as app_mod

    for mw in app_mod.app.user_middleware:
        if mw.cls.__name__ == "CORSMiddleware":
            opts = getattr(mw, "options", None)
            if opts is None:
                opts = getattr(mw, "kwargs", None)
            assert opts is not None, "could not read CORS options from the middleware"
            return opts
    raise AssertionError("CORSMiddleware is not configured on the dashboard app")


def test_cors_does_not_use_wildcard_origin():
    """A wildcard origin cannot be combined with credentials."""
    kwargs = _cors_kwargs()

    assert kwargs["allow_origins"] != ["*"], (
        "allow_origins must not be a wildcard; it must list explicit origins"
    )


def test_cors_credentials_are_not_enabled_with_wildcard():
    """The invalid combination must not reappear."""
    kwargs = _cors_kwargs()

    if kwargs.get("allow_credentials"):
        assert kwargs["allow_origins"] != ["*"], (
            "allow_credentials=True with allow_origins=['*'] is invalid per the CORS spec"
        )


def test_cors_origin_list_is_configurable_and_has_a_default():
    """Origins come from CORS_ORIGINS and default to the dashboard's own origin."""
    kwargs = _cors_kwargs()

    origins = kwargs["allow_origins"]
    assert origins, "at least one origin must be allowed"
    assert all(isinstance(o, str) for o in origins), "origins must be strings"
    assert "*" not in origins


def test_cors_origins_env_var_is_parsed():
    """CORS_ORIGINS is a comma-separated list."""
    os.environ["CORS_ORIGINS"] = "http://a.lan:8080, http://b.lan:8080"

    try:
        import importlib

        import dashboard.app as app_mod

        importlib.reload(app_mod)
        for mw in app_mod.app.user_middleware:
            if mw.cls.__name__ == "CORSMiddleware":
                opts = getattr(mw, "options", None) or getattr(mw, "kwargs", None)
                assert opts["allow_origins"] == [
                    "http://a.lan:8080",
                    "http://b.lan:8080",
                ]
                break
        else:
            raise AssertionError("CORSMiddleware is not configured")
    finally:
        os.environ.pop("CORS_ORIGINS", None)
