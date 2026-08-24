"""Cliente LLM via OpenRouter (API compatível com OpenAI SDK)."""

import logging

from openai import AsyncOpenAI

from app.core.config import get_settings

logger = logging.getLogger(__name__)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


class AgentNotConfiguredError(RuntimeError):
    """OPENROUTER_API_KEY ausente: agente não pode operar."""


def create_client(api_key: str | None = None) -> AsyncOpenAI:
    """Cria o cliente async apontando ao OpenRouter; exige chave configurada."""
    settings = get_settings()
    key = api_key or settings.openrouter_api_key
    if not key:
        raise AgentNotConfiguredError(
            "OPENROUTER_API_KEY não configurada. Defina a variável de ambiente "
            "(ou .env) para habilitar o agente."
        )
    return AsyncOpenAI(
        base_url=OPENROUTER_BASE_URL,
        api_key=key,
        default_headers={"X-Title": "Transparencia Sinop"},
    )
