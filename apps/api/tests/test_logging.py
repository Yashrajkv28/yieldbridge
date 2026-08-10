import json
import logging

from yieldbridge_api.logging_config import JsonFormatter, configure_logging


def test_json_logging_redacts_secrets_and_bearer_values() -> None:
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="request used Bearer top-secret-bearer",
        args=(),
        exc_info=None,
    )
    record.authorization = "Bearer header-secret"
    record.context = {
        "gemini_api_key": "gemini-secret",
        "nested": {"password": "database-secret", "safe": "visible"},
    }

    rendered = JsonFormatter().format(record)
    payload = json.loads(rendered)

    assert "top-secret-bearer" not in rendered
    assert "header-secret" not in rendered
    assert "gemini-secret" not in rendered
    assert "database-secret" not in rendered
    assert payload["context"]["authorization"] == "[REDACTED]"
    assert payload["context"]["context"]["nested"]["safe"] == "visible"


def test_uvicorn_loggers_use_root_json_handler_without_plaintext_handlers() -> None:
    configure_logging("INFO")

    root = logging.getLogger()
    assert len(root.handlers) == 1
    assert isinstance(root.handlers[0].formatter, JsonFormatter)
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(logger_name)
        assert uvicorn_logger.handlers == []
        assert uvicorn_logger.propagate is True
    assert logging.getLogger("uvicorn.access").disabled is True


def test_json_logging_redacts_websocket_and_http_query_credentials() -> None:
    secret_values = ("ws-ticket-value", "access-token-value", "provider-key-value")
    record = logging.LogRecord(
        name="uvicorn.error",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='WebSocket /api/v1/ws?ticket=%s&token=%s&api_key=%s [accepted]',
        args=secret_values,
        exc_info=None,
    )

    rendered = JsonFormatter().format(record)
    payload = json.loads(rendered)

    for secret in secret_values:
        assert secret not in rendered
    assert payload["message"] == (
        "WebSocket /api/v1/ws?ticket=[REDACTED]&token=[REDACTED]"
        "&api_key=[REDACTED] [accepted]"
    )
