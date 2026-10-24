"""Regression tests for secret redaction in log output.

The collector dumps its whole config dict at startup when running verbose.
That dict carries the raw InfluxDB admin token, which has been landing in
a world-readable log file on every restart. These tests pin the redaction
so the token can never be printed again.
"""

import copy


def _config_with_token(token: str = "SUPER_SECRET_TOKEN_VALUE") -> dict:
    return {
        "inverter": {
            "host": "192.168.178.54",
            "use_https": False,
            "verify_ssl": False,
            "device_id": 1,
        },
        "influxdb": {
            "url": "http://influxdb2:8086",
            "token": token,
            "org": "org",
            "bucket": "fronius",
        },
        "polling": {"interval": 10},
        "tags": {"source": "SymoGEN24", "site": "home"},
    }


def test_redact_config_masks_the_influx_token():
    """The token must not survive redaction in any form."""
    import collector_docker

    redacted = collector_docker.redact_config(_config_with_token())

    assert redacted["influxdb"]["token"] != "SUPER_SECRET_TOKEN_VALUE"
    assert "SUPER_SECRET_TOKEN_VALUE" not in str(redacted)


def test_redact_config_does_not_mutate_the_original():
    """Redaction must not destroy the live config -- the collector still
    needs the real token to talk to InfluxDB."""
    import collector_docker

    original = _config_with_token()
    collector_docker.redact_config(original)

    assert original["influxdb"]["token"] == "SUPER_SECRET_TOKEN_VALUE"


def test_redact_config_keeps_non_secret_fields_readable():
    """Redaction must not make the log useless for debugging."""
    import collector_docker

    redacted = collector_docker.redact_config(_config_with_token())

    assert redacted["influxdb"]["url"] == "http://influxdb2:8086"
    assert redacted["influxdb"]["bucket"] == "fronius"
    assert redacted["inverter"]["host"] == "192.168.178.54"
    assert redacted["tags"]["site"] == "home"


def test_redact_config_handles_missing_or_partial_config():
    """Must not raise on an unexpected config shape."""
    import collector_docker

    assert collector_docker.redact_config({}) == {}
    assert collector_docker.redact_config({"influxdb": {}})["influxdb"] == {}


def test_no_secret_is_printed_by_load_config_from_env(capsys, monkeypatch):
    """End-to-end: load_config_from_env() must not write the token to stdout."""
    import collector_docker

    secret = "END_TO_END_SECRET_TOKEN"
    monkeypatch.setenv("INFLUX_TOKEN", secret)
    monkeypatch.setenv("INFLUX_URL", "http://influxdb2:8086")

    cfg = collector_docker.load_config_from_env()

    captured = capsys.readouterr()
    assert secret not in captured.out
    assert secret not in captured.err
    # ...but the returned config still carries the real token.
    assert cfg["influxdb"]["token"] == secret
