"""Relatório ``receitas_v2``: extração via browser e normalização do SDT.

Schema REAL descoberto (recon 2026-08-22, recon7.py): a consulta é feita em
``receitas_v2?<ug>`` selecionando exercício/mês e clicando "Pesquisar"; o
GeneXus responde por AJAX com JSON cujo ``gxValues[*].AV19sdt_receitas`` traz
a árvore de receitas já estruturada (não há tabela server-rendered).

Cada registro do SDT::

    {
      "especificacao_receita_codigo": "11125001000000",   # 14 dígitos
      "especificacao_receita_cod_masc": "1.1.1.2.50.0.1.00.00.00",
      "especificacao_receita_desc": "IMPOSTO ... - PRINCIPAL",
      "especificacao_receita_pai": "11120000000000",       # zeros = raiz
      "valor_orcado": 85039267.25, "valor_ate_mes": ...,
      "valor_mes": ..., "valor_a_arrecadar": ..., "percent": 0.02,
      "grau": 8,                                            # nível na árvore
      "fonte_recurso_codigo": "", "fonte_recurso_descricao": ""
    }

Linhas de detalhamento por fonte de recurso usam ``codigo`` com sufixo
``_<n>`` (ex.: ``11125001000000_001``) e ``cod_masc`` literal
"Fonte de Recurso:" — o sufixo garante unicidade dentro da resposta.
"""

import hashlib
import json
import logging
from collections.abc import AsyncGenerator
from decimal import Decimal, InvalidOperation
from typing import Any

from app.scraper.browser import BrowserSession

logger = logging.getLogger(__name__)

REPORT_NAME = "receitas_v2"

PORTAL_RECEITAS_URL = (
    "https://www.gp.srv.br/transparencia_sinop/servlet/receitas_v2"
)

# Marcador presente em toda resposta AJAX que carrega o SDT populado.
SDT_MARKER = "AV19sdt_receitas"

MAX_DESCRIPTION_LEN = 500
VALUE_LIMIT = Decimal(10) ** 12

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
    """Converte valores do portal (float/str/None) em Decimal com precisão exata.

    Mesma disciplina de despesas: NaN/Infinity/fora de faixa viram 0.00 — uma
    linha malformada nunca aborta a extração nem envenena agregações.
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
    *, unidade_gestora_id: int, exercicio: int, mes: int, codigo: str
) -> str:
    """Hash sha256 estável de (UG, exercício, mês, código da receita).

    O código já é único dentro da resposta (linhas de fonte de recurso recebem
    sufixo ``_<n>``), então não há necessidade de contador de ocorrência.
    """
    canonical = json.dumps(
        {
            "ug": unidade_gestora_id,
            "exercicio": exercicio,
            "mes": mes,
            "codigo": codigo,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def parse_receita(
    registro_raw: dict[str, Any],
    *,
    unidade_gestora_id: int,
    exercicio: int,
    mes: int,
) -> dict[str, Any]:
    """Converte um registro cru do SDT na linha normalizada do staging."""
    codigo = _clean_text(registro_raw.get("especificacao_receita_codigo"))
    pai = _clean_text(registro_raw.get("especificacao_receita_pai"))
    return {
        "unidade_gestora_id": unidade_gestora_id,
        "exercicio": exercicio,
        "mes": mes,
        "codigo": codigo,
        "descricao": _clean_text(registro_raw.get("especificacao_receita_desc")),
        "nivel": int(registro_raw["grau"]) if registro_raw.get("grau") is not None else None,
        # Convenção do portal: pai com todos os zeros representa a raiz.
        "pai_codigo": None if set(pai) <= {"0"} and pai != "" else (pai or None),
        "vlr_orcado": _to_decimal(registro_raw.get("valor_orcado")),
        "vlr_ate_mes": _to_decimal(registro_raw.get("valor_ate_mes")),
        "vlr_no_mes": _to_decimal(registro_raw.get("valor_mes")),
        "vlr_a_arrecadar": _to_decimal(registro_raw.get("valor_a_arrecadar")),
        "natural_key": build_natural_key(
            unidade_gestora_id=unidade_gestora_id,
            exercicio=exercicio,
            mes=mes,
            codigo=codigo,
        ),
    }


def extract_sdt_payload(body: str) -> dict[str, Any] | None:
    """Extrai o payload ``{"sdt": [...], "raw": <dict>}`` de um corpo AJAX.

    Retorna ``None`` se o corpo não for o JSON esperado ou se o SDT estiver
    ausente (respostas de postback intermediário do GX).
    """
    try:
        data = json.loads(body)
    except ValueError:
        return None
    for values in data.get("gxValues") or []:
        if isinstance(values, dict) and SDT_MARKER in values:
            sdt = values[SDT_MARKER]
            if isinstance(sdt, list):
                return {"sdt": sdt, "raw": data}
    return None


async def extract_receitas(
    session: BrowserSession,
    ug_id: int,
    exercicio: int,
    mes: int,
) -> AsyncGenerator[dict[str, Any]]:
    """Extrai ``receitas_v2`` para (UG, exercício, mês) via browser headless.

    Fluxo no portal: abrir ``receitas_v2?<ug>``, selecionar exercício e mês
    (postbacks AJAX do GX) e clicar "Pesquisar"; a resposta com o SDT é
    capturada da rede. Yield único ``{"pagina": 1, "payload": <json bruto>,
    "registros": [...]}`` — o relatório não tem paginação.
    """
    if mes not in MESES_PT:
        raise ValueError(f"mês inválido: {mes!r} (o portal exige um mês específico)")

    url = f"{PORTAL_RECEITAS_URL}?{ug_id}"
    logger.info("extract_receitas: UG=%d exercicio=%d mes=%d (%s)", ug_id, exercicio, mes, url)

    await session.goto(url)
    await session.select("#vEXERCICIO", str(exercicio))
    await session.select("#vMES", MESES_PT[mes], by_label=True)

    _, body = await session.capture_json(
        lambda: session.click('input[title="Pesquisar"]'),
        contem=SDT_MARKER,
    )
    payload = extract_sdt_payload(body)
    if payload is None:
        raise RuntimeError(f"resposta AJAX sem {SDT_MARKER} para UG={ug_id} {exercicio}/{mes}")

    registros = [
        parse_receita(rec, unidade_gestora_id=ug_id, exercicio=exercicio, mes=mes)
        for rec in payload["sdt"]
    ]
    yield {"pagina": 1, "payload": payload["raw"], "registros": registros}
