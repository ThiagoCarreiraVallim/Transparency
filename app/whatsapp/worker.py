"""Fila in-process com debounce: agrupa mensagens por chat, consulta o agente
e responde via Evolution API.

O handler do webhook só ENFILEIRA (response HTTP imediata); uma task
consumidora roteia cada message para um batch por chat — a 1ª message agenda
o processamento após ``whatsapp_debounce_segundos`` e as seguintes, dentro da
janela, são concatenadas ("...\\n..."). Antes de chamar o agente há rate limit
em Redis (por chat + global); exceeded, envia UM aviso (flag com TTL).

Seams de teste: ``respond``, ``get_client`` e ``get_rate_limiter`` são
substituíveis via monkeypatch; lotes podem ser processados direto com
:func:`process_batched_message`.
"""

import asyncio
import logging

import redis.asyncio as aredis

from app.agent.agent import respond
from app.agent.llm import AgentNotConfiguredError
from app.core.config import get_settings
from app.whatsapp.evolution_client import (
    EvolutionAPIError,
    EvolutionNotConfiguredError,
    get_client,
)
from app.whatsapp.rate_limit import RedisRateLimiter
from app.whatsapp.webhook import IncomingMessage

logger = logging.getLogger(__name__)

MAX_RESPONSE_LENGTH = 4000
MAX_QUEUE = 1000
MAX_CHATS_IN_DEBOUNCE = 500
MAX_MSGS_PER_BATCH = 10

UNAVAILABLE_MESSAGE = "Estou temporariamente indisponível."
RATE_LIMIT_MESSAGE = (
    "Você atingiu o limite de mensagens por minuto. Aguarde um instante e tente novamente."
)
WHATSAPP_FALLBACK = (
    "Desculpe, ocorreu um erro ao processar sua message agora. "
    "Por favor, tente novamente em alguns instantes."
)

queue: asyncio.Queue[IncomingMessage] = asyncio.Queue(maxsize=MAX_QUEUE)

_consumer_task: asyncio.Task | None = None
_batch_tasks: set[asyncio.Task] = set()
_pending: dict[str, "_Batch"] = {}
_limiter: RedisRateLimiter | None = None


class _Batch:
    """Acumulador do debounce: textos chegados dentro da janela do chat."""

    def __init__(self, number_jid: str) -> None:
        self.number_jid = number_jid
        self.texts: list[str] = []


def _mask_jid(chat_id: str) -> str:
    """Ofusca o número em logs (LGPD): ``wa:5599…4567``."""
    if len(chat_id) <= 8:
        return chat_id
    return f"{chat_id[:6]}…{chat_id[-4:]}"


async def enqueue(message: IncomingMessage) -> bool:
    """Coloca a message na queue; retorna False se a queue estiver cheia.

    Nunca bloqueia o handler HTTP: sob rajada, descarta com log (o remetente
    pode reenviar) em vez de crescer memória sem limite.
    """
    try:
        queue.put_nowait(message)
    except asyncio.QueueFull:
        logger.warning("Fila cheia (%d): message descartada", MAX_QUEUE)
        return False
    return True


def pending_total() -> int:
    """Total aguardando processamento (queue + textos em janela de debounce)."""
    return queue.qsize() + sum(len(batch.texts) for batch in _pending.values())


def get_rate_limiter() -> RedisRateLimiter:
    """Limitador singleton sobre o Redis das settings (conexão lazy)."""
    global _limiter
    if _limiter is None:
        client = aredis.from_url(get_settings().redis_url, decode_responses=True)
        _limiter = RedisRateLimiter(client)
    return _limiter


async def close_rate_limiter() -> None:
    """Descarta o limiter singleton (shutdown/testes)."""
    global _limiter
    if _limiter is not None:
        await _limiter.aclose()
        _limiter = None


