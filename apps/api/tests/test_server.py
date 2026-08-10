from __future__ import annotations

from yieldbridge_api import server
from yieldbridge_api.config import AppSettings


def test_server_preserves_json_logging_and_disables_access_log(monkeypatch) -> None:
    captured: dict[str, object] = {}
    settings = AppSettings(_env_file=None, api_host="127.0.0.1", api_port=8123)
    monkeypatch.setattr(server, "get_settings", lambda: settings)
    monkeypatch.setattr(server, "configure_logging", lambda level: captured.update(level=level))
    monkeypatch.setattr(server.uvicorn, "run", lambda app, **kwargs: captured.update(app=app, **kwargs))

    server.main()

    assert captured == {
        "level": "INFO",
        "app": "yieldbridge_api.main:app",
        "host": "127.0.0.1",
        "port": 8123,
        "access_log": False,
        "log_config": None,
    }
