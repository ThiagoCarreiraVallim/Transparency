"""Testes [UNIT] do loop do agente (LLM falso injetado) + smoke real opcional.

O smoke real [integration] só roda com OPENROUTER_API_KEY no ambiente e usa o
Postgres 5433; sem chave, pula graciosamente (CI nunca falha por ele).
"""

import asyncio
import json
import os
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.agent.agent import FALLBACK_RESPONSE, respond
from app.agent.llm import AgentNotConfiguredError
from app.agent.tools import close_agent_engine
from app.core.config import get_settings
from app.models.conversa import ConversationMessage

URL_AGENTE_RO = "postgresql+asyncpg://agente_ro:agente_ro_local@localhost:5433/transparency"
URL_ESCRITA = "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency"


class ConversationMemory:
    """Substituto monkeypatchável da persistência de histórico."""

    def __init__(self):
        self.mensagens: list[tuple[str, str, str]] = []

    async def salvar(self, chat_id: str, papel: str, conteudo: str) -> None:
        self.mensagens.append((chat_id, papel, conteudo))

    async def carregar(self, chat_id: str) -> list[dict[str, str]]:
        papel_api = {"usuario": "user", "agente": "assistant"}
        return [
            {"role": papel_api[papel], "content": conteudo}
            for cid, papel, conteudo in self.mensagens
            if cid == chat_id
        ][-12:]


def _tool_call(name: str, arguments_json: str, id: str = "call_1"):
    return SimpleNamespace(id=id, function=SimpleNamespace(name=name, arguments=arguments_json))


def _response(content=None, tool_calls=None):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=tool_calls))]
    )


class FakeLLM:
    """create() programável por script; cada step é objeto ou callable(kwargs)."""

    def __init__(self, script):
        self.script = list(script)
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        step = self.script[min(len(self.calls) - 1, len(self.script) - 1)]
        return step(kwargs) if callable(step) else step


@pytest.fixture
def memory(monkeypatch):
    mem = ConversationMemory()
    monkeypatch.setattr("app.agent.agent.save_message", mem.salvar)
    monkeypatch.setattr("app.agent.agent.load_history", mem.carregar)
    return mem


@pytest.fixture(autouse=True)
async def _clear_agent_engine():
    """Engine default criada nos testes não vaza para outros event loops."""
    yield
    await close_agent_engine()


async def test_loop_executes_tool_and_responds_text(memory):
    fake = FakeLLM(
        [
            _response(tool_calls=[_tool_call("resume_period", '{"ano": 2024}')]),
            _response(content="Em *janeiro de 2024* foram empenhados R$ 16.614.776,57."),
        ]
    )

    resposta = await respond("quanto foi empenhado em janeiro de 2024?", "c-loop", client=fake)

    assert resposta.startswith("Em *janeiro de 2024*")
    assert len(fake.calls) == 2
    mensagens_segunda = fake.calls[1]["messages"]

    assistant_with_tools = [m for m in mensagens_segunda if m.get("tool_calls")]
    assert len(assistant_with_tools) == 1
    assert assistant_with_tools[0]["tool_calls"][0]["function"]["name"] == "resume_period"

    tool_msgs = [m for m in mensagens_segunda if m["role"] == "tool"]
    assert len(tool_msgs) == 1
    assert tool_msgs[0]["tool_call_id"] == "call_1"
    assert isinstance(json.loads(tool_msgs[0]["content"]), dict)

    # Histórico persistido nas duas pontas, nesta ordem.
    assert memory.mensagens[0][:2] == ("c-loop", "usuario")
    assert memory.mensagens[-1][:2] == ("c-loop", "agente")
    assert memory.mensagens[-1][2] == resposta


