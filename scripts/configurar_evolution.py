"""Configura a instância Evolution API p/ o bot (cria, registra webhook).

Idempotente: criação tolera instância já existente; o webhook é sempre
reconfigurado (enabled=true + header ``webhook-secret``). Campos conforme o
schema oficial da v2.2.3 (``webhook.headers``, ``byEvents``, ``base64``).

Pré-requisito: WHATSAPP_WEBHOOK_SECRET e EVOLUTION_API_KEY no .env.

Uso:
    python -m scripts.configurar_evolution

Passos seguintes (impressos ao final): abrir a URL /instance/connect/... no
navegador (ou curl) para gerar o QR Code e parear o WhatsApp.
"""

import argparse
import sys

import httpx

from app.core.config import get_settings


def _already_exists(body: str) -> bool:
    """Evolution responde 403/409 com mensagens distintas quando existe."""
    body = body.lower()
    return (
        "already exist" in body
        or "já exist" in body
        or "sucesso" in body
        or "already in use" in body
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()

    settings = get_settings()
    if not settings.whatsapp_webhook_secret:
        print(
            "ERRO: WHATSAPP_WEBHOOK_SECRET não configurado. Defina no .env "
            "(qualquer string longa aleatória) antes de configurar a Evolution.",
            file=sys.stderr,
        )
        return 1
    if not settings.evolution_api_key:
        print(
            "ERRO: EVOLUTION_API_KEY não configurada (deve ser igual à "
            "AUTHENTICATION_API_KEY do serviço evolution-api).",
            file=sys.stderr,
        )
        return 1

    headers = {"apikey": settings.evolution_api_key}
    url = settings.evolution_api_url.rstrip("/")
    instance = settings.evolution_instance
    webhook_url = f"{settings.public_base_url.rstrip('/')}/api/webhooks/evolution"

    with httpx.Client(timeout=30, headers=headers) as client:
        response = client.post(
            f"{url}/instance/create",
            json={"instanceName": instance, "integration": "WHATSAPP-BAILEYS"},
        )
        if response.is_error and not _already_exists(response.text):
            print(
                f"ERRO criando instância ({response.status_code}): {response.text}", file=sys.stderr
            )
            return 1
        print(f"Instância '{instance}' pronta." + (" (já existia)" if response.is_error else ""))

        response = client.post(
            f"{url}/webhook/set/{instance}",
            json={
                "webhook": {
                    "enabled": True,
                    "url": webhook_url,
                    "byEvents": False,
                    "base64": False,
                    "headers": {"webhook-secret": settings.whatsapp_webhook_secret},
                    "events": ["MESSAGES_UPSERT", "QRCODE_UPDATED", "CONNECTION_UPDATE"],
                }
            },
        )
        if response.is_error:
            print(
                f"ERRO configurando webhook ({response.status_code}): {response.text}",
                file=sys.stderr,
            )
            return 1
        print(f"Webhook registrado: POST {webhook_url} (eventos MESSAGES_UPSERT, QRCODE_UPDATED, CONNECTION_UPDATE).")
        print("QR de pareamento: GET /api/webhooks/evolution/qrcode no backend.")

    print("\nPróximos passos:")
    print("  1) Gere o QR Code e pareie o WhatsApp:")
    print(f"     curl -H 'apikey: <EVOLUTION_API_KEY>' {url}/instance/connect/{instance}")
    print("     (ou abra essa URL no navegador e escaneie o QR com o WhatsApp)")
    print(f"  2) Confira o estado: GET {url}/instance/connectionState/{instance}")
    print("  3) Suba o backend (uvicorn app.main:app) e mande uma mensagem.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
