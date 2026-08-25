"""Testes herméticos do POST /api/webhooks/evolution (segredo, filtros, chat_id)."""

import pytest

from app.core.config import get_settings
from app.whatsapp.webhook import extract_messages
from app.whatsapp.worker import pending_total

SECRET = "segredo-teste-webhook"
JID = "5566991234567@s.whatsapp.net"


def payload(
    jid: str = JID,
    text: str | None = "Olá, bot!",
    *,
    from_me: bool = False,
    event: str = "messages.upsert",
) -> dict:
    """Payload no formato messages.upsert da Evolution API v2."""
    message: dict = {}
    if text is not None:
        message["conversation"] = text
    return {
        "event": event,
        "instance": "transparencia",
        "data": {
            "key": {"remoteJid": jid, "fromMe": from_me, "id": "ABC123"},
            "message": message,
            "pushName": "Thiago",
        },
    }


@pytest.fixture
def with_secret(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "whatsapp_webhook_secret", SECRET)
    # Sem allowlist nestes testes (a regra tem testes dedicados).
    monkeypatch.setattr(settings, "whatsapp_numeros_permitidos", "")
    # Janela enorme: nada é processado durante o teste (só enfileira).
    monkeypatch.setattr(settings, "whatsapp_debounce_segundos", 60.0)


def _post(client, body: dict, *, secret: str | None = SECRET):
    headers = {"webhook-secret": secret} if secret is not None else {}
    return client.post("/api/webhooks/evolution", json=body, headers=headers)


def test_missing_secret_responds_404(client, monkeypatch):
    """Recurso desativado não revela existência (padrão admin)."""
    monkeypatch.setattr(get_settings(), "whatsapp_webhook_secret", None)
    assert client.post("/api/webhooks/evolution", json=payload()).status_code == 404


def test_wrong_secret_responds_401(client, with_secret):
    response = _post(client, payload(), secret="errada")
    assert response.status_code == 401


def test_secret_absent_from_header_responds_401(client, with_secret):
    response = _post(client, payload(), secret=None)
    assert response.status_code == 401


def test_correct_secret_enqueues_and_responds_200_immediately(client, with_secret):
    response = _post(client, payload(text="quanto gastamos em 2024?"))

    assert response.status_code == 200
    assert response.json() == {"processadas": 1}
    # Espia fila (ou lote em debounce — worker consome a fila assíncrono).
    assert pending_total() == 1


def test_from_me_ignored(client, with_secret):
    response = _post(client, payload(from_me=True))
    assert response.json()["processadas"] == 0


def test_group_ignored_by_default(client, with_secret):
    response = _post(client, payload(jid="1203...@g.us", text="oi grupo"))
    assert response.json()["processadas"] == 0


def test_message_without_text_ignored(client, with_secret):
    body = {
        "event": "messages.upsert",
        "data": {
            "key": {"remoteJid": JID, "fromMe": False, "id": "STICKER"},
            "message": {"stickerMessage": {"url": "x"}},
        },
    }
    assert _post(client, body).json()["processadas"] == 0


def test_other_event_ignored(client, with_secret):
    response = _post(client, payload(event="connection.update"))
    assert response.json()["processadas"] == 0


def test_multiple_messages_in_same_payload(client, with_secret):
    body = {
        "event": "messages.upsert",
        "data": [
            {"key": {"remoteJid": JID, "fromMe": False}, "message": {"conversation": "um"}},
            {"key": {"remoteJid": JID, "fromMe": False}, "message": {"conversation": "dois"}},
        ],
    }
    response = _post(client, body)
    assert response.json() == {"processadas": 2}
    assert pending_total() == 2


def test_chat_id_derived_server_side_from_jid():
    messages = extract_messages(payload(jid=JID, text="oi"))
    assert len(messages) == 1
    assert messages[0].chat_id == f"wa:{JID}"
    assert messages[0].number_jid == JID


def test_uppercase_event_also_accepted():
    messages = extract_messages(payload(event="MESSAGES_UPSERT"))
    assert len(messages) == 1


def test_extended_text_message_extracted():
    body = {
        "event": "messages.upsert",
        "data": {
            "key": {"remoteJid": JID, "fromMe": False},
            "message": {"extendedTextMessage": {"text": "  resposta citada  "}},
        },
    }
    messages = extract_messages(body)
    assert messages[0].text == "resposta citada"


def test_invalid_json_responds_400(client, with_secret):
    response = client.post(
        "/api/webhooks/evolution",
        content=b"nao-json",
        headers={"Content-Type": "application/json", "webhook-secret": SECRET},
    )
    assert response.status_code == 400


def test_broadcast_and_malformed_jid_filtered(with_secret):
    from app.whatsapp.webhook import extract_messages

    p_status = payload(jid="status@broadcast")
    assert extract_messages(p_status) == []

    p_lixo = payload(jid=12345)  # type: ignore[arg-type]
    assert extract_messages(p_lixo) == []


def test_text_above_cap_is_truncated():
    from app.whatsapp.webhook import MAX_MESSAGE_TEXT_LEN, extract_messages

    msgs = extract_messages(payload(text="A" * 10_000))
    assert len(msgs[0].text) == MAX_MESSAGE_TEXT_LEN


def test_oversized_body_responds_413(client, with_secret):
    corpo_grande = {"event": "messages.upsert", "data": [], "lixo": "x" * (300 * 1024)}
    response = _post(client, corpo_grande)
    assert response.status_code == 413


def test_allowlist_authorized_number_passes():
    msgs = extract_messages(
        payload(jid="556699685018@s.whatsapp.net"),
        allowed_numbers={"556699685018"},
    )
    assert len(msgs) == 1
    assert msgs[0].chat_id == "wa:556699685018@s.whatsapp.net"


def test_allowlist_unknown_number_filtered():
    msgs = extract_messages(
        payload(jid="11999999999@s.whatsapp.net"),
        allowed_numbers={"556699685018"},
    )
    assert msgs == []


def test_empty_allowlist_allows_all():
    msgs = extract_messages(
        payload(jid="11999999999@s.whatsapp.net"),
        allowed_numbers=None,
    )
    assert len(msgs) == 1


def test_parse_allowed_numbers_variations():
    from app.api.routes.webhook_evolution import _parse_allowed_numbers

    assert _parse_allowed_numbers(None) is None
    assert _parse_allowed_numbers("") is None
    assert _parse_allowed_numbers("   ") is None
    assert _parse_allowed_numbers("556699685018") == {"556699685018"}
    assert _parse_allowed_numbers(" 556699685018 , +558899999999 ") == {
        "556699685018",
        "558899999999",
    }
