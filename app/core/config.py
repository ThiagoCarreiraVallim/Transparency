"""Configurações da aplicação via variáveis de ambiente / .env."""

from functools import lru_cache
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["dev", "test", "prod"] = "dev"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    database_url: str = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"
    redis_url: str = "redis://localhost:6380/0"
    portal_api_url: str = "https://www.gp.srv.br/transparencia_sinop/servlet/api_consulta"
    scraper_rate_limit_seconds: float = 0.35
    # A API do portal pode levar >90s em meses grandes (UG=1); 30s estourava
    # as 3 tentativas de retry no backfill.
    scraper_timeout_seconds: float = 180.0
    scraper_enabled: bool = False
    # Loop do agente: perguntas abertas podem precisar de várias rodadas
    agent_timeout_segundos: float = 180.0
    admin_api_key: str | None = None

    # Agente IA (Fase 4) via OpenRouter (API compatível com OpenAI SDK)
    openrouter_api_key: str | None = None
    llm_model: str = "openai/gpt-4o-mini"
    agent_max_tool_calls: int = 6
    # Conexão read-only dedicada do agente; se None, usa database_url com WARNING.
    agent_database_url: str | None = None

    # WhatsApp via Evolution API (Fase 5)
    evolution_api_url: str = "http://localhost:8081"
    evolution_api_key: str | None = None
    evolution_instance: str = "transparencia"
    whatsapp_webhook_secret: str | None = None
    public_base_url: str = "http://localhost:8000"
    whatsapp_grupos: bool = False
    # Lista separada por vírgula de números (com ou sem @s.whatsapp.net).
    # Vazio = responde a todos. Números fora da lista são ignorados silenciosamente.
    whatsapp_numeros_permitidos: str = "556699685018"
    whatsapp_debounce_segundos: float = 3.0
    whatsapp_rate_limit_por_minuto: int = 8
    whatsapp_rate_limit_global_por_minuto: int = 60

    @field_validator("admin_api_key", "whatsapp_webhook_secret")
    @classmethod
    def _normalize_secret(cls, v: str | None) -> str | None:
        """Segredo só de espaços é tratado como ausente (não habilita acesso trivial)."""
        if v is not None and not v.strip():
            return None
        return v

    @model_validator(mode="after")
    def _fail_fast_production(self) -> "Settings":
        """Em produção, recursos críticos exigem configuração explícita.

        Evita o pior cenário de cada ausência: admin sem chave (rotas abertas),
        agente sem role read-only dedicada (usaria credencial owner), webhook
        WhatsApp sem segredo (inseguro/morto) e LLM desconfigurado.
        """
        if self.app_env != "prod":
            return self
        faltando = [
            nome
            for nome, valor in (
                ("ADMIN_API_KEY", self.admin_api_key),
                ("AGENT_DATABASE_URL", self.agent_database_url),
                ("WHATSAPP_WEBHOOK_SECRET", self.whatsapp_webhook_secret),
                ("OPENROUTER_API_KEY", self.openrouter_api_key),
            )
            if not valor
        ]
        if faltando:
            raise ValueError("APP_ENV=prod exige as variáveis: " + ", ".join(faltando))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
