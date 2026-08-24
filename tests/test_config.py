"""Testes das Settings (fail-fast de produção)."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_prod_without_required_vars_raises():
    with pytest.raises(ValidationError, match="APP_ENV=prod exige"):
        Settings(
            app_env="prod",
            _env_file=None,  # type: ignore[call-arg]
        )


def test_prod_with_all_vars_passes():
    settings = Settings(
        app_env="prod",
        admin_api_key="chave",
        agent_database_url="postgresql+asyncpg://agente_ro:x@localhost/db",
        whatsapp_webhook_secret="segredo",
        openrouter_api_key="sk-or",
        _env_file=None,  # type: ignore[call-arg]
    )
    assert settings.app_env == "prod"


def test_whitespace_only_secret_becomes_none():
    settings = Settings(
        whatsapp_webhook_secret="   ",
        _env_file=None,  # type: ignore[call-arg]
    )
    assert settings.whatsapp_webhook_secret is None


def test_dev_does_not_require_production_vars():
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.admin_api_key is None
