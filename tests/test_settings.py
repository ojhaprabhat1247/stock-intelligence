import pytest

import app.config.settings as settings_module
from app.config.settings import AngelOneSettings


def test_angel_settings_load_from_environment(monkeypatch):
    monkeypatch.setenv("ANGEL_API_KEY", "api")
    monkeypatch.setenv("ANGEL_CLIENT_CODE", "client")
    monkeypatch.setenv("ANGEL_MPIN", "1234")
    monkeypatch.setenv("ANGEL_TOTP_SECRET", "ABCDEFG")

    settings = AngelOneSettings.from_env()

    assert settings.api_key == "api"
    assert settings.client_code == "client"
    assert settings.mpin == "1234"
    assert settings.totp_secret == "ABCDEFG"


def test_angel_settings_reject_missing_environment(monkeypatch):
    # Prevent the developer's real .env file from being loaded in this test.
    monkeypatch.setattr(
        settings_module,
        "load_dotenv",
        lambda *args, **kwargs: False,
    )

    for key in (
        "ANGEL_API_KEY",
        "ANGEL_CLIENT_CODE",
        "ANGEL_MPIN",
        "ANGEL_TOTP_SECRET",
    ):
        monkeypatch.delenv(key, raising=False)

    with pytest.raises(
        ValueError,
        match="Missing Angel One configuration",
    ):
        AngelOneSettings.from_env()