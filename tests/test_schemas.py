"""Testes [UNIT] dos schemas Pydantic da API (serialização e validação)."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.api.routes.consultas import _normalize_text
from app.schemas.api import (
    CategoriaOut,
    ExpenseOut,
    ExtractionRunOut,
    MonthlyAggregateOut,
    OrgaoOut,
    Page,
)


def _expense(**extras) -> ExpenseOut:
    base = {
        "unidade_gestora_id": 6,
        "exercicio": 2024,
        "mes": 1,
        "orgao_id": 10,
        "orgao_codigo": "05",
        "orgao_descricao": "HOSPITAL REGIONAL",
        "categoria_slug": "saude",
        "vlr_empenhado": Decimal("1234567890.55"),
        "vlr_liquidado": Decimal("0.10"),
        "vlr_pago": Decimal("160.00"),
    }
    return ExpenseOut(**{**base, **extras})


class TestDecimalSerialization:
    """Decimal(Numeric 18,2) → float: perda apenas cosmética (documentada)."""

    def test_decimal_vira_float_no_json(self):
        payload = _expense().model_dump()
        assert isinstance(payload["vlr_pago"], float)
        assert payload["vlr_pago"] == 160.0

    def test_json_numerico_sem_aspas(self):
        payload_text = _expense().model_dump_json()
        assert '"vlr_pago":160.0' in payload_text
        assert '"vlr_empenhado":1234567890.55' in payload_text

    def test_orgao_codigo_nulo_serializa_null(self):
        orgao = _expense(orgao_codigo=None)
        assert '"orgao_codigo":null' in orgao.model_dump_json()


class TestPage:
    def test_generica_serializa_itens_aninhados(self):
        page = Page[ExpenseOut](itens=[_expense()], total=1, limit=20, offset=0)
        data = page.model_dump()
        assert data["total"] == 1 and len(data["itens"]) == 1
        assert data["itens"][0]["vlr_pago"] == 160.0

    def test_pagina_aceita_outros_tipos(self):
        page = Page[CategoriaOut](
            itens=[CategoriaOut(id=1, slug="saude", nome="Saúde")], total=1, limit=5, offset=0
        )
        assert page.itens[0].nome == "Saúde"


class TestValidations:
    def test_despesa_rejeita_faltando_campo(self):
        with pytest.raises(ValidationError):
            ExpenseOut.model_validate({"unidade_gestora_id": 6})

    def test_execucao_datetime_iso_e_mes_opcional(self):
        execucao = ExtractionRunOut(
            id=1,
            relatorio="despesas_v1",
            unidade_gestora_id=97,
            exercicio=2097,
            mes=None,
            status="done",
            paginas=1,
            registros_recebidos=2,
            inseridos=2,
            atualizados=0,
            iniciado_em=datetime(2026, 8, 21, 12, 0, tzinfo=UTC),
            finalizado_em=None,
        )
        payload_text = execucao.model_dump_json()
        assert '"finalizado_em":null' in payload_text
        assert "2026-08-21T12:00:00Z" in payload_text.replace("+00:00", "Z")

    def test_agregado_e_orgao_de_dicionario(self):
        agregado = MonthlyAggregateOut(
            unidade_gestora_id=6,
            exercicio=2024,
            mes=1,
            total_empenhado="1000.99",
            total_liquidado="900.50",
            total_pago="800.25",
        )
        assert agregado.total_pago == 800.25
        orgao = OrgaoOut(id=7, codigo=None, descricao="DESPESAS", unidade_gestora_id=1)
        assert orgao.codigo is None


class TestSearchNormalization:
    def test_minusculas_sem_acento_igual_classificador(self):
        assert _normalize_text("HOSPITAL DA MÃE") == "hospital da mae"
        assert _normalize_text("Educação") == "educacao"
