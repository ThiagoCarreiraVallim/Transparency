"""Relatório ``despesas_v1``: extração, transformação e chave natural."""

import hashlib
import json
import logging
from collections.abc import AsyncGenerator
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.scraper.client import CoplanClient

logger = logging.getLogger(__name__)

REPORT_NAME = "despesas_v1"

MAX_DESCRIPTION_LEN = 500
# Teto plausível para valores de orçamento municipal; acima disso trata como
# dado corrompido (a API devolve floats não-confiáveis).
VALUE_LIMIT = Decimal(10) ** 12

MANAGING_UNITS: dict[int, str] = {
    1: "PREFEITURA",
    4: "PREVI SINOP",
    5: "AGER SINOP",
    6: "CAMARA SINOP",
}


def _clean_text(value: Any) -> str:
    """Normaliza strings: strip, colapso de espaços e truncamento defensivo."""
    if value is None:
        return ""
    return " ".join(str(value).split())[:MAX_DESCRIPTION_LEN]


def _to_decimal(value: Any) -> Decimal:
    """Converte valores da API (float/str/None) em Decimal com precisão exata.

    Dados vindos do portal são não-confiáveis: parse inválido, NaN/Infinity e
    valores absurdos viram ``0.00`` com log de warning (uma linha malformada
    nunca deve abortar a extração do mês inteiro nem envenenar agregações).
    """
    if value is None or value == "":
        return Decimal("0.00")
    if isinstance(value, Decimal):
        d = value
    else:
        # float -> str evita ruído binário (252826984.3 vira exatamente "252826984.3")
        text = str(value).strip().replace("R$", "").replace(" ", "")
        text = text.replace(".", "", text.count(".")) if "," in text else text
        text = text.replace(",", ".") if "," in text else text
        try:
            d = Decimal(text)
        except InvalidOperation:
            logger.warning("valor não numérico tratado como 0.00: %r", str(value)[:50])
            return Decimal("0.00")
    if not d.is_finite():  # NaN / Infinity / -Infinity
        logger.warning("valor não finito tratado como 0.00: %r", str(value)[:50])
        return Decimal("0.00")
    if abs(d) > VALUE_LIMIT:
        logger.warning("valor fora de faixa tratado como 0.00: %r", str(value)[:50])
        return Decimal("0.00")
    return d.quantize(Decimal("0.01"))


def _to_date(value: Any) -> date | None:
    """Converte datas da API (dd/mm/aaaa ou aaaa-mm-dd) em ``date``.

    O schema real de despesas_v1 não traz campos de data, mas a conversão fica
    pronta caso o portal passe a enviá-los (drift-proof).
    """
    if value in (None, ""):
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text = str(value).strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()  # noqa: DTZ007 - só a data importa
        except ValueError:
            continue
    return None


def build_natural_key(
    *,
    unidade_gestora_id: int,
    exercicio: int,
    mes: int,
    normalized_record: dict[str, Any],
    occurrence: int = 0,
) -> str:
    """Hash sha256 estável dos campos-chave do registro.

    Inclui TODOS os campos do registro + um contador de ocorrência, pois a API
    pode devolver linhas duplicadas idênticas (observado: 2266 distintos em
    2400 registros) e cada uma deve virar uma linha própria no staging.
    A ordem das linhas na API é estável entre chamadas (verificado), então o
    ordinal mantém a chave determinística e a extração idempotente.
    """
    canonical = json.dumps(
        {
            "ug": unidade_gestora_id,
            "exercicio": exercicio,
            "mes": mes,
            "registro": normalized_record,
            "occurrence": occurrence,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,  # Decimal -> representação estável ("252826984.30")
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def transform_expense_row(
    raw_record: dict[str, Any],
    *,
    unidade_gestora_id: int,
    exercicio: int,
    mes: int,
    occurrence: int = 0,
) -> dict[str, Any]:
    """Converte um registro cru da API na linha normalizada do staging."""
    normalized = {
        "orgao_descricao": _clean_text(raw_record.get("orgao_descricao")),
        "vlr_empenhado": _to_decimal(raw_record.get("vlr_empenhado")),
        "vlr_liquidado": _to_decimal(raw_record.get("vlr_liquidado")),
        "vlr_pago": _to_decimal(raw_record.get("vlr_pago")),
    }
    return {
        "unidade_gestora_id": unidade_gestora_id,
        "exercicio": exercicio,
        "mes": mes,
        **normalized,
        "natural_key": build_natural_key(
            unidade_gestora_id=unidade_gestora_id,
            exercicio=exercicio,
            mes=mes,
            normalized_record=normalized,
            occurrence=occurrence,
        ),
    }


async def extract_expenses(
    client: CoplanClient,
    ug_id: int,
    exercicio: int,
    mes: int | None = None,
) -> AsyncGenerator[dict[str, Any]]:
    """Extrai ``despesas_v1`` página a página (delega paginação ao client).

    Granularidade mínima da API é o MÊS: ``data_inicial``/``data_final``
    existem no schema oficial, porém a implementação real exige ``mes`` e
    ignora as datas (verificado empiricamente em 2026-08: respostas com e
    sem datas são byte-idênticas). Não adianta tentar filtro por dia.

    Yield dicts ``{"page", "payload", "records"}``: o payload bruto é
    repassado intacto para auditoria em ``raw_extracoes`` e os registros já
    saem normalizados como lista de dicts.
    """
    payload: dict[str, Any] = {
        "unidade_gestora_id": ug_id,
        "exercicio": exercicio,
        "pagina": 1,
    }
    if mes is not None:
        payload["mes"] = mes

    logger.info(
        "extract_expenses: UG=%s (%s) exercicio=%d mes=%s",
        ug_id,
        MANAGING_UNITS.get(ug_id, "?"),
        exercicio,
        mes,
    )

    async for page, data in client.iter_pages(REPORT_NAME, payload):
        yield {
            "page": page,
            "payload": data,
            "records": client.extract_records(data),
        }
