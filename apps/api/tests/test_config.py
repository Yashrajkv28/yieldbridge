from pydantic import SecretStr

from yieldbridge_api.config import AppSettings


def test_settings_defaults_require_no_ai_key() -> None:
    settings = AppSettings(_env_file=None)

    assert settings.environment == "local"
    assert settings.database_url_value.startswith("sqlite")
    assert settings.gemini_enabled is False
    assert settings.gemini_api_key.get_secret_value() == ""
    assert settings.simulator_service_token.get_secret_value() == ""


def test_secret_settings_are_masked_in_repr() -> None:
    settings = AppSettings(
        _env_file=None,
        database_url="postgresql+psycopg://user:secret-password@db/yieldbridge",
        simulator_service_token=SecretStr("service-secret"),
        gemini_api_key=SecretStr("gemini-secret"),
    )

    rendered = repr(settings)
    assert "secret-password" not in rendered
    assert "service-secret" not in rendered
    assert "gemini-secret" not in rendered
