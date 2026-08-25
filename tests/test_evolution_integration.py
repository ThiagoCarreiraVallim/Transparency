"""Integração opcional com Evolution API real [integration].

PUULA sempre sem a Evolution rodando em EVOLUTION_API_URL (healthcheck GET /).
Com ela de pé, prova o ciclo HTTP real do client contra a instância local:
instância existe mas WhatsApp não pareado → sendText falha com erro claro
(tratado pelo worker), nunca exceção inesperada.
"""

import httpx
import pytest

from app.core.config import get_settings
from app.whatsapp.evolution_client import (
    EvolutionAPIError,
    EvolutionClient,
    EvolutionNotConfiguredError,
)


@pytest.fixture
def evolution_up() -> str:
    """URL da Evolution local; pula se não responder 2xx no GET /."""
    settings = get_settings()
    try:
        response = httpx.get(settings.evolution_api_url.rstrip("/") + "/", timeout=3)
    except httpx.HTTPError:
        pytest.skip(f"Evolution API indisponível em {settings.evolution_api_url}")
    if response.is_error:
        pytest.skip("Evolution API respondeu erro no healthcheck")
    return settings.evolution_api_url


@pytest.mark.integration
async def test_send_text_unpaired_instance_fails_clear_error(evolution_up):
    client = EvolutionClient(
        api_url=evolution_up,
        api_key=get_settings().evolution_api_key or "transparencia-local",
        instance=get_settings().evolution_instance,
    )
    # O comportamento de "erro rápido" só é determinístico com a instância
    # desconectada; em "connecting" (QR não escaneado) o sendText pode apenas
    # estourar o timeout — estado do ambiente, não do código.
    import httpx as _httpx

    async with _httpx.AsyncClient(timeout=5) as probe:
        estado = (
            await probe.get(
                f"{evolution_up}/instance/connectionState/{get_settings().evolution_instance}",
                headers={"apikey": get_settings().evolution_api_key or "transparencia-local"},
            )
        ).json()["instance"]["state"]
    if estado not in ("close", "disconnected"):
        await client.aclose()
        pytest.skip(f"instância em estado '{estado}' — teste depende de instância parada")

    try:
        await client.send_text("5566999999999@s.whatsapp.net", "smoke fase 5")
    except EvolutionAPIError as error:
        assert "sendText" in str(error)  # exceção clara, não crash genérico
    finally:
        await client.aclose()


@pytest.mark.integration
async def test_send_text_without_key_skips_network(evolution_up):
    client = EvolutionClient(api_url=evolution_up, api_key=None, instance="x")
    try:
        with pytest.raises(EvolutionNotConfiguredError):
            await client.send_text("5566999999999@s.whatsapp.net", "oi")
    finally:
        await client.aclose()
