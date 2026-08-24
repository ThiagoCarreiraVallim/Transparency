"""Testes [UNIT] do parser de receitas contra fixtures reais capturadas."""

import json
from decimal import Decimal
from pathlib import Path

from app.scraper.reports.receitas import (
    REPORT_NAME,
    build_natural_key,
    extract_sdt_payload,
    parse_receita,
)

FIXTURES = Path(__file__).parent / "fixtures"

UG, ANO, MES = 1, 2025, 1


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def test_extract_sdt_payload_fixture_real():
    payload = extract_sdt_payload((FIXTURES / "receitas_ug1_2025_p1.json").read_text())

    assert payload is not None
    assert len(payload["sdt"]) == 631
    # raw integral preservado para auditoria
    assert payload["raw"]["gxValues"][0]["AV19sdt_receitas"] == payload["sdt"]


def test_extract_sdt_payload_rejeita_corpos_sem_sdt():
    assert extract_sdt_payload("não é json") is None
    assert extract_sdt_payload('{"gxValues": [{"outra": 1}]}') is None


def test_parse_primeiro_registro_valores_exatos():
    sdt = _load("receitas_ug1_2025_p1.json")["gxValues"][0]["AV19sdt_receitas"]
    row = parse_receita(sdt[0], unidade_gestora_id=UG, exercicio=ANO, mes=MES)

    assert row["codigo"] == "10000000000000"
    assert row["descricao"] == "RECEITAS CORRENTES"
    assert row["nivel"] == 1
    assert row["pai_codigo"] is None  # pai com todos os zeros = raiz
    assert row["vlr_orcado"] == Decimal("1027709417.92")
    assert row["vlr_ate_mes"] == Decimal("96242072.23")
    assert row["vlr_no_mes"] == Decimal("96242072.23")
    assert row["vlr_a_arrecadar"] == Decimal("931467345.69")


def test_parse_fonte_de_recurso_mantem_sufixo_e_pai():
    sdt = _load("receitas_ug1_2025_p1.json")["gxValues"][0]["AV19sdt_receitas"]
    fonte = next(r for r in sdt if "_00" in r["especificacao_receita_codigo"])
    row = parse_receita(fonte, unidade_gestora_id=UG, exercicio=ANO, mes=MES)

    assert row["codigo"].endswith("_001")
    assert row["pai_codigo"] == fonte["especificacao_receita_pai"]
    assert row["nivel"] == 8


def test_parse_campos_ausentes_ou_invalidos_viram_zero():
    edge = _load("receitas_sdt_edge.json")["gxValues"][0]["AV19sdt_receitas"]
    ruim = next(r for r in edge if r["especificacao_receita_codigo"] == "19900000000000")
    row = parse_receita(ruim, unidade_gestora_id=UG, exercicio=ANO, mes=MES)

    assert row["vlr_orcado"] == Decimal("0.00")  # null
    assert row["vlr_ate_mes"] == Decimal("0.00")  # string vazia
    assert row["vlr_no_mes"] == Decimal("-12.34")  # negativo; quantize HALF_EVEN
    assert row["vlr_a_arrecadar"] == Decimal("0.00")  # não numérico
    assert row["nivel"] is None  # grau ausente


def test_natural_key_estavel_e_deterministica():
    k1 = build_natural_key(unidade_gestora_id=UG, exercicio=ANO, mes=MES, codigo="10000000000000")
    k2 = build_natural_key(unidade_gestora_id=UG, exercicio=ANO, mes=MES, codigo="10000000000000")

    assert k1 == k2
    assert len(k1) == 64

    # muda qualquer dimensão → chave diferente (upsert correto por competência)
    outras = [
        build_natural_key(unidade_gestora_id=4, exercicio=ANO, mes=MES, codigo="10000000000000"),
        build_natural_key(unidade_gestora_id=UG, exercicio=2026, mes=MES, codigo="10000000000000"),
        build_natural_key(unidade_gestora_id=UG, exercicio=ANO, mes=2, codigo="10000000000000"),
        build_natural_key(unidade_gestora_id=UG, exercicio=ANO, mes=MES, codigo="10000000000001"),
    ]
    assert len({k1, *outras}) == 5


def test_natural_key_da_linha_bate_com_build():
    sdt = _load("receitas_ug1_2025_p1.json")["gxValues"][0]["AV19sdt_receitas"]
    rec = sdt[10]
    row = parse_receita(rec, unidade_gestora_id=UG, exercicio=ANO, mes=MES)

    assert (
        row["natural_key"]
        == build_natural_key(
            unidade_gestora_id=UG,
            exercicio=ANO,
            mes=MES,
            codigo=rec["especificacao_receita_codigo"],
        )
    )


def test_report_name():
    assert REPORT_NAME == "receitas_v2"
