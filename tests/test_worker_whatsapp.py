"""Testes herméticos do worker WhatsApp: debounce, fallbacks e rate limit.

Agente, cliente Evolution e Redis são falsos (fakeredis); nada sai da máquina.
"""

import asyncio

import fakeredis.aioredis
import pytest

from app.agent.llm import AgentNotConfiguredError
from app.whatsapp import worker
from app.whatsapp.rate_limit import RedisRateLimiter
from app.whatsapp.webhook import IncomingMessage

JID = "5566991234567@s.whatsapp.net"
CHAT = f"wa:{JID}"


class FakeEvolutionClient:
    """Grava envios; nunca toca a rede."""

    def __init__(self) -> None:
        self.sent_messages: list[tuple[str, str]] = []

    async def send_text(self, numero_jid: str, text: str) -> None:
        self.sent_messages.append((numero_jid, text))


@pytest.fixture
async def fake_redis():
    cliente = fakeredis.aioredis.FakeRedis(decode_responses=True)
    yield cliente
    await cliente.aclose()


@pytest.fixture
async def running_worker(monkeypatch, fake_redis):
    """Worker real com Redis falso; devolve os espiões de agente/envio."""
    settings_state = {"resposta": "resposta do agente", "erro": None}
    agent_calls: list[tuple[str, str]] = []
    fake_client = FakeEvolutionClient()

    async def fake_agent(text: str, chat_id: str, cliente=None) -> str:
        agent_calls.append((text, chat_id))
        if settings_state["erro"] is not None:
            raise settings_state["erro"]
        return settings_state["resposta"]

    monkeypatch.setattr(worker, "respond", fake_agent)
    monkeypatch.setattr(worker, "get_client", lambda: fake_client)
    monkeypatch.setattr(worker, "_limiter", RedisRateLimiter(fake_redis))
    monkeypatch.setattr(worker.get_settings(), "whatsapp_debounce_segundos", 0.05)

    await worker.start_worker()
    try:
        yield {
            "chamadas": agent_calls,
            "envios": fake_client.sent_messages,
            "estado": settings_state,
        }
    finally:
        await worker.stop_worker()


async def _msg(text: str) -> IncomingMessage:
    return IncomingMessage(number_jid=JID, text=text, chat_id=CHAT)


async def test_debounce_joins_two_messages_into_single_agent_call(
    running_worker,
):
    """Duas mensagens dentro da janela viram UMA chamada com texts unidos."""
    await worker.enqueue(await _msg("primeira"))
    await asyncio.sleep(0.02)  # ainda dentro da janela (0.05s)
    await worker.enqueue(await _msg("segunda"))

    await asyncio.sleep(0.3)  # janela + folga p/ processamento

    assert len(running_worker["chamadas"]) == 1
    text, chat_id = running_worker["chamadas"][0]
    assert text == "primeira\nsegunda"
    assert chat_id == CHAT
    assert running_worker["envios"] == [(JID, "resposta do agente")]


async def test_messages_from_different_chats_do_not_mix(running_worker):
    outro = IncomingMessage(number_jid="5511@s.whatsapp.net", text="x", chat_id="wa:5511")
    await worker.enqueue(await _msg("do chat 1"))
    await worker.enqueue(outro)

    await asyncio.sleep(0.3)

    texts = {chat for _, chat in running_worker["chamadas"]}
    assert texts == {CHAT, "wa:5511"}
    assert all(jid in {JID, "5511@s.whatsapp.net"} for jid, _ in running_worker["envios"])


async def test_agent_config_error_sends_unavailable_message(running_worker):
    running_worker["estado"]["erro"] = AgentNotConfiguredError("sem OPENROUTER_API_KEY")

    await worker.process_batched_message(CHAT, JID, "oi")

    assert running_worker["chamadas"] == [("oi", CHAT)]  # agente chamado e falhou
    assert running_worker["envios"] == [(JID, worker.UNAVAILABLE_MESSAGE)]


async def test_unexpected_agent_error_sends_generic_fallback(running_worker):
    running_worker["estado"]["erro"] = RuntimeError("boom")

    await worker.process_batched_message(CHAT, JID, "oi")

    assert len(running_worker["envios"]) == 1
    destination, text = running_worker["envios"][0]
    assert destination == JID
    assert text == worker.WHATSAPP_FALLBACK


async def test_rate_limit_exceeded_sends_single_warning(running_worker, monkeypatch, fake_redis):
    """Limite 1/min: 2ª msg em diante recebe o aviso, mas só UMA vez."""
    monkeypatch.setattr(worker.get_settings(), "whatsapp_rate_limit_por_minuto", 1)

    await worker.process_batched_message(CHAT, JID, "msg 1")  # passa
    await worker.process_batched_message(CHAT, JID, "msg 2")  # excede → aviso
    await worker.process_batched_message(CHAT, JID, "msg 3")  # excede → silencioso

    warnings_sent = [t for _, t in running_worker["envios"] if t == worker.RATE_LIMIT_MESSAGE]
    responses = [t for _, t in running_worker["envios"] if t != worker.RATE_LIMIT_MESSAGE]
    assert len(warnings_sent) == 1
    assert responses == ["resposta do agente"]  # só a 1ª chegou ao agente
    assert len(running_worker["chamadas"]) == 1
    assert await fake_redis.ttl(f"rl:aviso:{CHAT}") > 0


async def test_response_truncated_at_4000_chars(running_worker):
    running_worker["estado"]["resposta"] = "a" * 4500

    await worker.process_batched_message(CHAT, JID, "pergunta grande")

    assert running_worker["envios"][0][1] == "a" * 4000


async def test_full_queue_discards_without_blocking(monkeypatch):
    from app.whatsapp import worker
    from app.whatsapp.webhook import IncomingMessage

    monkeypatch.setattr(worker, "queue", __import__("asyncio").Queue(maxsize=1))
    msg = IncomingMessage(number_jid=JID, text="oi", chat_id=CHAT)
    assert await worker.enqueue(msg) is True
    assert await worker.enqueue(msg) is False  # fila cheia → descarta


def test_mask_jid_obfuscates_number():
    masked = worker._mask_jid("wa:5566991234567@s.whatsapp.net")
    assert "5566991234567" not in masked
    assert "91234" not in masked
    assert masked.startswith("wa:")
