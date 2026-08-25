"""Testes [UNIT] do mapa de elementos de despesa (Lei 4320) — sem banco."""

import json
from pathlib import Path

import pytest

from app.analytics.categorization import CATEGORY_SEEDS, RULES
from app.analytics.elementos import (
    CATEGORIA_POR_CODIGO,
    ELEMENTOS,
    categoria_do_elemento,
    extract_elemento_codigo,
    nome_do_elemento,
    resolve_elementos,
)
from app.scraper.reports.despesas_detalhe import extract_grid_payload

FIXTURE = Path(__file__).parent / "fixtures" / "despesas_gx_ug1_2025_p1.json"

# Pares dotação→elemento pinados do recon dos dados reais (UG1 jan/2025).
CASOS_REAIS = [
    ("10.001.18.541.0030.1045.3390300000", "30"),  # B&M Combustíveis → Material de Consumo
    ("02.001.28.846.0000.0001.3390390000", "39"),  # TJ-MT → OST-PJ
    ("14.001.10.302.0027.2102.3390140000", "14"),  # diárias civil
    ("20.003.23.695.0023.2140.3191130000", "13"),  # IPSP → Obrigações Patronais
    ("02.005.04.122.0004.2013.3190070000", "07"),  # FBPREV → contrib. entidade fechada
    ("12.001.08.244.0016.2059.3390920000", "92"),  # Despesas de Exercícios Anteriores
]


@pytest.mark.parametrize(("dotacao", "esperado"), CASOS_REAIS)
def test_extract_elemento_codigo_padrao_real(dotacao: str, esperado: str) -> None:
    assert extract_elemento_codigo(dotacao) == esperado


def test_extract_elemento_codigo_sem_digitos_suficientes() -> None:
    assert extract_elemento_codigo("10.001") is None
    assert extract_elemento_codigo("") is None
    assert extract_elemento_codigo(None) is None


def test_extract_elemento_codigo_todas_linhas_da_fixture() -> None:
    data = json.loads(FIXTURE.read_text())
    linhas = extract_grid_payload(json.dumps(data))["linhas"]
    assert len(linhas) == 150
    codigos = {extract_elemento_codigo(linha["dotacao"]) for linha in linhas}
    assert None not in codigos
    # Todos os códigos observados na página 1 têm nome oficial no mapa.
    assert codigos <= set(ELEMENTOS)


def test_resolve_elementos_por_codigo_e_nome() -> None:
    assert resolve_elementos("30") == [("30", ELEMENTOS["30"])]
    por_nome = resolve_elementos("material de consumo")
    assert ("30", ELEMENTOS["30"]) in por_nome
    # case/acento-insensitive
    assert resolve_elementos("MATERIAL DE CONSUMO") == resolve_elementos(
        "material de consumo"
    )


def test_resolve_elementos_parcial_multipla_correspondencia() -> None:
    codigos = {codigo for codigo, _ in resolve_elementos("diarias")}
    assert {"14", "15"} <= codigos


def test_resolve_elementos_numerico_fora_do_mapa_aceito() -> None:
    assert resolve_elementos("55") == [("55", None)]


def test_resolve_elementos_vazio_ou_lixo() -> None:
    assert resolve_elementos("") == []
    assert resolve_elementos("   ") == []
    assert resolve_elementos("zzz nao existe") == []


def test_categoria_do_elemento_override_por_codigo() -> None:
    assert categoria_do_elemento("51", ELEMENTOS["51"]) == "infraestrutura"
    assert categoria_do_elemento("39", ELEMENTOS["39"]) == "administracao"


def test_categoria_do_elemento_marketing_via_nome() -> None:
    # Nome com keyword de publicidade cai em marketing pelo classificador v2,
    # mesmo sem entrada em CATEGORIA_POR_CODIGO.
    assert (
        categoria_do_elemento("93", "Publicidade e Propaganda") == "marketing"
    )
    assert ("marketing",) == tuple(
        slug for slug, _ in RULES if slug == "marketing"
    )


def test_categoria_do_elemento_desconhecido_cai_em_outras() -> None:
    assert categoria_do_elemento(None, None) == "outras"
    assert categoria_do_elemento("55", None) == "outras"


def test_categoria_por_codigo_usa_slugs_de_dim_categorias() -> None:
    slugs_seed = {slug for _, slug, _ in CATEGORY_SEEDS}
    assert set(CATEGORIA_POR_CODIGO.values()) <= slugs_seed


def test_nome_do_elemento_conhecido_e_desconhecido() -> None:
    assert nome_do_elemento("30") == "Material de Consumo"
    assert nome_do_elemento("55") is None
    assert nome_do_elemento(None) is None
