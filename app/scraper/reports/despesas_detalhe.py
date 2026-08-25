"""Relatório GX ``despesas_por_credor_v2``: empenhos individuais (detalhe).

Schema REAL descoberto (recon R2 2026-08-24): a tela é um menu cuja consulta
de empenhos vive em ``despesas_por_credor_v2?<ug>`` — a API REST ``despesas_v1``
só traz cortes agregados por órgão, enquanto ESTA tela expõe o empenho
individual: número, ano, tipo, data, dotação (elemento de despesa), credor e
seis valores (empenhado/liquidado/pago + anulações).

A resposta AJAX do GeneXus NÃO usa SDT JSON: as linhas vêm como tabela HTML
dentro de ``gxProps[*].TB_GRID.Caption``. Cada célula ``<td>`` na ordem::

    [0] número do empenho      [7] anulação empenho
    [1] ano                    [8] valor liquidado
    [2] tipo (Ordinário...)    [9] anulação liquidação
    [3] data dd/mm/aaaa       [10] valor pagamento
    [4] dotação (20 dígitos)  [11] anulação pagamento
    [5] razão social          [12] link ``abremodal('despesas_por_credor_
    [6] valor empenhado            detalhe_v2?<portal_id>'`` → id no portal

Metadados de paginação ficam em ``gxValues[0]`` como strings:
``AV40empenho_pagina_atual`` / ``AV41empenho_qtd_paginas_disponiveis``.
Páginas seguintes vêm de cliques em ``#TB_PROXIMO_ENABLED``.

Filtro temporal: janela ``dd/mm/aaaa..dd/mm/aaaa`` sobre a DATA DO EMPENHO
(cada empenho pertence à janela da sua emissão — sem sobreposição entre meses,
a chave natural fica estável entre execuções).
"""

import calendar
import hashlib
import html
import json
import logging
import re
from collections.abc import AsyncGenerator
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.scraper.browser import BrowserSession

logger = logging.getLogger(__name__)

REPORT_NAME = "despesas_detalhe_v2"

PORTAL_DESPESAS_DETALHE_URL = (
    "https://www.gp.srv.br/transparencia_sinop/servlet/despesas_por_credor_v2"
)

# A grade de empenhos chega como HTML dentro de TB_GRID.Caption (gxProps).
GRID_MARKER = "TB_GRID"

# Metadados de paginação (strings) em gxValues[0].
PAGINA_ATUAL_MARKER = "AV40empenho_pagina_atual"
QTD_PAGINAS_MARKER = "AV41empenho_qtd_paginas_disponiveis"

SELECTOR_QTD_POR_PAGINA = "#vEMPENHO_QTD_POR_PAGINA"
QTD_POR_PAGINA = "150"  # máximo do portal: minimiza cliques de paginação
SELECTOR_DATA_INICIAL = "#vEMPENHO_DATA_INICIAL"
SELECTOR_DATA_FINAL = "#vEMPENHO_DATA_FINAL"
SELECTOR_PESQUISAR = "#BUTTON1"
SELECTOR_PROXIMO = "#TB_PROXIMO_ENABLED"

MAX_TENTATIVAS_AVANCO = 3
MAX_PAGINAS = 500

MAX_DESCRIPTION_LEN = 500
VALUE_LIMIT = Decimal(10) ** 12

_ROW_RE = re.compile(r"<tr>(.*?)</tr>", re.DOTALL)
_CELL_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_PORTAL_ID_RE = re.compile(r"despesas_por_credor_detalhe_v2\?(\d+)")

# Índices das células esperadas na linha da grade (ver docstring do módulo).
CAMPOS_POR_INDICE = (
    "empenho_numero",
    "empenho_ano",
    "tipo",
    "data_empenho",
    "dotacao",
    "credor_nome",
    "vlr_empenhado",
    "vlr_anulacao_empenho",
    "vlr_liquidado",
    "vlr_anulacao_liquidacao",
    "vlr_pago",
    "vlr_anulacao_pagamento",
)

MESES_PT: dict[int, str] = {
    1: "Janeiro",
    2: "Fevereiro",
    3: "Março",
    4: "Abril",
    5: "Maio",
    6: "Junho",
    7: "Julho",
    8: "Agosto",
    9: "Setembro",
    10: "Outubro",
    11: "Novembro",
    12: "Dezembro",
}


