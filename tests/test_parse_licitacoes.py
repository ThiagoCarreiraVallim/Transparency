"""Testes [UNIT] do parser de licitações contra fixtures reais capturadas."""

import json
from decimal import Decimal
from pathlib import Path

from app.scraper.reports.licitacoes import (
    REPORT_NAME,
    build_natural_key,
    extract_sdt_payload,
    parse_licitacao,
)

FIXTURES = Path(__file__).parent / "fixtures"

UG, ANO = 1, 2025


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def test_extract_sdt_payload_fixture_real():
    payload = extract_sdt_payload((FIXTURES / "licitacoes_ug1_2025_p1.json").read_text())

    assert payload is not None
    assert len(payload["sdt"]) == 150  # página 1 de 2 (201 no total)
    assert payload["meta"] == {"pagina_atual": 1, "qtd_paginas": 2}
    # AV18sdt_licitacoes_item (dict auxiliar do GX) não confunde a extração
    assert "AV17sdt_licitacoes" in payload["raw"]["gxValues"][0]


def test_extract_sdt_payload_rejeita_corpos_sem_sdt():
    assert extract_sdt_payload("não é json") is None
    assert extract_sdt_payload('{"gxValues": [{"outra": 1}]}') is None


def test_parse_primeiro_registro_valores_exatos():
    sdt = _load("licitacoes_ug1_2025_p1.json")["gxValues"][0]["AV17sdt_licitacoes"]
    row = parse_licitacao(sdt[0], unidade_gestora_id=UG, exercicio=ANO)

    assert row["portal_id"] == 6393
    assert row["numero_ano"] == "00000204/2025"
    assert row["modalidade"] == "Concorrência"
    assert row["status"] == "Efetuada"
    assert str(row["publicacao_data"]) == "2025-12-19"
    # valor real vem da versão _str em formato BR
    assert row["vlr_referencia"] == Decimal("22991510.82")
    assert row["vlr_homologado"] == Decimal("19500000.00")


def test_parse_valor_referencia_vem_da_str_formato_br():
    edge = _load("licitacoes_sdt_edge.json")["gxValues"][0]["AV17sdt_licitacoes"]

    br = next(r for r in edge if r["licitacao_id"] == 8002)
    row = parse_licitacao(br, unidade_gestora_id=UG, exercicio=ANO)
    assert row["vlr_referencia"] == Decimal("22991510.82")  # 22.991.510,82
    assert row["vlr_homologado"] == Decimal("19500000.00")
    assert row["abertura_proposta_hora"] == "09:00"
    assert row["suspensao_inicio"] is None  # data inválida
    assert row["edital_arquivo"] == "edital_02_2025.pdf"
    assert row["sigilo_pncp"] is False

    so_numerico = next(r for r in edge if str(r["licitacao_id"]) == "8003")
    row = parse_licitacao(so_numerico, unidade_gestora_id=UG, exercicio=ANO)
    assert row["vlr_referencia"] == Decimal("5000.25")  # fallback do campo numérico
    assert row["vlr_homologado"] == Decimal("0.00")  # string não numérica
    assert row["portal_id"] == 8003  # id como string é convertido
    assert row["sigilo_pncp"] is None  # tipo inesperado
    assert str(row["entrega_data"]) == "2025-07-20"


def test_parse_sentinelas_e_campos_ausentes_viram_null_zero():
    edge = _load("licitacoes_sdt_edge.json")["gxValues"][0]["AV17sdt_licitacoes"]

    vazio = next(r for r in edge if r["licitacao_id"] == 8001)
    row = parse_licitacao(vazio, unidade_gestora_id=UG, exercicio=ANO)
    assert row["abertura_data"] is None  # sentinela 0000-00-00
    assert row["entrega_data"] is None  # sentinela 0000-00-00
    assert row["abertura_proposta_data"] is None  # null
    assert row["abertura_proposta_hora"] is None  # placeholder "  :"
    assert row["objeto"] == ""  # null vira vazio (NOT NULL no banco)
    assert row["status_codigo"] is None
    assert row["percent_economicidade"] is None
    assert row["edital_arquivo"] is None
    assert row["vlr_referencia"] == Decimal("0.00")
    assert row["vlr_homologado"] == Decimal("0.00")


def test_natural_key_estavel_e_deterministica():
    k1 = build_natural_key(unidade_gestora_id=UG, exercicio=ANO, portal_id=6597)
    k2 = build_natural_key(unidade_gestora_id=UG, exercicio=ANO, portal_id=6597)

    assert k1 == k2
    assert len(k1) == 64

    outras = [
        build_natural_key(unidade_gestora_id=6, exercicio=ANO, portal_id=6597),
        build_natural_key(unidade_gestora_id=UG, exercicio=2026, portal_id=6597),
        build_natural_key(unidade_gestora_id=UG, exercicio=ANO, portal_id=6598),
    ]
    assert len({k1, *outras}) == 4


def test_natural_key_da_linha_bate_com_build():
    sdt = _load("licitacoes_ug1_2025_p1.json")["gxValues"][0]["AV17sdt_licitacoes"]
    rec = sdt[10]
    row = parse_licitacao(rec, unidade_gestora_id=UG, exercicio=ANO)

    assert row["natural_key"] == build_natural_key(
        unidade_gestora_id=UG, exercicio=ANO, portal_id=str(rec["licitacao_id"])
    )


def test_report_name():
    assert REPORT_NAME == "licitacoes_v2"