async def process_batched_message(chat_id: str, number_jid: str, text: str) -> None:
    """Rate limit → agente → envio da response (ou message amigável)."""
    settings = get_settings()
    limiter = get_rate_limiter()
    exceeded = not await limiter.allow_chat(
        chat_id,
        chat_limit=settings.whatsapp_rate_limit_por_minuto,
        global_limit=settings.whatsapp_rate_limit_global_por_minuto,
    )
    if exceeded:
        logger.info("Rate limit exceeded (chat %s)", _mask_jid(chat_id))
        if await limiter.warn_once(chat_id):
            await _send(number_jid, RATE_LIMIT_MESSAGE)
        return

    try:
        response = await respond(text, chat_id)
    except AgentNotConfiguredError as error:
        logger.warning("Agente indisponível p/ WhatsApp (chat %s): %s", _mask_jid(chat_id), error)
        await _send(number_jid, UNAVAILABLE_MESSAGE)
        return
    except Exception:
        logger.exception("Erro inesperado do agente (chat %s)", _mask_jid(chat_id))
        await _send(number_jid, WHATSAPP_FALLBACK)
        return

    await _send(number_jid, response[:MAX_RESPONSE_LENGTH])


async def _send(number_jid: str, text: str) -> None:
    """Envia pela Evolution API; falhas são logadas, nunca propagadas."""
    try:
        await get_client().send_text(number_jid, text)
    except EvolutionNotConfiguredError as error:
        logger.warning("Evolution não configurada (sem envio): %s", error)
    except EvolutionAPIError:
        logger.exception("Falha enviando response (jid ofuscado)")

    # Falhas de envio não propagam: o worker continua atendendo os demais chats.


async def _process_after_window(chat_id: str) -> None:
    """Dorme a janela do debounce, concatena o batch e processa."""
    await asyncio.sleep(get_settings().whatsapp_debounce_segundos)
    batch = _pending.pop(chat_id, None)
    if batch is None or not batch.texts:
        return
    text = "\n".join(batch.texts[:MAX_MSGS_PER_BATCH])
    logger.info("Processando batch do chat %s (%d msg(s))", _mask_jid(chat_id), len(batch.texts))
    await process_batched_message(chat_id, batch.number_jid, text)


async def _consume() -> None:
    """Roteia mensagens da queue para os lotes de debounce (1 task por chat).

    Teto de chats simultâneos em debounce: excedente é descartado com log
    (freio de memória contra rajada antes mesmo do rate limit de processamento).
    """
    while True:
        message = await queue.get()
        batch = _pending.get(message.chat_id)
        if batch is None:
            if len(_pending) >= MAX_CHATS_IN_DEBOUNCE:
                logger.warning("Teto de chats em debounce atingido: msg descartada")
                continue
            batch = _Batch(number_jid=message.number_jid)
            _pending[message.chat_id] = batch
            task = asyncio.create_task(_process_after_window(message.chat_id))
            _batch_tasks.add(task)
            task.add_done_callback(_batch_tasks.discard)
        # Teto por chat: além de MAX_MSGS_PER_BATCH, descarta com log (o
        # processamento usa só os primeiros textos; acumular mais seria memória morta).
        if len(batch.texts) < MAX_MSGS_PER_BATCH:
            batch.texts.append(message.text)
        else:
            logger.info(
                "Lote do chat %s cheio (%d msgs): msg adicional descartada",
                _mask_jid(message.chat_id),
                MAX_MSGS_PER_BATCH,
            )


async def start_worker() -> None:
    """Inicia a task consumidora (idempotente).

    A queue é recriada a cada ciclo: ``asyncio.Queue`` vincula-se ao event
    loop do 1º consumo e não pode atravessar loops distintos (uvicorn reload,
    TestClient por teste).
    """
    global _consumer_task, queue
    if _consumer_task is None or _consumer_task.done():
        queue = asyncio.Queue(maxsize=MAX_QUEUE)
        _consumer_task = asyncio.create_task(_consume())
        logger.info("Worker do WhatsApp iniciado")


async def stop_worker() -> None:
    """Cancela consumidora e lotes pendentes; drena a queue (shutdown/testes)."""
    global _consumer_task
    tasks = [t for t in (_consumer_task, *_batch_tasks) if t is not None]
    for t in tasks:
        t.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _consumer_task = None
    _batch_tasks.clear()
    _pending.clear()
    while not queue.empty():
        queue.get_nowait()
