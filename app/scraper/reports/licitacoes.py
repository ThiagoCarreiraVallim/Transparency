"""Relatório ``licitacoes_v2``: extração via browser e normalização do SDT.

Schema REAL descoberto (recon R1 2026-08-22): a listagem vive em
``licitacoes_v2?<ug>`` com filtro de exercício em ``<input number>``
(``#vEXERCICIO_ANO``, requer ``fill``); ao clicar "Pesquisar" o GeneXus
responde por AJAX com JSON cujo ``gxValues[*].AV17sdt_licitacoes`` traz os
registros paginados. Paginação via clique em ``#TB_PROXIMO_ENABLED a``;
metadados ``AV14pagina_atual`` / ``AV15qtd_paginas_disponiveis`` (strings).

Cada registro do SDT::

    {
      "licitacao_id": 6597,                        # int, único no portal
      "licitacao_num_ano": "00000117/2026",
      "licitacao_objeto": "...",
      "licitacao_modalidade": 6, "licitacao_modalidade_str": "Pregão",
      "licitacao_modalidade_num_ano": "00000038/2026",
      "licitacao_processo_compra_num_ano": "00003131/2026",
      "licitacao_processo_compra_id": 54650,
      "licitacao_abertura_data": "2026-08-21",     # ISO; sentinela "0000-00-00"
      "licitacao_entrega_data": "0000-00-00",
      "licitacao_abertura_prop_data": "2026-09-04",
      "licitacao_abertura_prop_hora_str": "09:00", # pode vir "  :"
      "licitacao_status": 1, "licitacao_status_str": "Pendente",
      "valor_referencia": 0,                       # numérico SEMPRE zerado
      "valor_referencia_str": "5.450.236,63",      # BR: o valor real está aqui
      "licitacao_valor_homologado": "554000.00",   # str decimal ponto
      "licitacao_edital_arq_nome": "",             # nome do PDF quando existe
      "licit_processo_compra_pncp_sigilo": false,
      "licitacao_cancela_tipo_str": "",
      "percent_economicidade": 0,
      "licitacao_suspensao_data_ini": "0000-00-00"
    }

A tela NÃO tem filtro de mês — o recorte é (UG, exercício).
"""

import hashlib
import json
import logging
from collections.abc import AsyncGenerator
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.scraper.browser import BrowserSession

logger = logging.getLogger(__name__)

REPORT_NAME = "licitacoes_v2"

PORTAL_LICITACOES_URL = (
    "https://www.gp.srv.br/transparencia_sinop/servlet/licitacoes_v2"
)

# Marcador presente em toda resposta AJAX que carrega o SDT populado.
SDT_MARKER = "AV17sdt_licitacoes"

# Metadados de paginação do GX (valores string).
PAGINA_ATUAL_MARKER = "AV14pagina_atual"
QTD_PAGINAS_MARKER = "AV15qtd_paginas_disponiveis"

QTD_POR_PAGINA = "150"

# Postbacks repetidos do GX podem devolver a mesma página; tenta de novo.
MAX_TENTATIVAS_AVANCO = 3

SELECTOR_EXERCICIO = "#vEXERCICIO_ANO"
SELECTOR_QTD = "#vQTD_POR_PAGINA"
SELECTOR_PESQUISAR = 'input[title="Pesquisar"]'
SELECTOR_PROXIMO = "#TB_PROXIMO_ENABLED a"

MAX_DESCRIPTION_LEN = 500
VALUE_LIMIT = Decimal(10) ** 12
MAX_PAGINAS = 500


def _clean_text(value: Any) -> str:
    """Normaliza strings: strip, colapso de espaços e truncamento defensivo."""
    if value is None:
        return ""
    return " ".join(str(value).split())[:MAX_DESCRIPTION_LEN]


def _to_int(value: Any) -> int | None:
    """Converte códigos numéricos do GX em ``int``; lixo vira ``None``."""
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        logger.warning("código não numérico tratado como NULL: %r", str(value)[:50])
        return None