async def test_context_assembly_system_history_user(memory):
    memory.mensagens = [
        ("c-ctx", "usuario", "pergunta antiga"),
        ("c-ctx", "agente", "resposta antiga"),
    ]
    fake = FakeLLM([_response(content="ok")])

    await respond("pergunta nova", "c-ctx", client=fake)

    papeis = [m["role"] for m in fake.calls[0]["messages"]]
    assert papeis == ["system", "user", "assistant", "user"]
    conteudos = [m["content"] for m in fake.calls[0]["messages"]]
    assert conteudos[-1] == "pergunta nova"
    assert "pergunta antiga" in conteudos


async def test_without_key_raises_not_configured_and_persists_nothing(memory, monkeypatch):
    monkeypatch.setattr(get_settings(), "openrouter_api_key", None)

    with pytest.raises(AgentNotConfiguredError):
        await respond("oi", "c-semkey")

    assert memory.mensagens == []


async def test_friendly_fallback_on_llm_error(memory):
    class LLMSemRede:
        chat = SimpleNamespace(completions=SimpleNamespace(create=None))

        async def create(self, **kwargs):
            raise RuntimeError("API fora do ar")

    resposta = await respond("pergunta", "c-erro", client=LLMSemRede())

    assert resposta == FALLBACK_RESPONSE
    assert memory.mensagens[-1] == ("c-erro", "agente", FALLBACK_RESPONSE)
    assert memory.mensagens[0] == ("c-erro", "usuario", "pergunta")


async def test_tool_limit_forces_final_answer(memory, monkeypatch):
    monkeypatch.setattr(get_settings(), "agent_max_tool_calls", 2)

    def always_request_tool(kwargs):
        round = len(kwargs["messages"])
        return _response(
            tool_calls=[_tool_call("search_org_units", '{"termo": "escola"}', f"call_{round}")]
        )

    fake = FakeLLM([always_request_tool, always_request_tool, _response(content="Resumo final.")])

    resposta = await respond("gastos das escolas?", "c-limite", client=fake)

    assert resposta == "Resumo final."
    assert len(fake.calls) == 3  # 2 rodadas com tool + 1 forçada
    assert "tools" not in fake.calls[2]


async def test_global_timeout_generates_fallback(memory, monkeypatch):
    monkeypatch.setattr(get_settings(), "agent_timeout_segundos", 0.05)

    class LLMLento:
        chat = SimpleNamespace(completions=SimpleNamespace(create=None))

        async def create(self, **kwargs):
            await asyncio.sleep(5)
            return _response(content="tarde demais")

    resposta = await respond("pergunta", "c-timeout", client=LLMLento())

    assert resposta == FALLBACK_RESPONSE


# ---------------------------------------------------------------------------
# Smoke REAL com OpenRouter (só roda com OPENROUTER_API_KEY; pula caso contrário)
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.skipif(
    not os.environ.get("OPENROUTER_API_KEY"),
    reason="sem OPENROUTER_API_KEY no ambiente (smoke real pulado)",
)
async def test_smoke_real_openrouter(monkeypatch):
    engine_ro = create_async_engine(URL_AGENTE_RO, poolclass=NullPool)
    engine_escrita = create_async_engine(URL_ESCRITA, poolclass=NullPool)
    factory = async_sessionmaker(engine_escrita, expire_on_commit=False)
    chat_id = f"smoke-{uuid.uuid4().hex[:8]}"

    try:
        async with engine_ro.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError):
        await engine_ro.dispose()
        await engine_escrita.dispose()
        pytest.skip("Postgres 5433 indisponível para o smoke real")

    monkeypatch.setattr("app.agent.tools.get_agent_engine", lambda: engine_ro)
    monkeypatch.setattr("app.agent.agent.SessionFactory", factory)

    try:
        answer = await respond(
            "Quanto foi empenhado pela câmara municipal em janeiro de 2024?",
            chat_id,
        )
    finally:
        async with engine_escrita.begin() as conn:
            await conn.execute(delete(ConversationMessage).where(ConversationMessage.chat_id == chat_id))
        await engine_ro.dispose()
        await engine_escrita.dispose()

    assert answer and answer != FALLBACK_RESPONSE
    assert any(character.isdigit() for character in answer), (
        f"resposta sem valor numérico: {answer!r}"
    )
