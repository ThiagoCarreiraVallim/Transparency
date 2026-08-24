"""Testes [UNIT] do parser de contratos contra fixtures reais capturadas."""

import json
from decimal import Decimal
from pathlib import Path

from app.scraper.reports.contratos import (
    REPORT_NAME,
    build_natural_key,
    extract_sdt_payload,
    parse_contrato,
)

FIXTURES = Path(__file__).parent / "fixtures"

UG, ANO = 1, 2025


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def test_extract_sdt_payload_fixture_real():
    payload = extract_sdt_payload((FIXTURES / "contratos_ug1_2025_p1.json").read_text())

    assert payload is not None
    assert len(payload["sdt"]) == 140
    # metadados de paginação chegam como string e viram int
    assert payload["meta"] == {"pagina_atual": 1, "qtd_paginas": 1}
    assert payload["raw"]["gxValues"][0]["AV32sdt_contratos"] == payload["sdt"]


def test_extract_sdt_payload_rejeita_corpos_sem_sdt():
    assert extract_sdt_payload("não é json") is None
    assert extract_sdt_payload('{"gxValues": [{"outra": 1}]}') is None


def test_parse_primeiro_registro_valores_exatos():
    sdt = _load("contratos_ug1_2025_p1.json")["gxValues"][0]["AV32sdt_contratos"]
    row = parse_contrato(sdt[0], unidade_gestora_id=UG, exercicio=ANO)

    assert row["portal_id"] == 4563
    assert row["numero_ano"] == "00000142/2025"
    assert row["fornecedor_nome"] == "ASCIA COMERCIO DE VEICULOS LTDA"
    assert row["fornecedor_cpf_cnpj"] == "28.258.221/0001-83"
    assert row["situacao"] == "EM EXECUÇÃO"
    assert row["tipo"] == "02 - Compra"
    assert str(row["vigencia_inicio"]) == "2025-12-23"
    assert str(row["vigencia_fim"]) == "2026-12-23"
    assert row["nova_vigencia"] is None  # sentinela 0000-00-00
    assert row["vlr_contrato"] == Decimal("239999.99")


def test_parse_sentinelas_e_campos_ausentes_viram_null_zero():
    edge = _load("contratos_sdt_edge.json")["gxValues"][0]["AV32sdt_contratos"]

    ruim = next(r for r in edge if r["contrato_id"] == 9001)
    row = parse_contrato(ruim, unidade_gestora_id=UG, exercicio=ANO)
    assert row["vigencia_inicio"] is None  # sentinela 0000-00-00
    assert row["vigencia_fim"] is None  # null
    assert row["objeto"] == ""  # null vira vazio (NOT NULL no banco)
    assert row["tipo"] == ""
    assert row["vlr_contrato"] == Decimal("0.00")

    negativo = next(r for r in edge if r["contrato_id"] == 9002)
    row = parse_contrato(negativo, unidade_gestora_id=UG, exercicio=ANO)
    assert row["situacao_codigo"] is None  # null
    assert row["vlr_contrato"] == Decimal("-123.46")  # quantize HALF_EVEN

    duplicado = next(r for r in edge if r["contrato_id"] == 9003)
    row = parse_contrato(duplicado, unidade_gestora_id=UG, exercicio=ANO)
    assert row["nova_vigencia"] is None  # data inválida
    assert row["vlr_contrato"] == Decimal("1234567.89")

    string_br = next(r for r in edge if str(r["contrato_id"]) == "9004")
    row = parse_contrato(string_br, unidade_gestora_id=UG, exercicio=ANO)
    assert row["portal_id"] == 9004  # id como string é convertido
    assert row["vlr_contrato"] == Decimal("98765.43")  # R$ e formato BR


def test_num_ano_duplicado_gera_natural_keys_distintas():
    """139 num_ano distintos em 140 linhas: a identidade é o contrato_id."""
    edge = _load("contratos_sdt_edge.json")["gxValues"][0]["AV32sdt_contratos"]
    pares = [r for r in edge if r["contrato_num_ano"] == "00000002/2025"]
    assert len(pares) == 2

    k1 = parse_contrato(pares[0], unidade_gestora_id=UG, exercicio=ANO)["natural_key"]
    k2 = parse_contrato(pares[1], unidade_gestora_id=UG, exercicio=ANO)["natural_key"]
    assert k1 != k2


def test_natural_key_estavel_e_deterministica():
    k1 = build_natural_key(unidade_gestora_id=UG, exercicio=ANO, portal_id=4563)
    k2 = build_natural_key(unidade_gestora_id=UG, exercicio=ANO, portal_id=4563)

    assert k1 == k2
    assert len(k1) == 64

    outras = [
        build_natural_key(unidade_gestora_id=4, exercicio=ANO, portal_id=4563),
        build_natural_key(unidade_gestora_id=UG, exercicio=2026, portal_id=4563),
        build_natural_key(unidade_gestora_id=UG, exercicio=ANO, portal_id=4564),
    ]
    assert len({k1, *outras}) == 4


def test_natural_key_da_linha_bate_com_build():
    sdt = _load("contratos_ug1_2025_p1.json")["gxValues"][0]["AV32sdt_contratos"]
    rec = sdt[10]
    row = parse_contrato(rec, unidade_gestora_id=UG, exercicio=ANO)

    assert row["natural_key"] == build_natural_key(
        unidade_gestora_id=UG, exercicio=ANO, portal_id=str(rec["contrato_id"])
    )


def test_report_name():
    assert REPORT_NAME == "contratos_v2"
