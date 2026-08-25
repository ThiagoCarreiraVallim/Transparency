"""Relatório GX ``folha_pagamento_v2``: remuneração individual por competência.

Schema REAL descoberto (recon R2 2026-08-26): a folha completa da competência
chega em UMA resposta AJAX (sem paginação — 5.040 linhas / 2 MB na UG1). O SDT
``AV21sdt_folha_pagamento_item`` traz apenas a PRIMEIRA linha como dict; a
listagem real vive como tabela HTML em ``gxProps[*].TB_GRID.Caption``. Cada
linha tem 7 células::

    [0] nome do servidor       [4] valor líquido (BR)
    [1] cargo                  [5] status ("Exercício", "Férias"...)
    [2] total proventos (BR)   [6] link ``folha_pagamento_detalhe_v2?
    [3] total descontos (BR)       <competencia_id>,<folha_mensal_id>,
                                   <servidor_id>,<matricula>``

O link de detalhe fornece as identidades do portal: ``folha_mensal_id`` é o
id do registro de folha (estável por servidor+competência), usado como
``portal_id``; ``competencia_id`` é opaco no portal (981 = "08/2026" etc.) e
é resolvido aqui pelo próprio link.

Filtro temporal: ``#vCOMPETENCIA_ID`` é um ``<select>`` cujos labels são
"MM/YYYY" — seleciona-se por label e clica "Pesquisar". Competências futuras
ainda não publicadas retornam grade parcial/vazia.
"""

import hashlib
import html
import json
import logging
import re
from collections.abc import AsyncGenerator
from decimal import Decimal, InvalidOperation
from typing import Any

from app.scraper.browser import BrowserSession

logger = logging.getLogger(__name__)

REPORT_NAME = "folha_pagamento_v2"

PORTAL_FOLHA_URL = (
    "https://www.gp.srv.br/transparencia_sinop/servlet/folha_pagamento_v2"
)

# Marcador presente em toda resposta AJAX que carrega o SDT populado.
SDT_MARKER = "AV21sdt_folha_pagamento_item"

# A listagem real vem como HTML dentro de TB_GRID.Caption (gxProps).
GRID_MARKER = "TB_GRID"

SELECTOR_COMPETENCIA = "#vCOMPETENCIA_ID"
SELECTOR_PESQUISAR = "#BUTTON1"

MAX_DESCRIPTION_LEN = 500
VALUE_LIMIT = Decimal(10) ** 12

_ROW_RE = re.compile(r"<tr>(.*?)</tr>", re.DOTALL)
_CELL_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_LINK_RE = re.compile(
    r"folha_pagamento_detalhe_v2\?(\d+),(\d+),(\d+)(?:,(\d+))?"
)

# Índices das células esperadas na linha da grade (ver docstring do módulo).
CAMPOS_POR_INDICE = (
    "servidor_nome",
    "cargo",
    "vlr_proventos",
    "vlr_descontos",
    "vlr_liquido",
    "status",
)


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


