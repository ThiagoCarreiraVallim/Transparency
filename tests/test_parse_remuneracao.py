"""Testes [UNIT] do parser de remuneração (tabela de cargos) contra fixtures reais."""

import json
from pathlib import Path

from app.scraper.reports.remuneracao import (
    GRID_MARKER,
    REPORT_NAME,
    build_natural_key,
    extract_grid_payload,
    parse_grid_rows,
    transform_cargo_row,
)

FIXTURES = Path(__file__).parent / "fixtures"

UG = 6


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def _caption_real() -> str:
    """Caption da grade no fixture real (posição em gxProps pode variar)."""
    for item in _load("remuneracao_ug6_2026_p1.json").get("gxProps", []):
        tb = item.get("TB_GRID")
        if isinstance(tb, dict) and tb.get("Caption"):
            return tb["Caption"]
    raise AssertionError("grade não encontrada no fixture")


def _edge_linhas() -> list[dict]:
    body = _load("remuneracao_sdt_edge.json")
    payload = extract_grid_payload(json.dumps(body))
    assert payload is not None
    return payload["linhas"]


def test_extract_grid_payload_fixture_real():
    payload = extract_grid_payload(
        (FIXTURES / "remuneracao_ug6_2026_p1.json").read_text()
    )

    assert payload is not None
    assert len(payload["linhas"]) == 42
    # metadados de paginação chegam como string e viram int
    assert payload["meta"] == {"pagina_atual": 1, "qtd_paginas": 1}


def test_extract_grid_payload_rejeita_corpos_sem_grade():
    assert extract_grid_payload("não é json") is None
    assert extract_grid_payload('{"gxProps": [{"outra": 1}]}') is None
    # grade presente mas vazia (postback intermediário) → None
    vazio = '{"gxValues": [], "gxProps": [{"TB_GRID": {"Caption": "<table></table>"}}]}'
    assert extract_grid_payload(vazio) is None


def test_parse_primeira_linha_valores_exatos():
    caption = _caption_real()
    linhas = parse_grid_rows(caption)
    primeira = linhas[0]

    assert primeira["cargo_codigo"] == "38"
    assert primeira["cargo_nome"] == "ADVOGADO"
    assert primeira["situacao"] == "Ativo"
    assert primeira["portal_id"] == 1206


def test_parse_fixture_real_tem_42_cargos_e_vereador():
    linhas = parse_grid_rows(_caption_real())

    assert len(linhas) == 42
    nomes = {l["cargo_nome"] for l in linhas}
    # a Câmara tem cargos parlamentares; o cargo VEREADOR pode não existir na
    # tabela salarial — mas ASSISTENTE PARLAMENTAR sim (recon 2026-08-26)
    assert any("PARLAMENTAR" in n for n in nomes)
    situacoes = {l["situacao"] for l in linhas}
    assert situacoes <= {"Ativo", "Extinto", ""}
    # todos com link de detalhe
    assert all(l["portal_id"] is not None for l in linhas)


def test_parse_edge_sentinelas_e_drift():
    linhas = _edge_linhas()

    sem_codigo = next(l for l in linhas if "SEM CÓDIGO" in l["cargo_nome"])
    assert sem_codigo["cargo_codigo"] == "N/D"  # cru; transform normaliza
    assert sem_codigo["portal_id"] == 9003
    assert sem_codigo["situacao"] == ""

    espacos = next(l for l in linhas if "DUPLOS" in l["cargo_nome"])
    assert espacos["cargo_nome"] == "ESPAÇOS DUPLOS"  # colapso de espaços
    assert espacos["portal_id"] == 99999999

    extinto = next(l for l in linhas if l["portal_id"] == 9002)
    assert extinto["situacao"] == "Extinto"


def test_transform_normaliza_e_descarta_sem_portal_id():
    linhas = _edge_linhas()

    boa = transform_cargo_row(linhas[0], unidade_gestora_id=UG)
    assert boa == {
        "unidade_gestora_id": UG,
        "portal_id": 9001,
        "cargo_codigo": 7,
        "cargo_nome": "VEREADOR",
        "situacao": "Ativo",
        "natural_key": build_natural_key(unidade_gestora_id=UG, portal_id=9001),
    }

    # código não numérico → None; entidade HTML resolvida
    ruim = transform_cargo_row(
        next(l for l in linhas if "SEM CÓDIGO" in l["cargo_nome"]),
        unidade_gestora_id=UG,
    )
    assert ruim["cargo_codigo"] is None
    assert "&" in ruim["cargo_nome"]
    assert ruim["portal_id"] == 9003

    # sem portal_id não há identidade estável: linha ignorada
    assert (
        transform_cargo_row(
            next(l for l in linhas if l["portal_id"] is None),
            unidade_gestora_id=UG,
        )
        is None
    )


def test_cargo_mesmo_nome_chaves_distintas():
    """VEREADOR Ativo e Extinto compartilham nome; identidade é o portal_id."""
    linhas = _edge_linhas()
    k1 = transform_cargo_row(linhas[0], unidade_gestora_id=UG)["natural_key"]
    k2 = transform_cargo_row(linhas[2], unidade_gestora_id=UG)["natural_key"]
    assert k1 != k2


def test_natural_key_estavel_e_deterministica():
    k1 = build_natural_key(unidade_gestora_id=UG, portal_id=1206)
    k2 = build_natural_key(unidade_gestora_id=UG, portal_id=1206)

    assert k1 == k2
    assert len(k1) == 64

    outras = [
        build_natural_key(unidade_gestora_id=1, portal_id=1206),
        build_natural_key(unidade_gestora_id=UG, portal_id=1207),
    ]
    assert len({k1, *outras}) == 3


def test_report_name():
    assert REPORT_NAME == "tabela_remuneracao_v2"
    assert GRID_MARKER == "TB_GRID"
