"""Relatório GX ``tabela_remuneracao_v2``: tabela de cargos e situações.

Schema REAL descoberto (recon R2 2026-08-26): a tela NÃO lista pessoas — é a
TABELA SALARIAL da UG, um cargo por linha, com link para o popup
``tabela_remuneracao_detalhe_v2?{portal_id}`` onde vivem classe/nível/valor.
A remuneração INDIVIDUAL (nome do servidor/vereador + valores por competência)
fica em ``folha_pagamento_v2`` (ver ``reports/folha.py``).

A resposta AJAX do GeneXus carrega a grade como HTML dentro de
``gxProps[*].TB_GRID.Caption`` (mesmo mecanismo de despesas_por_credor_v2).
Cada linha tem 4 células::

    [0] código do cargo        [2] situação ("Ativo"/"Extinto")
    [1] nome do cargo          [3] link ``detalhe_v2?<portal_id>``

Metadados de paginação ficam em ``gxValues[0]`` como strings:
``AV7pagina_atual`` / ``AV8qtd_paginas_disponiveis`` (e ``AV13total_registros``
para conferência). Páginas seguintes vêm de cliques em ``#TB_PROXIMO_ENABLED a``.

Fluxo observado no recon: o clique em "Pesquisar" fica oculto/flaky, mas a
seleção de ``#vQTD_POR_PAGINA`` dispara o postback que devolve a grade completa
— é ele que abre a extração. A tela NÃO tem filtro de mês/exercício: o recorte
é a tabela vigente da UG (snapshot corrente).
"""

import hashlib
import html
import json
import logging
import re
from collections.abc import AsyncGenerator
from typing import Any

from app.scraper.browser import BrowserSession

logger = logging.getLogger(__name__)

REPORT_NAME = "tabela_remuneracao_v2"

PORTAL_REMUNERACAO_URL = (
    "https://www.gp.srv.br/transparencia_sinop/servlet/tabela_remuneracao_v2"
)

# A grade de cargos chega como HTML dentro de TB_GRID.Caption (gxProps).
GRID_MARKER = "TB_GRID"

# Metadados de paginação (strings) em gxValues[0].
PAGINA_ATUAL_MARKER = "AV7pagina_atual"
QTD_PAGINAS_MARKER = "AV8qtd_paginas_disponiveis"

SELECTOR_QTD = "#vQTD_POR_PAGINA"
QTD_POR_PAGINA = "150"

SELECTOR_PROXIMO = "#TB_PROXIMO_ENABLED a"

MAX_TENTATIVAS_AVANCO = 3
MAX_PAGINAS = 500

MAX_DESCRIPTION_LEN = 500

_ROW_RE = re.compile(r"<tr>(.*?)</tr>", re.DOTALL)
_CELL_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_PORTAL_ID_RE = re.compile(r"tabela_remuneracao_detalhe_v2\?(\d+)")

# Índices das células esperadas na linha da grade (ver docstring do módulo).
CAMPOS_POR_INDICE = (
    "cargo_codigo",
    "cargo_nome",
    "situacao",
)


def _clean_text(value: Any) -> str:
    """Normaliza strings: strip, colapso de espaços e truncamento defensivo."""
    if value is None:
        return ""
    return " ".join(str(value).split())[:MAX_DESCRIPTION_LEN]


def build_natural_key(*, unidade_gestora_id: int, portal_id: int) -> str:
    """Hash sha256 estável de (UG, id da entrada salarial no portal).

    O ``portal_id`` vem do link de detalhamento da linha — é a identidade da
    entrada na tabela salarial e sobrevive a reordenações da grade. O código
    exibido pode se repetir entre versões Ativo/Extinto do mesmo cargo.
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
    ``cargo_codigo`` normalizado e ``portal_id`` (int ou None quando o link de
    detalhe está ausente). Linhas sem o número esperado de células são
    ignoradas com warning (drift do portal não deve derrubar a extração).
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


def transform_cargo_row(
    raw_record: dict[str, Any],
    *,
    unidade_gestora_id: int,
) -> dict[str, Any] | None:
    """Converte uma linha crua da grade na linha normalizada do staging.

    Retorna ``None`` (com warning) para linhas sem ``portal_id``, pois sem ele
    não há identidade estável para upsert idempotente.
    """
    portal_id = raw_record.get("portal_id")
    if portal_id is None:
        logger.warning(
            "cargo sem link de detalhamento (sem portal_id); linha ignorada: %r",
            raw_record.get("cargo_nome"),
        )
        return None

    codigo_texto = _clean_text(raw_record.get("cargo_codigo"))
    return {
        "unidade_gestora_id": unidade_gestora_id,
        "portal_id": portal_id,
        "cargo_codigo": int(codigo_texto) if codigo_texto.isdigit() else None,
        "cargo_nome": _clean_text(raw_record.get("cargo_nome")),
        "situacao": _clean_text(raw_record.get("situacao")),
        "natural_key": build_natural_key(
            unidade_gestora_id=unidade_gestora_id, portal_id=portal_id
        ),
    }


async def extract_remuneracao(
    session: BrowserSession,
    ug_id: int,
) -> AsyncGenerator[dict[str, Any]]:
    """Extrai ``tabela_remuneracao_v2`` para a UG via browser headless.

    Fluxo no portal (recon R2): abrir ``tabela_remuneracao_v2?<ug>`` e
    selecionar 150 registros/página — esse onchange dispara o postback AJAX
    que devolve a grade populada; páginas seguintes vêm de cliques em
    "Próximo". Yield por página ``{"pagina": n, "payload": <json>,
    "registros": [...]}``.
    """
    url = f"{PORTAL_REMUNERACAO_URL}?{ug_id}"
    logger.info("extract_remuneracao: UG=%d (%s)", ug_id, url)

    await session.goto(url)
    _, body = await session.capture_json(
        lambda: session.select(SELECTOR_QTD, QTD_POR_PAGINA),
        contem=GRID_MARKER,
    )
    payload = extract_grid_payload(body)
    if payload is None:
        raise RuntimeError(f"resposta AJAX sem {GRID_MARKER} para UG={ug_id}")

    pagina = payload["meta"]["pagina_atual"]
    qtd_paginas = min(payload["meta"]["qtd_paginas"], MAX_PAGINAS)
    registros = [
        linha
        for raw in payload["linhas"]
        if (linha := transform_cargo_row(raw, unidade_gestora_id=ug_id)) is not None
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
                if (linha := transform_cargo_row(raw, unidade_gestora_id=ug_id))
                is not None
            ]
            yield {"pagina": pagina, "payload": payload["raw"], "registros": registros}
            avancou = True
            break
        if not avancou:
            # Portal não avançou após as tentativas: encerra sem falhar.
            break
