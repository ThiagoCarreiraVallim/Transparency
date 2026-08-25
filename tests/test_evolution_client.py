"""Testes herméticos do EvolutionClient (httpx.MockTransport, sem rede)."""

import json

import httpx
import pytest

from app.whatsapp.evolution_client import (
    EvolutionAPIError,
    EvolutionClient,
    EvolutionNotConfiguredError,
)

JID = "5566991234567@s.whatsapp.net"


def _make_client(api_key: str | None, handler) -> EvolutionClient:
    """Client apontando a um MockTransport (nunca sai da máquina)."""
    return EvolutionClient(
        "http://evo.test",
        api_key,
        "transparencia",
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


async def test_send_text_ok_builds_url_header_body():
    capturado: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        capturado["url"] = str(request.url)
        capturado["apikey"] = request.headers.get("apikey")
        capturado["body"] = json.loads(request.content)
        return httpx.Response(200, json={"key": {"id": "MSG-1"}})

    client = _make_client("chave-secreta", handler)
    resposta = await client.send_text(JID, "olá!")

    assert resposta == {"key": {"id": "MSG-1"}}
    assert capturado["url"] == "http://evo.test/message/sendText/transparencia"
    assert capturado["apikey"] == "chave-secreta"
    assert capturado["body"]["number"] == JID
    assert capturado["body"]["text"] == "olá!"
    await client.aclose()


async def test_send_text_4xx_error_raises_clear_exception():
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "Unauthorized"})

    client = _make_client("chave-errada", handler)
    with pytest.raises(EvolutionAPIError, match="401"):
        await client.send_text(JID, "oi")
    await client.aclose()


async def test_missing_api_key_raises_before_requesting():
    chamou = False

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal chamou
        chamou = True
        return httpx.Response(200)

    client = _make_client(None, handler)
    with pytest.raises(EvolutionNotConfiguredError, match="EVOLUTION_API_KEY"):
        await client.send_text(JID, "oi")
    assert not chamou  # falha cedo: nenhuma requisição saiu
    await client.aclose()
