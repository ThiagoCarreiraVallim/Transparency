"""Testes herméticos do POST /api/agent/chat (503 sem key, fake → 200, rate-limit)."""

from uuid import uuid4

from app.core.config import get_settings


def test_chat_without_key_returns_503_generic_message(client, monkeypatch):
    """Motivo real (falta de key) fica no log; público recebe mensagem genérica."""
    monkeypatch.setattr(get_settings(), "openrouter_api_key", None)

    resposta = client.post(
        "/api/agent/chat",
        json={"mensagem": "quanto foi pago em 2024?", "chat_id": "ep-503"},
    )

    assert resposta.status_code == 503
    assert resposta.json()["detail"] == "Serviço temporariamente indisponível. Tente mais tarde."
    assert "OPENROUTER" not in resposta.json()["detail"]


def test_chat_with_fake_agent_returns_200(client, monkeypatch):
    async def fake_agent(mensagem: str, chat_id: str, cliente=None) -> str:
        return f"eco ({chat_id}): {mensagem}"

    monkeypatch.setattr("app.api.routes.agente.respond", fake_agent)

    resposta = client.post("/api/agent/chat", json={"mensagem": "olá, quanto gastamos?"})

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert set(corpo) == {"resposta"}
    assert corpo["resposta"].startswith("eco (web-")


def test_chat_validates_message_length(client):
    assert client.post("/api/agent/chat", json={"mensagem": ""}).status_code == 422
    assert client.post("/api/agent/chat", json={"mensagem": "x" * 2001}).status_code == 422


def test_chat_rate_limit_per_chat_id(client, monkeypatch):
    async def fake_agent(mensagem: str, chat_id: str, cliente=None) -> str:
        return "ok"

    monkeypatch.setattr("app.api.routes.agente.respond", fake_agent)
    chat_id = f"rl-{uuid4().hex[:8]}"
    carga = {"mensagem": "pergunta", "chat_id": chat_id}

    for _ in range(10):
        assert client.post("/api/agent/chat", json=carga).status_code == 200
    estourada = client.post("/api/agent/chat", json=carga)
    assert estourada.status_code == 429

    outro_chat = {**carga, "chat_id": f"{chat_id}-b"}
    assert client.post("/api/agent/chat", json=outro_chat).status_code == 200


def test_chat_id_wa_namespace_reserved(client):
    """R1 (auditoria F5): REST não pode escrever no histórico do WhatsApp."""
    resposta = client.post(
        "/api/agent/chat",
        json={
            "mensagem": "injeção",
            "chat_id": "wa:5566991234567@s.whatsapp.net",
        },
    )
    assert resposta.status_code == 422
