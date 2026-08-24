"""Endpoint público do agente IA (POST /api/agent/chat).

Sem autenticação: será a ponte do webhook WhatsApp (Fase 5). Freio de abuso
local: rate-limit in-memory por chat_id (10 req/min, janela deslizante) com
teto de memória — o dict de registros evicta o chat mais antigo ao passar de
MAX_TRACKED_CHATS (o chat_id é controlado pelo cliente; sem teto, um
atacante com chat_ids únicos cresce o mapa sem limite).

Limitações conhecidas (endurecer na Fase 5): chat_id forjável permite
rotacionar a janela e envenenar o histórico alheio — o webhook deverá derivar
chat_id server-side do número remetente autenticado.
"""

import logging
import time
import uuid
from collections import OrderedDict, deque

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.agent.agent import respond
from app.agent.llm import AgentNotConfiguredError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agent", tags=["agente"])

RATE_LIMIT_REQUESTS = 10
RATE_LIMIT_WINDOW_SECONDS = 60.0
MAX_TRACKED_CHATS = 10_000

_requests: OrderedDict[str, deque[float]] = OrderedDict()


class ChatInput(BaseModel):
    mensagem: str = Field(min_length=1, max_length=2000)
    chat_id: str | None = Field(default=None, min_length=1, max_length=128)


class ChatOutput(BaseModel):
    resposta: str


def _rate_limit_allowed(chat_id: str) -> bool:
    now_ts = time.monotonic()
    window = _requests.get(chat_id)
    if window is None:
        window = deque()
        _requests[chat_id] = window
        while len(_requests) > MAX_TRACKED_CHATS:
            _requests.popitem(last=False)  # evicta o menos recente
    else:
        _requests.move_to_end(chat_id)
    while window and now_ts - window[0] > RATE_LIMIT_WINDOW_SECONDS:
        window.popleft()
    if len(window) >= RATE_LIMIT_REQUESTS:
        return False
    window.append(now_ts)
    return True


@router.post("/chat", response_model=ChatOutput)
async def agent_chat(payload_in: ChatInput) -> ChatOutput:
    """Pergunta em PT-BR → resposta do agente (dados do portal oficial)."""
    question = payload_in.mensagem.strip()
    if not question:
        raise HTTPException(status_code=422, detail="Mensagem vazia.")

    chat_id = payload_in.chat_id or f"web-{uuid.uuid4().hex}"
    # Namespace "wa:" é reservado ao webhook (remetente verificado pelo
    # WhatsApp). Aceitar aqui permitiria INJETAR mensagens no histórico que o
    # bot usa para responder usuários reais do WhatsApp.
    if chat_id.startswith("wa:"):
        raise HTTPException(status_code=422, detail="chat_id reservado.")

    if not _rate_limit_allowed(chat_id):
        raise HTTPException(
            status_code=429,
            detail="Muitas solicitações para este chat. Aguarde um momento.",
        )

    try:
        answer = await respond(question, chat_id)
    except AgentNotConfiguredError as error:
        # Motivo real só no log; o público não precisa saber qual dependência falta.
        logger.warning("Agente indisponível: %s", error)
        raise HTTPException(
            status_code=503,
            detail="Serviço temporariamente indisponível. Tente mais tarde.",
        ) from error

    return ChatOutput(resposta=answer)
