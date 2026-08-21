"""Testes de transform_despesa com a fixture REAL da API."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from app.scraper.reports.despesas import build_natural_key, transform_despesa

FIXTURE = Path(__file__).parent / "fixtures" / "despesas_ug1_2024_01_p1.json"


@pytest.fixture
def fixture_data() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_transform_converte_valores_float_em_decimal_exato(fixture_data):
    registro = fixture_data[0]
    row = transform_despesa(registro, unidade_gestora_id=1, exercicio=2024, mes=1)

    # Decimal exato: 252826984.3 (float) vira exatamente "252826984.30"
    assert row["vlr_empenhado"] == Decimal("252826984.30")
    assert row["vlr_liquidado"] == Decimal("37089434.45")
    assert row["vlr_pago"] == Decimal("30454551.05")
    assert isinstance(row["orgao_descricao"], str)


def test_transform_normaliza_strings_e_valores_nulos():
    row = transform_despesa(
        {
            "orgao_descricao": "  11   - PREFEITURA  ",
            "vlr_empenhado": None,
            "vlr_liquidado": "",
            "vlr_pago": "1.234,56",
        },
        unidade_gestora_id=6,
        exercicio=2024,
        mes=3,
    )
    assert row["orgao_descricao"] == "11 - PREFEITURA"
    assert row["vlr_empenhado"] == Decimal("0.00")
    assert row["vlr_liquidado"] == Decimal("0.00")
    assert row["vlr_pago"] == Decimal("1234.56")  # formato pt-BR aceito


def test_natural_key_estavel_e_deterministica(fixture_data):
    """Mesma entrada → mesma chave; contexto entra na chave."""
    registro = fixture_data[0]
    kwargs = {"unidade_gestora_id": 1, "exercicio": 2024, "mes": 1}
    k1 = build_natural_key(registro_normalizado=transform_despesa(registro, **kwargs), **kwargs)
    k2 = build_natural_key(registro_normalizado=transform_despesa(registro, **kwargs), **kwargs)
    k_ug6 = build_natural_key(
        registro_normalizado=transform_despesa(
            registro, unidade_gestora_id=6, exercicio=2024, mes=1
        ),
        unidade_gestora_id=6,
        exercicio=2024,
        mes=1,
    )

    assert k1 == k2
    assert len(k1) == 64
    assert k1 != k_ug6  # UG faz parte da chave


def test_occurrence_desambigua_duplicados(fixture_data):
    """Registros idênticos recebem chaves distintas via occurrence."""
    registro = fixture_data[0]
    kwargs = {"unidade_gestora_id": 1, "exercicio": 2024, "mes": 1}
    k0 = build_natural_key(
        registro_normalizado=transform_despesa(registro, occurrence=0, **kwargs),
        occurrence=0,
        **kwargs,
    )
    k1 = build_natural_key(
        registro_normalizado=transform_despesa(registro, occurrence=1, **kwargs),
        occurrence=1,
        **kwargs,
    )
    assert k0 != k1


def test_transform_em_todos_os_registros_da_fixture(fixture_data):
    """Todos os registros reais são transformáveis e geram chaves únicas por ocorrência."""
    from collections import defaultdict

    occurrences: dict[str, int] = defaultdict(int)
    keys = set()
    for registro in fixture_data:
        row = transform_despesa(
            registro,
            unidade_gestora_id=1,
            exercicio=2024,
            mes=1,
            occurrence=occurrences[registro["orgao_descricao"]],
        )
        occurrences[registro["orgao_descricao"]] += 1
        keys.add(row["natural_key"])
        assert row["mes"] == 1
        assert row["unidade_gestora_id"] == 1

    # 2400 registros → 2400 chaves distintas (duplicatas desambiguadas)
    assert len(keys) == len(fixture_data) == 2400


async def test_valores_nao_confiaveis_viram_zero_com_seguranca():
    """NaN, Infinity, lixo e valores absurdos não abortam nem envenenam o staging."""
    from decimal import Decimal

    from app.scraper.reports.despesas import transform_despesa

    casos_ruins = [
        float("nan"),
        float("inf"),
        "-Infinity",
        "abc",
        10**13,  # acima de VALOR_LIMITE
    ]
    for ruim in casos_ruins:
        linha = transform_despesa(
            {
                "orgao_descricao": "X",
                "vlr_empenhado": ruim,
                "vlr_liquidado": ruim,
                "vlr_pago": ruim,
            },
            unidade_gestora_id=1,
            exercicio=2099,
            mes=1,
        )
        assert linha["vlr_empenhado"] == Decimal("0.00"), f"caso {ruim!r}"
        assert linha["vlr_liquidado"] == Decimal("0.00"), f"caso {ruim!r}"
        assert linha["vlr_pago"] == Decimal("0.00"), f"caso {ruim!r}"

    # Valor válido grande dentro da faixa continua intacto
    ok = transform_despesa(
        {
            "orgao_descricao": "X",
            "vlr_empenhado": 999999999999.99,
            "vlr_liquidado": 0,
            "vlr_pago": None,
        },
        unidade_gestora_id=1,
        exercicio=2099,
        mes=1,
    )
    assert ok["vlr_empenhado"] == Decimal("999999999999.99")
    assert ok["vlr_pago"] == Decimal("0.00")


async def test_descricao_gigante_e_truncada():
    from app.scraper.reports.despesas import MAX_DESCRICAO_LEN, transform_despesa

    linha = transform_despesa(
        {"orgao_descricao": "A" * 10_000, "vlr_empenhado": 1, "vlr_liquidado": 1, "vlr_pago": 1},
        unidade_gestora_id=1,
        exercicio=2099,
        mes=1,
    )
    assert len(linha["orgao_descricao"]) == MAX_DESCRICAO_LEN