def _to_decimal(value: Any) -> Decimal:
    """Converte valores do portal (str/int/float/None) em Decimal exato.

    Aceita tanto formato BR (``"5.450.236,63"``) quanto ponto decimal
    (``"554000.00"``). NaN/Infinity/fora de faixa viram ``0.00``.
    """
    if value is None or value == "":
        return Decimal("0.00")
    if isinstance(value, Decimal):
        d = value
    else:
        text = str(value).strip().replace("R$", "").replace(" ", "")
        if "," in text:
            text = text.replace(".", "", text.count(".")).replace(",", ".")
        try:
            d = Decimal(text)
        except InvalidOperation:
            logger.warning("valor não numérico tratado como 0.00: %r", str(value)[:50])
            return Decimal("0.00")
    if not d.is_finite():
        logger.warning("valor não finito tratado como 0.00: %r", str(value)[:50])
        return Decimal("0.00")
    if abs(d) > VALUE_LIMIT:
        logger.warning("valor fora de faixa tratado como 0.00: %r", str(value)[:50])
        return Decimal("0.00")
    return d.quantize(Decimal("0.01"))


def _to_date(value: Any) -> date | None:
    """Datas ISO do SDT; sentinela GX ``"0000-00-00"`` e lixo viram ``None``."""
    if value in (None, ""):
        return None
    text = str(value).strip()
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()  # noqa: DTZ007 - só a data importa
    except ValueError:
        return None


def _to_hora(value: Any) -> str | None:
    """Normaliza ``"HH:MM"``; placeholders sem dígitos (ex.: ``"  :"``) viram NULL."""
    text = _clean_text(value)
    return text if any(ch.isdigit() for ch in text) else None


