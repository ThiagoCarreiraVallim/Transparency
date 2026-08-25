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

# Último QR emitido pela Evolution (QRCODE_UPDATED): exposto em
# GET /api/webhooks/evolution/qrcode para pareamento headless (Dokploy).
_ultimo_qr: dict[str, str | None] = {"code": None, "base64": None, "state": None}


def _normalizar_evento(payload: dict) -> str:
    return str(payload.get("event", "")).lower().replace("_", ".")


def _capturar_qrcode(payload: dict) -> bool:
    """Guarda code/base64 do evento qrcode.updated; True se capturou."""
    if _normalizar_evento(payload) != "qrcode.updated":
        return False
    dados = payload.get("data") or {}
    qr = dados.get("qrcode") or {}
    _ultimo_qr["code"] = qr.get("code") or dados.get("code")
    _ultimo_qr["base64"] = qr.get("base64")
    _ultimo_qr["state"] = "qrcode"
    return True


def _capturar_conexao(payload: dict) -> bool:
    if _normalizar_evento(payload) != "connection.update":
        return False
    dados = payload.get("data") or {}
    estado = (dados.get("state") or "").lower()
    if estado in ("open", "close", "disconnected"):
        _ultimo_qr["state"] = estado
        if estado == "open":
            _ultimo_qr["code"] = None
            _ultimo_qr["base64"] = None
    return True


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

    if isinstance(payload, dict) and (
        _capturar_qrcode(payload) or _capturar_conexao(payload)
    ):
        return {"processadas": 0}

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


@router.get("/webhooks/evolution/qrcode")
async def qrcode_atual(
    x_admin_key: Annotated[
        str | None,
        Header(description="ADMIN_API_KEY (consulta sensível: pareia a sessão)"),
    ] = None,
) -> dict[str, str | None]:
    """Último QR/código de pareamento capturado via QRCODE_UPDATED.

    Fluxo headless (Dokploy): chame POST /instance/connect na Evolution,
    aguarde 2-5s e leia aqui. `code` é digitado no celular em
    WhatsApp > Aparelhos conectados > Conectar com número de telefone;
    `base64` é a imagem PNG para renderizar/scannear.
    """
    from app.api.deps import require_admin

    require_admin(x_admin_key=x_admin_key)
    return dict(_ultimo_qr)
