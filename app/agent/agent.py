"""Loop de function-calling do agente, com histórico persistido por chat.

Fluxo de :func:`respond`: persiste a mensagem do usuário, monta
``[sistema] + últimas 12 do histórico + usuário``, chama o LLM e executa as
tools pedidas até obter texto final ou esgotar ``agent_max_tool_calls``
(aí força uma resposta com o que já foi coletado). A resposta — inclusive
fallback amigável em erro/timeout — é persistida antes de retornar.
"""

import asyncio
import json
import logging
from typing import Any

from openai import AuthenticationError
from sqlalchemy import select

from app.agent.llm import AgentNotConfiguredError, create_client
from app.agent.prompts import SCHEMA_HINT, SYSTEM_PROMPT
from app.agent.tools import TOOLS_SCHEMA, execute_tool
from app.core.config import get_settings
from app.core.db import SessionFactory
from app.models.conversa import ConversationMessage

logger = logging.getLogger(__name__)

MAX_HISTORY_MESSAGES = 12  # timeout do loop virou setting: agent_timeout_segundos

FALLBACK_RESPONSE = (
    "Desculpe, tive um problema técnico ao consultar os dados agora. "
    "Por favor, tente novamente em alguns instantes."
)
TOOL_LIMIT_MESSAGE = (
    "Limite de consultas às ferramentas atingido. Responda AGORA ao usuário, "
    "em português brasileiro, usando apenas o que já foi coletado. Se faltarem "
    "dados, diga claramente o que não foi possível consultar."
)


async def save_message(chat_id: str, role: str, content: str) -> None:
    """Persiste uma mensagem ('usuario'|'agente') da conversa."""
    async with SessionFactory() as session:
        session.add(ConversationMessage(chat_id=chat_id, papel=role, conteudo=content))
        await session.commit()


async def load_history(chat_id: str) -> list[dict[str, str]]:
    """Últimas 12 mensagens do chat, cronológicas, no formato da API de chat."""
    async with SessionFactory() as session:
        recent = (
            (
                await session.execute(
                    select(ConversationMessage)
                    .where(ConversationMessage.chat_id == chat_id)
                    .order_by(ConversationMessage.id.desc())
                    .limit(MAX_HISTORY_MESSAGES)
                )
            )
            .scalars()
            .all()
        )
    api_role_map = {"usuario": "user", "agente": "assistant"}
    return [{"role": api_role_map[msg.papel], "content": msg.conteudo} for msg in reversed(recent)]


async def _call_llm_round(
    client: Any, model: str, messages: list[dict[str, Any]], *, with_tools: bool
) -> Any:
    kwargs: dict[str, Any] = {"model": model, "messages": messages}
    if with_tools:
        kwargs["tools"] = TOOLS_SCHEMA
    return await client.chat.completions.create(**kwargs)


def _assistant_message(msg: Any) -> dict[str, Any]:
    """Converte a mensagem do assistente p/ dict compatível com a API de chat."""
    output: dict[str, Any] = {"role": "assistant", "content": msg.content}
    if getattr(msg, "tool_calls", None):
        output["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {"name": tc.function.name, "arguments": tc.function.arguments},
            }
            for tc in msg.tool_calls
        ]
    return output


async def _run_loop(
    client: Any, model: str, messages: list[dict[str, Any]], max_tool_calls: int
) -> str:
    for _ in range(max_tool_calls):
        response = await _call_llm_round(client, model, messages, with_tools=True)
        message = response.choices[0].message

        if not getattr(message, "tool_calls", None):
            return message.content or FALLBACK_RESPONSE

        messages.append(_assistant_message(message))
        for call in message.tool_calls:
            name = call.function.name
            logger.info("Agente executando tool=%s", name)
            result = await execute_tool(name, call.function.arguments)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": json.dumps(result, ensure_ascii=False, default=str),
                }
            )

    messages.append({"role": "user", "content": TOOL_LIMIT_MESSAGE})
    final_response = await _call_llm_round(client, model, messages, with_tools=False)
    return final_response.choices[0].message.content or FALLBACK_RESPONSE


async def respond(mensagem: str, chat_id: str, client: Any | None = None) -> str:
    """Responde uma pergunta do usuário mantendo contexto por ``chat_id``.

    Levanta :class:`~app.agent.llm.AgentNotConfiguredError` sem chave
    configurada (nada é persistido). Erros de EXECUÇÃO do LLM viram resposta
    de fallback amigável — sempre persistida. Indisponibilidade de
    persistência (banco fora) PROPAGA para o chamador tratar.
    """
    settings = get_settings()
    if client is None:
        if not settings.openrouter_api_key:
            raise AgentNotConfiguredError(
                "OPENROUTER_API_KEY não configurada. Defina a variável de ambiente "
                "(ou .env) para habilitar o agente."
            )
        client = create_client()

    history = await load_history(chat_id)
    await save_message(chat_id, "usuario", mensagem)

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT + SCHEMA_HINT},
        *history,
        {"role": "user", "content": mensagem},
    ]

    try:
        async with asyncio.timeout(get_settings().agent_timeout_segundos):
            answer = await _run_loop(
                client, settings.llm_model, messages, settings.agent_max_tool_calls
            )
    except TimeoutError:
        logger.warning("Loop do agente excedeu %ss (chat %s)",
            get_settings().agent_timeout_segundos,
            chat_id)
        answer = FALLBACK_RESPONSE
    except AuthenticationError as error:
        # 401 da OpenRouter (chave inválida/revogada): mensagem acionável em vez
        # de fallback genérico — o operador precisa consertar o .env.
        logger.error("OPENROUTER_API_KEY inválida ou revogada: %s", error)
        answer = (
            "⚠️ A chave do provedor de IA está inválida. "
            "Gere uma nova em openrouter.ai/settings/keys e atualize OPENROUTER_API_KEY."
        )
    except Exception:
        logger.exception("Erro no loop do agente (chat %s)", chat_id)
        answer = FALLBACK_RESPONSE

    await save_message(chat_id, "agente", answer)
    return answer