def build_natural_key(
    *, unidade_gestora_id: int, exercicio: int, portal_id: int
) -> str:
    """Hash sha256 estável de (UG, exercício, licitacao_id).

    O identificador do portal é o ``licitacao_id``; o exercício entra na chave
    porque a consulta é recortada por ano.
    """
    canonical = json.dumps(
        {
            "ug": unidade_gestora_id,
            "exercicio": exercicio,
            "portal_id": portal_id,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def parse_licitacao(
    registro_raw: dict[str, Any],
    *,
    unidade_gestora_id: int,
    exercicio: int,
) -> dict[str, Any]:
    """Converte um registro cru do SDT na linha normalizada do staging."""
    portal_id = registro_raw.get("licitacao_id")

    # O campo numérico valor_referencia chega sempre zerado; o valor real está
    # na versão "_str" em formato BR.
    referencia_str = _clean_text(registro_raw.get("valor_referencia_str"))
    vlr_referencia = (
        _to_decimal(referencia_str)
        if referencia_str
        else _to_decimal(registro_raw.get("valor_referencia"))
    )

    sigilo = registro_raw.get("licit_processo_compra_pncp_sigilo")
    return {
        "unidade_gestora_id": unidade_gestora_id,
        "exercicio": exercicio,
        "portal_id": _to_int(portal_id),
        "numero_ano": _clean_text(registro_raw.get("licitacao_num_ano")),
        "objeto": _clean_text(registro_raw.get("licitacao_objeto")),
        "modalidade_codigo": _to_int(registro_raw.get("licitacao_modalidade")),
        "modalidade": _clean_text(registro_raw.get("licitacao_modalidade_str")),
        "modalidade_numero_ano": _clean_text(
            registro_raw.get("licitacao_modalidade_num_ano")
        ),
        "processo_compra_id": _to_int(registro_raw.get("licitacao_processo_compra_id")),
        "processo_compra_numero_ano": _clean_text(
            registro_raw.get("licitacao_processo_compra_num_ano")
        ),
        "status_codigo": _to_int(registro_raw.get("licitacao_status")),
        "status": _clean_text(registro_raw.get("licitacao_status_str")),
        "abertura_data": _to_date(registro_raw.get("licitacao_abertura_data")),
        "entrega_data": _to_date(registro_raw.get("licitacao_entrega_data")),
        "abertura_proposta_data": _to_date(
            registro_raw.get("licitacao_abertura_prop_data")
        ),
        "abertura_proposta_hora": _to_hora(
            registro_raw.get("licitacao_abertura_prop_hora_str")
        ),
        "suspensao_inicio": _to_date(registro_raw.get("licitacao_suspensao_data_ini")),
        "publicacao_data": _to_date(registro_raw.get("licitacao_data")),
        "vlr_referencia": vlr_referencia,
        "vlr_homologado": _to_decimal(registro_raw.get("licitacao_valor_homologado")),
        "percent_economicidade": _to_int(registro_raw.get("percent_economicidade")),
        "sigilo_pncp": sigilo if isinstance(sigilo, bool) else None,
        "cancela_tipo": _clean_text(registro_raw.get("licitacao_cancela_tipo_str")),
        "edital_arquivo": _clean_text(registro_raw.get("licitacao_edital_arq_nome")) or None,
        "natural_key": build_natural_key(
            unidade_gestora_id=unidade_gestora_id,
            exercicio=exercicio,
            portal_id=str(portal_id),
        ),
    }


def extract_sdt_payload(body: str) -> dict[str, Any] | None:
    """Extrai payload ``{"sdt": [...], "meta": {...}, "raw": <dict>}`` de um AJAX.

    Retorna ``None`` se o corpo não for JSON ou se o SDT estiver ausente
    (postbacks intermediários do GX). Metadados de paginação viram ``int``.
    """
    try:
        data = json.loads(body)
    except ValueError:
        return None
    for values in data.get("gxValues") or []:
        if isinstance(values, dict) and SDT_MARKER in values:
            sdt = values[SDT_MARKER]
            if not isinstance(sdt, list):
                continue
            meta = {}
            for key, marker in (
                ("pagina_atual", PAGINA_ATUAL_MARKER),
                ("qtd_paginas", QTD_PAGINAS_MARKER),
            ):
                try:
                    meta[key] = int(values.get(marker))
                except (TypeError, ValueError):
                    logger.warning(
                        "%s: metadado de paginação '%s' ausente/inválido (%r); assumindo 1 "
                        "(POSSÍVEL PERDA DE PÁGINAS)",
                        REPORT_NAME,
                        marker,
                        values.get(marker),
                    )
                    meta[key] = 1
            return {"sdt": sdt, "meta": meta, "raw": data}
    return None


async def extract_licitacoes(
    session: BrowserSession,
    ug_id: int,
    exercicio: int,
) -> AsyncGenerator[dict[str, Any]]:
    """Extrai ``licitacoes_v2`` para (UG, exercício) via browser headless.

    Fluxo no portal: abrir ``licitacoes_v2?<ug>``, preencher o exercício e
    selecionar 150 registros/página, clicar "Pesquisar"; as páginas seguintes
    vêm de cliques em "Próximo". Yield por página ``{"pagina": n,
    "payload": <json>, "registros": [...]}``.
    """
    url = f"{PORTAL_LICITACOES_URL}?{ug_id}"
    logger.info("extract_licitacoes: UG=%d exercicio=%d (%s)", ug_id, exercicio, url)

    await session.goto(url)
    await session.fill(SELECTOR_EXERCICIO, str(exercicio))
    await session.select(SELECTOR_QTD, QTD_POR_PAGINA)

    _, body = await session.capture_json(
        lambda: session.click(SELECTOR_PESQUISAR),
        contem=SDT_MARKER,
    )
    payload = extract_sdt_payload(body)
    if payload is None:
        raise RuntimeError(f"resposta AJAX sem {SDT_MARKER} para UG={ug_id} {exercicio}")

    pagina = payload["meta"]["pagina_atual"]
    qtd_paginas = min(payload["meta"]["qtd_paginas"], MAX_PAGINAS)
    registros = [
        parse_licitacao(rec, unidade_gestora_id=ug_id, exercicio=exercicio)
        for rec in payload["sdt"]
    ]
    yield {"pagina": pagina, "payload": payload["raw"], "registros": registros}

    while pagina < qtd_paginas:
        avancou = False
        for _ in range(MAX_TENTATIVAS_AVANCO):
            try:
                _, body = await session.capture_json(
                    lambda: session.click(SELECTOR_PROXIMO),
                    contem=SDT_MARKER,
                )
            except TimeoutError:
                continue
            payload = extract_sdt_payload(body)
            if payload is None or len(payload["sdt"]) == 0:
                continue
            nova_pagina = payload["meta"]["pagina_atual"]
            if nova_pagina <= pagina:
                continue
            pagina = nova_pagina
            registros = [
                parse_licitacao(rec, unidade_gestora_id=ug_id, exercicio=exercicio)
                for rec in payload["sdt"]
            ]
            yield {"pagina": pagina, "payload": payload["raw"], "registros": registros}
            avancou = True
            break
        if not avancou:
            # Portal não avançou após as tentativas: encerra sem falhar.
            break
