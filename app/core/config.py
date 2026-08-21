"""Configurações da aplicação via variáveis de ambiente / .env."""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["dev", "test", "prod"] = "dev"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    database_url: str = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"
    redis_url: str = "redis://localhost:6380/0"
    portal_api_url: str = "https://www.gp.srv.br/transparencia_sinop/servlet/api_consulta"
    scraper_rate_limit_seconds: float = 0.35
    scraper_timeout_seconds: float = 30.0
    scraper_enabled: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