def build_natural_key(
    *, unidade_gestora_id: int, exercicio: int, mes: int, portal_id: int
) -> str:
    """Hash sha256 estável de (UG, exercício, mês, folha_mensal_id).

    O ``folha_mensal_id`` (link de detalhamento) identifica o registro de folha
    do servidor naquela competência; UG/exercício/mês entram na chave porque a
    consulta é recortada por competência.
    """
    canonical = json.dumps(
        {
            "ug": unidade_gestora_id,
            "exercicio": exercicio,
            "mes": mes,
            "portal_id": portal_id,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def parse_grid_rows(caption_html: str) -> list[dict[str, Any]]:
    """Extrai as linhas da tabela HTML de ``TB_GRID.Caption``.

    Retorna dicts crus com as chaves de :data:`CAMPOS_POR_INDICE` + os ids do
    link de detalhe (``competencia_portal_id``, ``portal_id``, ``servidor_id``,
    ``matricula`` — int ou None quando ausentes). Linhas sem o número esperado
    de células são ignoradas com warning.
    """
    registros: list[dict[str, Any]] = []
    for row_html in _ROW_RE.findall(caption_html):
        cells = [
            _clean_text(html.unescape(_TAG_RE.sub("", cell)))
            for cell in _CELL_RE.findall(row_html)
        ]
        if len(cells) < len(CAMPOS_POR_INDICE):
            if any(cells):
                logger.warning(
                    "linha da grade com %d células (esperadas %d); ignorada",
                    len(cells),
                    len(CAMPOS_POR_INDICE),
                )
            continue
        registro = dict(zip(CAMPOS_POR_INDICE, cells, strict=False))
        match = _LINK_RE.search(row_html)
        if match:
            (
                competencia,
                portal_id,
                servidor_id,
                matricula,
            ) = match.groups()
            registro["competencia_portal_id"] = int(competencia)
            registro["portal_id"] = int(portal_id)
            registro["servidor_id"] = int(servidor_id)
            registro["matricula"] = int(matricula) if matricula else None
        else:
            registro["competencia_portal_id"] = None
            registro["portal_id"] = None
            registro["servidor_id"] = None
            registro["matricula"] = None
        registros.append(registro)
    return registros


def extract_grid_payload(body: str) -> dict[str, Any] | None:
    """Extrai ``{"linhas": [...], "raw": <dict>}`` de uma resposta AJAX.

    Exige o marcador do SDT (postback válido) E a grade com linhas; retorna
    ``None`` caso contrário (corpos intermediários do GX).
    """
    if SDT_MARKER not in body:
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return None

    for item in data.get("gxProps") or []:
        if isinstance(item, dict) and GRID_MARKER in item:
            caption = item[GRID_MARKER].get("Caption")
            if not isinstance(caption, str):
                continue
            linhas = parse_grid_rows(caption)
            if linhas:
                return {"linhas": linhas, "raw": data}
    return None


def transform_folha_row(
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
            "folha sem link de detalhamento (sem portal_id); linha ignorada: %r",
            raw_record.get("servidor_nome"),
        )
        return None

    return {
        "unidade_gestora_id": unidade_gestora_id,
        "exercicio": exercicio,
        "mes": mes,
        "competencia_portal_id": raw_record.get("competencia_portal_id"),
        "portal_id": portal_id,
        "servidor_id": raw_record.get("servidor_id"),
        "matricula": raw_record.get("matricula"),
        "servidor_nome": _clean_text(raw_record.get("servidor_nome")),
        "cargo": _clean_text(raw_record.get("cargo")),
        "status": _clean_text(raw_record.get("status")),
        "vlr_proventos": _to_decimal(raw_record.get("vlr_proventos")),
        "vlr_descontos": _to_decimal(raw_record.get("vlr_descontos")),
        "vlr_liquido": _to_decimal(raw_record.get("vlr_liquido")),
        "natural_key": build_natural_key(
            unidade_gestora_id=unidade_gestora_id,
            exercicio=exercicio,
            mes=mes,
            portal_id=portal_id,
        ),
    }


async def extract_folha(
    session: BrowserSession,
    ug_id: int,
    exercicio: int,
    mes: int,
) -> AsyncGenerator[dict[str, Any]]:
    """Extrai ``folha_pagamento_v2`` para (UG, competência) via browser headless.

    Fluxo no portal: abrir ``folha_pagamento_v2?<ug>``, selecionar a
    competência por label "MM/YYYY" e clicar "Pesquisar"; a resposta única
    traz a folha inteira da competência (sem paginação). Yield de um único
    lote ``{"pagina": 1, "payload": <json>, "registros": [...]}``.
    """
    if not 1 <= mes <= 12:
        raise ValueError(f"mês inválido: {mes!r}")

    url = f"{PORTAL_FOLHA_URL}?{ug_id}"
    label = f"{mes:02d}/{exercicio}"
    logger.info(
        "extract_folha: UG=%d competência=%s (%s)", ug_id, label, url
    )

    await session.goto(url)
    # select_option(label=...) falha se a competência não existir no portal.
    await session.select(SELECTOR_COMPETENCIA, label, by_label=True)

    _, body = await session.capture_json(
        lambda: session.click(SELECTOR_PESQUISAR),
        contem=SDT_MARKER,
    )
    payload = extract_grid_payload(body)
    if payload is None:
        raise RuntimeError(
            f"resposta AJAX sem {GRID_MARKER} populado para UG={ug_id} {label}"
        )

    registros = [
        linha
        for raw in payload["linhas"]
        if (
            linha := transform_folha_row(
                raw, unidade_gestora_id=ug_id, exercicio=exercicio, mes=mes
            )
        )
        is not None
    ]
    yield {"pagina": 1, "payload": payload["raw"], "registros": registros}
