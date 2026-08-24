"""Parsing/filtragem do payload ``messages.upsert`` da Evolution API.

Função PURA (sem I/O): o handler HTTP valida o segredo, chama
:func:`extract_messages` e enfileira o resultado. O chat_id é derivado
SERVER-SIDE de ``key.remoteJid`` (número verificado pelo WhatsApp) — nunca de
campo livre do corpo.

Filtros: event diferente de messages.upsert, fromMe, grupos (@g.us quando
desabilitados), status/stories (@broadcast), messages sem text
(sticker/imagem/áudio) e text acima do cap por mensagem.
"""

import re

from pydantic import BaseModel

EXPECTED_EVENT = "messages.upsert"

# JIDs aceitos: número individual ou grupo; @broadcast (status/stories) fora.
JID_PATTERN = re.compile(r"^\d+@(s\.whatsapp\.net|g\.us)$")
MAX_MESSAGE_TEXT_LEN = 2000


class IncomingMessage(BaseModel):
    """Mensagem de text válida já filtrada, pronta para a fila do worker."""

    number_jid: str
    text: str
    chat_id: str
    push_name: str | None = None


def _normalize_event(payload: dict) -> str:
    """Normaliza "messages.upsert" / "MESSAGES_UPSERT" p/ forma canônica."""
    return str(payload.get("event", "")).lower().replace("_", ".")


def _extract_text(message: dict) -> str:
    """Texto de conversa simples ou resposta citada (extendedTextMessage)."""
    text = message.get("conversation") or ""
    if not text:
        extended = message.get("extendedTextMessage") or {}
        text = extended.get("text") or ""
    return text.strip()


def extract_messages(
    payload: dict,
    *,
    allow_groups: bool = False,
    allowed_numbers: frozenset[str] | set[str] | None = None,
) -> list[IncomingMessage]:
    """Extrai as messages de text relevantes de um payload do webhook.

    ``allowed_numbers`` é uma allowlist de números SEM sufixo (ex.:
    ``{"556699685018"}``): presente, só messages desses remetentes passam.
    ``None`` desativa a regra (todos passam).
    """
    if _normalize_event(payload) != EXPECTED_EVENT:
        return []

    data = payload.get("data")
    if isinstance(data, dict):  # v2 manda lista; dict único também aceito
        data = [data]
    if not isinstance(data, list):
        return []

    messages: list[IncomingMessage] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        key = item.get("key") or {}
        jid = key.get("remoteJid")
        # JID precisa ser string no formato esperado (int/dict/lixo derrubaria o lote)
        if not isinstance(jid, str) or not JID_PATTERN.match(jid):
            continue
        if key.get("fromMe"):
            continue
        if not allow_groups and jid.endswith("@g.us"):
            continue
        if allowed_numbers is not None and jid.split("@", 1)[0] not in allowed_numbers:
            continue
        text = _extract_text(item.get("message") or {})
        if not text:
            continue
        messages.append(
            IncomingMessage(
                number_jid=jid,
                text=text[:MAX_MESSAGE_TEXT_LEN],
                chat_id=f"wa:{jid}",
                push_name=(item.get("pushName") or None) and str(item["pushName"])[:100],
            )
        )
    return messages
