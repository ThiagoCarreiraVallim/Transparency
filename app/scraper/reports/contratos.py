"""Relatório ``contratos_v2``: extração via browser e normalização do SDT.

Schema REAL descoberto (recon R1 2026-08-22): a listagem vive em
``contratos_v2?0,<ug>`` com filtro de exercício (``#vEXERCICIO_ANO_FILTRO``);
ao clicar "Pesquisar" o GeneXus responde por AJAX com JSON cujo
``gxValues[*].AV32sdt_contratos`` traz os contratos paginados (não há tabela
server-rendered). Paginação via clique em ``#TB_PROXIMO_ENABLED a``; metadados
``AV28pagina_atual`` / ``AV36total_registros`` / ``AV29qtd_paginas_disponiveis``
(chegam como strings).

Cada registro do SDT::

    {
      "contrato_id": 4563,                       # int, único no portal
      "contrato_num_ano": "00000142/2025",       # NÃO é único entre linhas
      "contrato_situacao": 0, "contrato_situacao_str": "EM EXECUÇÃO",
      "contrato_vig_ini": "2025-12-23",          # ISO; sentinelas "0000-00-00"
      "contrato_vig_fim": "2026-12-23",
      "contrato_tipo": 0, "contrato_tipo_str": "02 - Compra",
      "contrato_fornecedor_nome": "...", "contrato_fornecedor_cpf_cnpj": "...",
      "contrato_valor": 239999.99,               # int | float
      "contrato_objetivo": "...",
      "contrato_aditivo_vig": "0000-00-00"       # nova vigência (aditivo)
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

REPORT_NAME = "contratos_v2"

PORTAL_CONTRATOS_URL = (
    "https://www.gp.srv.br/transparencia_sinop/servlet/contratos_v2"
)

# Marcador presente em toda resposta AJAX que carrega o SDT populado.
SDT_MARKER = "AV32sdt_contratos"

# Metadados de paginação do GX (valores string).
PAGINA_ATUAL_MARKER = "AV28pagina_atual"
QTD_PAGINAS_MARKER = "AV29qtd_paginas_disponiveis"

QTD_POR_PAGINA = "150"

# Postbacks repetidos do GX podem devolver a mesma página; tenta de novo.
MAX_TENTATIVAS_AVANCO = 3

SELECTOR_EXERCICIO = "#vEXERCICIO_ANO_FILTRO"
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
    """Converte valores do portal (int/float/str/None) em Decimal exato.

    Mesma disciplina de despesas/receitas: NaN/Infinity/fora de faixa viram
    ``0.00`` — uma linha malformada nunca aborta a extração.
    """
    if value is None or value == "":
        return Decimal("0.00")
    if isinstance(value, Decimal):
        d = value
    else:
        # float -> str evita ruído binário (252826984.3 vira exatamente esse texto)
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


def build_natural_key(
    *, unidade_gestora_id: int, exercicio: int, portal_id: int
) -> str:
    """Hash sha256 estável de (UG, exercício, contrato_id).

    ``contrato_num_ano`` NÃO é único (recon: 139 distintos em 140 linhas), então
    o identificador do portal é o ``contrato_id``. O exercício entra na chave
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


def parse_contrato(
    registro_raw: dict[str, Any],
    *,
    unidade_gestora_id: int,
    exercicio: int,
) -> dict[str, Any]:
    """Converte um registro cru do SDT na linha normalizada do staging."""
    portal_id = registro_raw.get("contrato_id")
    return {
        "unidade_gestora_id": unidade_gestora_id,
        "exercicio": exercicio,
        "portal_id": _to_int(portal_id),
        "numero_ano": _clean_text(registro_raw.get("contrato_num_ano")),
        "fornecedor_nome": _clean_text(registro_raw.get("contrato_fornecedor_nome")),
        "fornecedor_cpf_cnpj": _clean_text(
            registro_raw.get("contrato_fornecedor_cpf_cnpj")
        ),
        "objeto": _clean_text(registro_raw.get("contrato_objetivo")),
        "situacao_codigo": _to_int(registro_raw.get("contrato_situacao")),
        "situacao": _clean_text(registro_raw.get("contrato_situacao_str")),
        "tipo_codigo": _to_int(registro_raw.get("contrato_tipo")),
        "tipo": _clean_text(registro_raw.get("contrato_tipo_str")),
        "vigencia_inicio": _to_date(registro_raw.get("contrato_vig_ini")),
        "vigencia_fim": _to_date(registro_raw.get("contrato_vig_fim")),
        "nova_vigencia": _to_date(registro_raw.get("contrato_aditivo_vig")),
        "vlr_contrato": _to_decimal(registro_raw.get("contrato_valor")),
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


async def extract_contratos(
    session: BrowserSession,
    ug_id: int,
    exercicio: int,
) -> AsyncGenerator[dict[str, Any]]:
    """Extrai ``contratos_v2`` para (UG, exercício) via browser headless.

    Fluxo no portal: abrir ``contratos_v2?0,<ug>``, selecionar exercício e
    150 registros/página, clicar "Pesquisar"; as páginas seguintes vêm de
    cliques em "Próximo". Yield por página ``{"pagina": n, "payload": <json>,
    "registros": [...]}``.
    """
    url = f"{PORTAL_CONTRATOS_URL}?0,{ug_id}"
    logger.info("extract_contratos: UG=%d exercicio=%d (%s)", ug_id, exercicio, url)

    await session.goto(url)
    await session.select(SELECTOR_EXERCICIO, str(exercicio))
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
        parse_contrato(rec, unidade_gestora_id=ug_id, exercicio=exercicio)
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
                parse_contrato(rec, unidade_gestora_id=ug_id, exercicio=exercicio)
                for rec in payload["sdt"]
            ]
            yield {"pagina": pagina, "payload": payload["raw"], "registros": registros}
            avancou = True
            break
        if not avancou:
            # Portal não avançou após as tentativas: encerra sem falhar.
            break