def _clean_text(value: Any) -> str:
    """Normaliza strings: strip, colapso de espaços e truncamento defensivo."""
    if value is None:
        return ""
    return " ".join(str(value).split())[:MAX_DESCRIPTION_LEN]


def _to_decimal(value: Any) -> Decimal:
    """Converte valores do portal (str formato BR/None) em Decimal exato.

    Mesma disciplina dos demais relatórios: NaN/Infinity/fora de faixa viram
    0.00 — uma linha malformada nunca aborta a extração nem envenena somas.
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


def _to_date_br(value: Any) -> date | None:
    """Converte ``dd/mm/aaaa`` da grade em ``date`` (inválido → None)."""
    text = str(value or "").strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()  # noqa: DTZ007 - só a data importa
        except ValueError:
            continue
    return None


def build_natural_key(*, unidade_gestora_id: int, portal_id: int) -> str:
    """Hash sha256 estável de (UG, id do empenho no portal).

    O ``portal_id`` (extraído do link de detalhamento) identifica o empenho
    globalmente no portal — independe da janela consultada e sobrevive a
    re-emissões de relatório.
    """
    canonical = json.dumps(
        {"ug": unidade_gestora_id, "portal_id": portal_id},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def parse_grid_rows(caption_html: str) -> list[dict[str, Any]]:
    """Extrai as linhas da tabela HTML de ``TB_GRID.Caption``.

    Retorna dicts crus com as chaves de :data:`CAMPOS_POR_INDICE` +
    ``portal_id`` (int ou None quando o link de detalhe está ausente).
    Linhas que não tenham ao menos o número de células esperadas são ignoradas
    com warning (drift do portal não deve derrubar a extração).
    """
    registros: list[dict[str, Any]] = []
    for row_html in _ROW_RE.findall(caption_html):
        cells = [
            _clean_text(html.unescape(_TAG_RE.sub("", cell)))
            for cell in _CELL_RE.findall(row_html)
        ]
        if len(cells) < len(CAMPOS_POR_INDICE):
            if any(cells):
                logger.warning("linha da grade com %d células (esperadas %d); ignorada",
                               len(cells), len(CAMPOS_POR_INDICE))
            continue
        registro = dict(zip(CAMPOS_POR_INDICE, cells, strict=False))
        match = _PORTAL_ID_RE.search(row_html)
        registro["portal_id"] = int(match.group(1)) if match else None
        registros.append(registro)
    return registros


def extract_grid_payload(body: str) -> dict[str, Any] | None:
    """Extrai ``{"linhas": [...], "meta": {...}, "raw": <dict>}`` de um AJAX.

    Retorna ``None`` se o corpo não for JSON, se a grade estiver ausente ou se
    não houver linhas (postbacks intermediários do GX). Metadados de paginação
    ausentes/inválidos caem em 1 com WARNING explícito (possível perda de
    páginas).
    """
    try:
        data = json.loads(body)
    except ValueError:
        return None

    meta: dict[str, int] = {}
    for values in data.get("gxValues") or []:
        if isinstance(values, dict) and PAGINA_ATUAL_MARKER in values:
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
            break

    for item in data.get("gxProps") or []:
        if isinstance(item, dict) and GRID_MARKER in item:
            caption = item[GRID_MARKER].get("Caption")
            if not isinstance(caption, str):
                continue
            linhas = parse_grid_rows(caption)
            if linhas:
                return {"linhas": linhas, "meta": meta, "raw": data}
    return None


def transform_empenho_row(
    raw_record: dict[str, Any],
    *,
    unidade_gestora_id: int,
    exercicio: int,
    mes: int,
) -> dict[str, Any] | None:
    """Converte uma linha crua da grade na linha normalizada do staging.

    Retorna ``None`` (com warning) para linhas sem ``portal_id``, pois sem ele
    não há identidade estável para upsert idempotente.
    """
    portal_id = raw_record.get("portal_id")
    if portal_id is None:
        logger.warning(
            "empenho sem link de detalhamento (sem portal_id); linha ignorada: %r",
            raw_record.get("empenho_numero"),
        )
        return None

    numero = _clean_text(raw_record.get("empenho_numero"))
    ano_texto = _clean_text(raw_record.get("empenho_ano"))
    return {
        "unidade_gestora_id": unidade_gestora_id,
        "exercicio": exercicio,
        "mes": mes,
        "portal_id": portal_id,
        "empenho_numero": numero,
        "empenho_ano": int(ano_texto) if ano_texto.isdigit() else None,
        "tipo": _clean_text(raw_record.get("tipo")),
        "data_empenho": _to_date_br(raw_record.get("data_empenho")),
        "dotacao": _clean_text(raw_record.get("dotacao")),
        "credor_nome": _clean_text(raw_record.get("credor_nome")),
        "vlr_empenhado": _to_decimal(raw_record.get("vlr_empenhado")),
        "vlr_anulacao_empenho": _to_decimal(raw_record.get("vlr_anulacao_empenho")),
        "vlr_liquidado": _to_decimal(raw_record.get("vlr_liquidado")),
        "vlr_anulacao_liquidacao": _to_decimal(raw_record.get("vlr_anulacao_liquidacao")),
        "vlr_pago": _to_decimal(raw_record.get("vlr_pago")),
        "vlr_anulacao_pagamento": _to_decimal(raw_record.get("vlr_anulacao_pagamento")),
        "natural_key": build_natural_key(
            unidade_gestora_id=unidade_gestora_id, portal_id=portal_id
        ),
    }


async def extract_despesas_detalhe(
    session: BrowserSession,
    ug_id: int,
    exercicio: int,
    mes: int,
) -> AsyncGenerator[dict[str, Any]]:
    """Extrai os empenhos emitidos em (UG, exercício, mês) via browser headless.

    Fluxo no portal: abrir ``despesas_por_credor_v2?<ug>``, selecionar 150
    registros/página, preencher a janela de datas do mês e clicar "Pesquisar";
    as páginas seguintes vêm de cliques em "Próximo". Yield por página
    ``{"pagina": n, "payload": <json bruto>, "registros": [...]}``.
    """
    if mes not in MESES_PT:
        raise ValueError(f"mês inválido: {mes!r} (a extração exige um mês específico)")

    url = f"{PORTAL_DESPESAS_DETALHE_URL}?{ug_id}"
    logger.info(
        "extract_despesas_detalhe: UG=%d exercicio=%d mes=%d (%s)", ug_id, exercicio, mes, url
    )

    await session.goto(url)
    await session.select(SELECTOR_QTD_POR_PAGINA, QTD_POR_PAGINA)
    ultimo_dia = calendar.monthrange(exercicio, mes)[1]
    await session.fill(SELECTOR_DATA_INICIAL, f"01/{mes:02d}/{exercicio}")
    await session.fill(SELECTOR_DATA_FINAL, f"{ultimo_dia:02d}/{mes:02d}/{exercicio}")

    _, body = await session.capture_json(
        lambda: session.click(SELECTOR_PESQUISAR),
        contem=GRID_MARKER,
    )
    payload = extract_grid_payload(body)
    if payload is None:
        raise RuntimeError(
            f"resposta AJAX sem grade populada ({GRID_MARKER}) para UG={ug_id} {exercicio}/{mes}"
        )

    pagina = payload["meta"]["pagina_atual"]
    qtd_paginas = min(payload["meta"]["qtd_paginas"], MAX_PAGINAS)
    registros = [
        linha
        for raw in payload["linhas"]
        if (linha := transform_empenho_row(
            raw, unidade_gestora_id=ug_id, exercicio=exercicio, mes=mes
        )) is not None
    ]
    yield {"pagina": pagina, "payload": payload["raw"], "registros": registros}

    while pagina < qtd_paginas:
        avancou = False
        for _ in range(MAX_TENTATIVAS_AVANCO):
            try:
                _, body = await session.capture_json(
                    lambda: session.click(SELECTOR_PROXIMO),
                    contem=GRID_MARKER,
                )
            except TimeoutError:
                continue
            payload = extract_grid_payload(body)
            if payload is None or len(payload["linhas"]) == 0:
                continue
            nova_pagina = payload["meta"]["pagina_atual"]
            if nova_pagina <= pagina:
                continue
            pagina = nova_pagina
            registros = [
                linha
                for raw in payload["linhas"]
                if (linha := transform_empenho_row(
                    raw, unidade_gestora_id=ug_id, exercicio=exercicio, mes=mes
                )) is not None
            ]
            yield {"pagina": pagina, "payload": payload["raw"], "registros": registros}
            avancou = True
            break
        if not avancou:
            # Portal não avançou após as tentativas: encerra sem falhar.
            break
