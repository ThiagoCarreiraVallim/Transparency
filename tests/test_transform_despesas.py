"""Testes de transform_expense_row com a fixture REAL da API."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from app.scraper.reports.despesas import build_natural_key, transform_expense_row

FIXTURE = Path(__file__).parent / "fixtures" / "despesas_ug1_2024_01_p1.json"


@pytest.fixture
def fixture_data() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_transform_converts_float_values_to_exact_decimal(fixture_data):
    record = fixture_data[0]
    row = transform_expense_row(record, unidade_gestora_id=1, exercicio=2024, mes=1)

    # Decimal exato: 252826984.3 (float) vira exatamente "252826984.30"
    assert row["vlr_empenhado"] == Decimal("252826984.30")
    assert row["vlr_liquidado"] == Decimal("37089434.45")
    assert row["vlr_pago"] == Decimal("30454551.05")
    assert isinstance(row["orgao_descricao"], str)


def test_transform_normalizes_strings_and_null_values():
    row = transform_expense_row(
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


def test_natural_key_stable_and_deterministic(fixture_data):
    """Mesma entrada → mesma chave; contexto entra na chave."""
    record = fixture_data[0]
    kwargs = {"unidade_gestora_id": 1, "exercicio": 2024, "mes": 1}
    k1 = build_natural_key(normalized_record=transform_expense_row(record, **kwargs), **kwargs)
    k2 = build_natural_key(normalized_record=transform_expense_row(record, **kwargs), **kwargs)
    k_ug6 = build_natural_key(
        normalized_record=transform_expense_row(
            record, unidade_gestora_id=6, exercicio=2024, mes=1
        ),
        unidade_gestora_id=6,
        exercicio=2024,
        mes=1,
    )

    assert k1 == k2
    assert len(k1) == 64
    assert k1 != k_ug6  # UG faz parte da chave


def test_occurrence_disambiguates_duplicates(fixture_data):
    """Registros idênticos recebem chaves distintas via occurrence."""
    record = fixture_data[0]
    kwargs = {"unidade_gestora_id": 1, "exercicio": 2024, "mes": 1}
    k0 = build_natural_key(
        normalized_record=transform_expense_row(record, occurrence=0, **kwargs),
        occurrence=0,
        **kwargs,
    )
    k1 = build_natural_key(
        normalized_record=transform_expense_row(record, occurrence=1, **kwargs),
        occurrence=1,
        **kwargs,
    )
    assert k0 != k1


def test_transform_on_every_fixture_record(fixture_data):
    """Todos os registros reais são transformáveis e geram chaves únicas por ocorrência."""
    from collections import defaultdict

    occurrences: dict[str, int] = defaultdict(int)
    keys = set()
    for record in fixture_data:
        row = transform_expense_row(
            record,
            unidade_gestora_id=1,
            exercicio=2024,
            mes=1,
            occurrence=occurrences[record["orgao_descricao"]],
        )
        occurrences[record["orgao_descricao"]] += 1
        keys.add(row["natural_key"])
        assert row["mes"] == 1
        assert row["unidade_gestora_id"] == 1

    # 2400 registros → 2400 chaves distintas (duplicatas desambiguadas)
    assert len(keys) == len(fixture_data) == 2400


async def test_untrustworthy_values_become_zero_safely():
    """NaN, Infinity, lixo e valores absurdos não abortam nem envenenam o staging."""
    from decimal import Decimal

    from app.scraper.reports.despesas import transform_expense_row

    casos_ruins = [
        float("nan"),
        float("inf"),
        "-Infinity",
        "abc",
        10**13,  # acima de VALOR_LIMITE
    ]
    for ruim in casos_ruins:
        row = transform_expense_row(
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
        assert row["vlr_empenhado"] == Decimal("0.00"), f"caso {ruim!r}"
        assert row["vlr_liquidado"] == Decimal("0.00"), f"caso {ruim!r}"
        assert row["vlr_pago"] == Decimal("0.00"), f"caso {ruim!r}"

    # Valor válido grande dentro da faixa continua intacto
    ok = transform_expense_row(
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


async def test_giant_description_is_truncated():
    from app.scraper.reports.despesas import MAX_DESCRIPTION_LEN, transform_expense_row

    row = transform_expense_row(
        {"orgao_descricao": "A" * 10_000, "vlr_empenhado": 1, "vlr_liquidado": 1, "vlr_pago": 1},
        unidade_gestora_id=1,
        exercicio=2099,
        mes=1,
    )
    assert len(row["orgao_descricao"]) == MAX_DESCRIPTION_LEN
