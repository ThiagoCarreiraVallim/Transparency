"""Cliente REST da Evolution API (envio de text no WhatsApp).

Singleton criado sob demanda das settings e fechado no shutdown do lifespan
(mesmo padrão da engine do agente). Sem ``evolution_api_key`` os métodos
levantam :class:`EvolutionNotConfiguredError` — o worker converte isso em
mensagem amigável, nunca em crash.
"""

import logging
from typing import Any

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 15.0


class EvolutionNotConfiguredError(RuntimeError):
    """EVOLUTION_API_KEY ausente: envio pelo WhatsApp indisponível."""


class EvolutionAPIError(RuntimeError):
    """Evolution API respondeu erro (status não-2xx) ou falhou a requisição."""


class EvolutionClient:
    """Wrapper httpx async dos endpoints usados (hoje só sendText)."""

    def __init__(
        self,
        api_url: str,
        api_key: str | None,
        instance: str,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_url = api_url.rstrip("/")
        self._api_key = api_key
        self._instance = instance
        self._http = http or httpx.AsyncClient(timeout=TIMEOUT_SECONDS)

    async def send_text(self, number_jid: str, text: str) -> dict[str, Any]:
        """Envia text para um JID; erro HTTP vira exceção clara."""
        if not self._api_key:
            raise EvolutionNotConfiguredError(
                "EVOLUTION_API_KEY não configurada. Defina a variável de ambiente "
                "(ou .env) para enviar mensagens."
            )
        try:
            response = await self._http.post(
                f"{self._api_url}/message/sendText/{self._instance}",
                headers={"apikey": self._api_key},
                json={"number": number_jid, "text": text, "linkPreview": False},
            )
        except httpx.HTTPError as error:
            raise EvolutionAPIError(f"Falha de rede falando com a Evolution API: {error}") from error
        if response.is_error:
            raise EvolutionAPIError(
                f"sendText respondeu {response.status_code}: {response.text[:200]}"
            )
        try:
            return response.json()
        except ValueError as error:
            raise EvolutionAPIError("sendText respondeu 2xx com corpo não-JSON") from error

    async def aclose(self) -> None:
        """Fecha o cliente httpx subjacente."""
        await self._http.aclose()


_client: EvolutionClient | None = None


def get_client() -> EvolutionClient:
    """Cliente singleton das settings (criado na 1ª chamada)."""
    global _client
    if _client is None:
        settings = get_settings()
        _client = EvolutionClient(
            api_url=settings.evolution_api_url,
            api_key=settings.evolution_api_key,
            instance=settings.evolution_instance,
        )
    return _client


async def close_evolution_client() -> None:
    """Descarta o cliente singleton (shutdown/testes)."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
