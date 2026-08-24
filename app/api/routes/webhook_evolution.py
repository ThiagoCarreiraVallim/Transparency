"""Webhook de entrada da Evolution API: POST /api/webhooks/evolution.

Autenticação por header custom ``webhook-secret`` (configurável na Evolution
via ``headers`` do webhook), comparado em tempo constante com
``whatsapp_webhook_secret`` — mesmo padrão do ``require_admin``. Sem segredo
configurado o endpoint responde 404 (recurso nem revelado, como /api/admin/*).

Responde 200 IMEDIATO com {"processadas": n} — as mensagens válidas são
enfileiradas; o agente responde assíncrono via worker (debounce por chat).
O chat_id é derivado AQUI server-side ("wa:{remoteJid}"), nunca do corpo livre.
"""

import json
import secrets
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, status

from app.core.config import get_settings
from app.whatsapp.webhook import extract_messages
from app.whatsapp.worker import enqueue

router = APIRouter(tags=["webhooks"])

MAX_BODY_BYTES = 256 * 1024


def _parse_allowed_numbers(bruto: str | None) -> set[str] | None:
    """Converte "5511...,5522..." em conjunto; vazio/None = sem restrição."""
    if not bruto or not bruto.strip():
        return None
    return {n.strip().lstrip("+") for n in bruto.split(",") if n.strip()}


@router.post("/webhooks/evolution")
async def webhook_evolution(
    request: Request,
    webhook_secret: Annotated[
        str | None,
        Header(description="Segredo compartilhado (WHATSAPP_WEBHOOK_SECRET)"),
    ] = None,
) -> dict[str, int]:
    """Recebe events da Evolution; valida segredo e enfileira mensagens de texto."""
    settings = get_settings()
    expected = settings.whatsapp_webhook_secret
    if not expected:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    if webhook_secret is None or not secrets.compare_digest(
        webhook_secret.encode(), expected.encode()
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)

    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="Corpo muito grande."
        )
    try:
        payload = json.loads(body)
    except Exception as error:  # JSON inválido, nesting profundo (RecursionError)…
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Corpo não é JSON válido."
        ) from error

    messages = extract_messages(
        payload,
        allow_groups=settings.whatsapp_grupos,
        allowed_numbers=_parse_allowed_numbers(settings.whatsapp_numeros_permitidos),
    )

    accepted = 0
    for message in messages:
        if await enqueue(message):
            accepted += 1
    return {"processadas": accepted}
