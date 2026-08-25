"""Testes [UNIT] do parser de folha de pagamento contra fixtures reais."""

import json
from pathlib import Path

from app.scraper.reports.folha import (
    REPORT_NAME,
    SDT_MARKER,
    build_natural_key,
    extract_grid_payload,
    parse_grid_rows,
    transform_folha_row,
)

FIXTURES = Path(__file__).parent / "fixtures"

UG, ANO, MES = 6, 2025, 7


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def _caption_real() -> str:
    """Caption da grade no fixture real (posição em gxProps pode variar)."""
    for item in _load("folha_ug6_2025_07_p1.json").get("gxProps", []):
        tb = item.get("TB_GRID")
        if isinstance(tb, dict) and tb.get("Caption"):
            return tb["Caption"]
    raise AssertionError("grade não encontrada no fixture")


def test_extract_grid_payload_fixture_real():
    payload = extract_grid_payload(
        (FIXTURES / "folha_ug6_2025_07_p1.json").read_text()
    )

    assert payload is not None
    assert len(payload["linhas"]) == 159
    assert SDT_MARKER in json.dumps(payload["raw"])


def test_extract_grid_payload_exige_sdt_e_grade():
    # sem o marcador do SDT nem entra (postback intermediário)
    corpo_sem_sdt = json.dumps({"gxValues": [{}], "gxProps": []})
    assert extract_grid_payload(corpo_sem_sdt) is None
    assert extract_grid_payload("não é json") is None

    # SDT presente mas grade vazia → None
    vazio = json.dumps(
        {
            "gxValues": [{"AV21sdt_folha_pagamento_item": {}}],
            "gxProps": [{"TB_GRID": {"Caption": "<table></table>"}}],
        }
    )
    assert extract_grid_payload(vazio) is None


def test_parse_primeira_linha_valores_exatos():
    linhas = parse_grid_rows(_caption_real())
    primeira = linhas[0]

    assert primeira["servidor_nome"] == "ADEILTON DE SOUZA NOGUEIRA"
    assert primeira["cargo"] == "ASSISTENTE PARLAMENTAR I"
    assert primeira["vlr_proventos"] == "5.907,98"
    assert primeira["status"] == "Exercício"
    # link: competencia_id, folha_mensal_id, servidor_id, matricula
    assert primeira["competencia_portal_id"] == 926
    assert primeira["portal_id"] == 3354887
    assert primeira["servidor_id"] == 18335
    assert primeira["matricula"] == 1069


def test_parse_fixture_real_tem_14_vereadores():
    """🎯 UG6 = Câmara: a folha lista os vereadores nominalmente."""
    linhas = parse_grid_rows(_caption_real())

    vereadores = [l for l in linhas if l["cargo"].upper() == "VEREADOR"]
    assert len(vereadores) == 14
    nomes = {l["servidor_nome"] for l in vereadores}
    assert "ADEMIR ANTONIO DEBORTOLI" in nomes
    # todos com identidade completa no link
    for v in vereadores:
        assert v["portal_id"] and v["servidor_id"] and v["competencia_portal_id"]


def test_parse_edge_valores_br_sentinelas():
    linhas = parse_grid_rows(
        _load("folha_sdt_edge.json")["gxProps"][0]["TB_GRID"]["Caption"]
    )
    assert len(linhas) == 4  # edge: estrutura fixa e controlada

    negativo = next(l for l in linhas if l["servidor_nome"] == "SERVIDOR NEGATIVO")
    assert negativo["vlr_proventos"] == "R$ -1.234,56"  # cru; transform normaliza
    assert negativo["vlr_descontos"] == ""  # vazio → 0.00 no transform
    assert negativo["status"] == ""

    sem_link = next(l for l in linhas if l["servidor_nome"] == "SEM LINK DE DETALHE")
    assert sem_link["portal_id"] is None

    sem_matricula = next(l for l in linhas if l["servidor_nome"] == "MATRICULA AUSENTE")
    assert sem_matricula["matricula"] is None
    assert sem_matricula["portal_id"] == 9000003


def test_transform_normaliza_valores_e_chaves():
    linhas = parse_grid_rows(
        _load("folha_sdt_edge.json")["gxProps"][0]["TB_GRID"]["Caption"]
    )

    boa = transform_folha_row(linhas[0], unidade_gestora_id=UG, exercicio=ANO, mes=MES)
    assert boa["unidade_gestora_id"] == UG
    assert boa["exercicio"] == ANO
    assert boa["mes"] == MES
    assert boa["portal_id"] == 9000001
    assert boa["servidor_id"] == 70001
    assert boa["matricula"] == 100
    assert boa["cargo"] == "VEREADOR"
    assert str(boa["vlr_proventos"]) == "21326.70"
    assert str(boa["vlr_liquido"]) == "16709.02"
    assert boa["natural_key"] == build_natural_key(
        unidade_gestora_id=UG, exercicio=ANO, mes=MES, portal_id=9000001
    )

    negativo = transform_folha_row(
        next(l for l in linhas if l["servidor_nome"] == "SERVIDOR NEGATIVO"),
        unidade_gestora_id=UG,
        exercicio=ANO,
        mes=MES,
    )
    assert negativo["vlr_proventos"] < 0  # R$ -1.234,56
    assert str(negativo["vlr_proventos"]) == "-1234.56"
    assert negativo["vlr_descontos"] == 0  # vazio → 0.00
    assert negativo["status"] == ""

    # linha sem portal_id não tem identidade estável: ignorada
    assert (
        transform_folha_row(
            next(l for l in linhas if l["portal_id"] is None),
            unidade_gestora_id=UG,
            exercicio=ANO,
            mes=MES,
        )
        is None
    )


def test_natural_key_estavel_e_recortada_por_competencia():
    k1 = build_natural_key(unidade_gestora_id=UG, exercicio=ANO, mes=MES, portal_id=9000001)
    k2 = build_natural_key(unidade_gestora_id=UG, exercicio=ANO, mes=MES, portal_id=9000001)

    assert k1 == k2
    assert len(k1) == 64

    outras = [
        build_natural_key(unidade_gestora_id=1, exercicio=ANO, mes=MES, portal_id=9000001),
        build_natural_key(unidade_gestora_id=UG, exercicio=ANO, mes=8, portal_id=9000001),
        build_natural_key(unidade_gestora_id=UG, exercicio=2024, mes=MES, portal_id=9000001),
        build_natural_key(unidade_gestora_id=UG, exercicio=ANO, mes=MES, portal_id=9000002),
    ]
    assert len({k1, *outras}) == 5


def test_report_name():
    assert REPORT_NAME == "folha_pagamento_v2"
