"""Testes [UNIT] do parser de despesas em detalhe (grade HTML do GX).

100% hermético: usa o fixture integral capturado do portal
(despesas_gx_ug1_2025_p1.json, página 1 de UG=1 2025/01 com 150 registros).
"""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from app.scraper.reports.despesas_detalhe import (
    build_natural_key,
    extract_grid_payload,
    parse_grid_rows,
    transform_empenho_row,
)

FIXTURE = Path(__file__).parent / "fixtures" / "despesas_gx_ug1_2025_p1.json"


@pytest.fixture(scope="module")
def corpo_fixture() -> str:
    return FIXTURE.read_text()


def test_extract_grid_payload_encontra_grade_e_meta(corpo_fixture):
    payload = extract_grid_payload(corpo_fixture)

    assert payload is not None
    assert len(payload["linhas"]) == 150
    assert payload["meta"] == {"pagina_atual": 1, "qtd_paginas": 17}
    # raw integral preservado para auditoria
    assert payload["raw"] == json.loads(corpo_fixture)


def _caption_do_fixture(corpo_fixture: str) -> str:
    data = json.loads(corpo_fixture)
    item = next(
        it for it in data["gxProps"] if isinstance(it, dict) and "TB_GRID" in it
    )
    return item["TB_GRID"]["Caption"]


def test_primeira_linha_do_fixture_tem_campos_reais(corpo_fixture):
    primeira = parse_grid_rows(_caption_do_fixture(corpo_fixture))[0]

    # Empenho 2408, topo da ordenação decrescente do portal (jan/2025)
    assert primeira["empenho_numero"] == "2408"
    assert primeira["empenho_ano"] == "2025"
    assert primeira["tipo"] == "Estimativo"
    assert primeira["data_empenho"] == "31/01/2025"
    assert primeira["dotacao"] == "10.001.18.541.0030.1045.3390300000"
    assert primeira["credor_nome"].startswith("B & M COMERCIAL")
    assert primeira["portal_id"] == 307846


def test_transform_converte_valores_br_e_data():
    raw = {
        "empenho_numero": "123",
        "empenho_ano": "2025",
        "tipo": "Ordinário",
        "data_empenho": "15/01/2025",
        "dotacao": "14.001.10.302.0023.2102.3350430000",
        "credor_nome": "  FORNECEDOR   LTDA ",
        "vlr_empenhado": "101.000,00",
        "vlr_anulacao_empenho": "146,48",
        "vlr_liquidado": "0,00",
        "vlr_anulacao_liquidacao": "",
        "vlr_pago": None,
        "vlr_anulacao_pagamento": "1.234.567,89",
        "portal_id": 307846,
    }

    linha = transform_empenho_row(raw, unidade_gestora_id=1, exercicio=2025, mes=1)

    assert linha is not None
    assert linha["empenho_numero"] == "123"
    assert linha["empenho_ano"] == 2025
    assert linha["credor_nome"] == "FORNECEDOR LTDA"
    assert linha["vlr_empenhado"] == Decimal("101000.00")
    assert linha["vlr_anulacao_empenho"] == Decimal("146.48")
    assert linha["vlr_liquidado"] == Decimal("0.00")
    assert linha["vlr_anulacao_liquidacao"] == Decimal("0.00")
    assert linha["vlr_pago"] == Decimal("0.00")
    assert linha["vlr_anulacao_pagamento"] == Decimal("1234567.89")
    assert str(linha["data_empenho"]) == "2025-01-15"


def test_transform_sem_portal_id_retorna_none(caplog):
    raw = {
        "empenho_numero": "99",
        "empenho_ano": "2025",
        "portal_id": None,
    }
    caplog.set_level("WARNING")

    assert transform_empenho_row(raw, unidade_gestora_id=1, exercicio=2025, mes=1) is None
    assert any("portal_id" in r.message for r in caplog.records)


def test_natural_key_estavel_e_diferente_por_identidade():
    a1 = build_natural_key(unidade_gestora_id=1, portal_id=307846)
    a2 = build_natural_key(unidade_gestora_id=1, portal_id=307846)
    b = build_natural_key(unidade_gestora_id=1, portal_id=307847)
    c = build_natural_key(unidade_gestora_id=4, portal_id=307846)

    assert a1 == a2
    assert len(a1) == 64  # sha256 hex
    assert a1 != b and a1 != c


def test_payload_corrompido_vira_none():
    assert extract_grid_payload("não é json") is None
    assert extract_grid_payload('{"gxProps": [], "gxValues": []}') is None
    # grade presente mas sem linhas (postback intermediário do GX)
    vazio = '{"gxProps": [{"TB_GRID": {"Caption": "<table></table>"}}], "gxValues": []}'
    assert extract_grid_payload(vazio) is None


def test_linha_com_poucas_celulas_e_ignorada_sem_quebrar_demais():
    caption = (
        "<table><tbody>"
        "<tr><td>só</td><td>duas</td></tr>"
        "<tr><td>2408</td><td>2025</td><td>Estimativo</td><td>31/01/2025</td>"
        "<td>d</td><td>c</td><td>1,00</td><td>0,00</td><td>0,00</td><td>0,00</td>"
        "<td>0,00</td><td>0,00</td>"
        "<td><a href=\"javascript:abremodal('despesas_por_credor_detalhe_v2?42','x')\">i</a></td></tr>"
        "</tbody></table>"
    )

    linhas = parse_grid_rows(caption)

    assert len(linhas) == 1
    assert linhas[0]["empenho_numero"] == "2408"
    assert linhas[0]["portal_id"] == 42


def test_todas_as_linhas_do_fixture_tem_portal_id(corpo_fixture):
    linhas = extract_grid_payload(corpo_fixture)["linhas"]

    assert all(l["portal_id"] is not None for l in linhas)
    ids = {l["portal_id"] for l in linhas}
    assert len(ids) == 150  # identidades distintas na página
