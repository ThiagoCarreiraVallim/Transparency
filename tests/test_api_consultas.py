"""Testes [INTEGRATION] dos endpoints públicos da API contra Postgres 5433.

Usa ``TestClient`` sobre ``create_app()`` real com dependency_overrides para a
factory do banco de integração. Dados reais (UG6/2024) já existem; o fixture
garante também linhas sintéticas próprias UG 97 / exercício 2097 (limpas
antes/depois), então os testes de esquema funcionam mesmo sem staging real.
"""

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from app.analytics.categorization import CATEGORY_SEEDS
from app.analytics.consolidation import consolidate
from app.analytics.views import ensure_views, refresh_views
from app.core.config import get_settings
from app.core.db import Base
from app.scraper.models import ExpenseStaging, ExtractionRun
from app.scraper.reports.despesas import transform_expense_row

pytestmark = pytest.mark.integration

# UG/exercício exclusivos deste módulo (98 é do teste de consolidação; 99, de falha)
UG = 97
EXERCICIO = 2097
MES = 3

# (orgao_descricao, empenhado, liquidado, pago) — valores múltiplos de 10,
# exatos em float para asserções de igualdade.
LINHAS = [
    ("05 - HOSPITAL REGIONAL DE SINOP", "200", "180", "160"),
    ("14 - ESCOLA MUNICIPAL JOÃO RAMOS", "100", "90", "80"),
]

LIMPEZA_SQL = [
    text("DELETE FROM despesas_fato WHERE unidade_gestora_id = :ug"),
    text("DELETE FROM extracao_execucoes WHERE unidade_gestora_id = :ug AND exercicio = :ex"),
    text("DELETE FROM despesas_staging WHERE unidade_gestora_id = :ug"),
    text("DELETE FROM dim_orgaos WHERE unidade_gestora_id = :ug"),
]


def _cleanup(factory) -> None:
    async def _rodar():
        async with factory() as session:
            for stmt in LIMPEZA_SQL:
                await session.execute(stmt, {"ug": UG, "ex": EXERCICIO})
            await session.commit()
        await refresh_views(factory)

    asyncio.run(_rodar())


def _seed(factory) -> None:
    """Cria tabelas/views se faltarem, insere staging sintético e consolida."""

    async def _rodar():
        engine = factory.kw["bind"]
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await ensure_views(conn)
        async with factory() as session:
            for i, (description, emp, liq, pago) in enumerate(LINHAS):
                row = transform_expense_row(
                    {
                        "orgao_descricao": description,
                        "vlr_empenhado": emp,
                        "vlr_liquidado": liq,
                        "vlr_pago": pago,
                    },
                    unidade_gestora_id=UG,
                    exercicio=EXERCICIO,
                    mes=MES,
                    occurrence=i,
                )
                session.add(ExpenseStaging(**row))
            session.add(
                ExtractionRun(
                    relatorio="despesas_v1",
                    unidade_gestora_id=UG,
                    exercicio=EXERCICIO,
                    mes=MES,
                    status="done",
                    paginas=2,
                    registros_recebidos=len(LINHAS),
                    inseridos=len(LINHAS),
                    atualizados=0,
                    iniciado_em=datetime.now(UTC),
                    finalizado_em=datetime.now(UTC),
                )
            )
            await session.commit()
        await consolidate(factory)
        await refresh_views(factory)

    asyncio.run(_rodar())


@pytest.fixture(scope="module")
def synthetic_data(integration_factory):
    _cleanup(integration_factory)
    _seed(integration_factory)
    yield
    _cleanup(integration_factory)


@pytest.fixture
def api(api_integration, synthetic_data):
    return api_integration


class TestExpenses:
    def test_200_e_schema_pagina(self, api):
        resp = api.get("/api/despesas?ug=97")
        assert resp.status_code == 200
        body = resp.json()
        assert set(body) == {"itens", "total", "limit", "offset"}
        assert body["total"] == len(LINHAS)
        assert body["limit"] == 20 and body["offset"] == 0
        item = body["itens"][0]
        assert set(item) == {
            "unidade_gestora_id",
            "exercicio",
            "mes",
            "orgao_id",
            "orgao_codigo",
            "orgao_descricao",
            "categoria_slug",
            "vlr_empenhado",
            "vlr_liquidado",
            "vlr_pago",
        }

    def test_real_filters_ug6_year2024(self, api):
        resp = api.get("/api/despesas", params={"ug": 6, "ano": 2024})
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] > 0
        for item in body["itens"]:
            assert item["unidade_gestora_id"] == 6
            assert item["exercicio"] == 2024

    def test_synthetic_filter_values_and_dimensions(self, api):
        resp = api.get("/api/despesas", params={"ug": UG, "ano": EXERCICIO})
        body = resp.json()
        por_descricao = {i["orgao_descricao"]: i for i in body["itens"]}
        hospital = por_descricao["HOSPITAL REGIONAL DE SINOP"]
        assert hospital["orgao_codigo"] == "05"
        assert hospital["categoria_slug"] == "saude"
        assert (hospital["vlr_empenhado"], hospital["vlr_pago"]) == (200, 160)
        escola = por_descricao["ESCOLA MUNICIPAL JOÃO RAMOS"]
        assert escola["categoria_slug"] == "educacao"

    def test_category_and_min_value_filters(self, api):
        educacao = api.get("/api/despesas", params={"ug": UG, "categoria": "educacao"}).json()
        assert educacao["total"] == 1
        assert educacao["itens"][0]["orgao_descricao"] == "ESCOLA MUNICIPAL JOÃO RAMOS"

        caros = api.get("/api/despesas", params={"ug": UG, "valor_minimo": 150}).json()
        assert caros["total"] == 1
        assert caros["itens"][0]["vlr_pago"] == 160

        baratos = api.get("/api/despesas", params={"ug": UG, "valor_minimo": 10**9}).json()
        assert baratos["total"] == 0 and baratos["itens"] == []

    def test_filtro_orgao_id(self, api):
        alvo = api.get("/api/despesas", params={"ug": UG, "limit": 100}).json()["itens"]
        ids_validos = {i["orgao_id"] for i in alvo}
        esperado_id = min(ids_validos)
        resposta = api.get("/api/despesas", params={"ug": UG, "orgao_id": esperado_id}).json()
        assert resposta["total"] > 0
        assert {i["orgao_id"] for i in resposta["itens"]} == {esperado_id}

    @pytest.mark.parametrize("query", ["ug=0", "ug=-1"])
    def test_422_ug_invalida(self, api, query):
        assert api.get(f"/api/despesas?{query}").status_code == 422

    def test_offset_além_do_fim_lista_vazia(self, api):
        resp = api.get("/api/despesas", params={"ug": UG, "offset": 9999})
        assert resp.status_code == 200
        body = resp.json()
        assert body["itens"] == []
        assert body["total"] > 0

    def test_inf_min_value_rejected(self, api):
        assert api.get(f"/api/despesas?ug={UG}&valor_minimo=inf").status_code == 422

    def test_ordenacao_exercicio_mes_pago_desc(self, api):
        itens = api.get("/api/despesas?ug=6&limit=100").json()["itens"]
        chaves = [(i["exercicio"], i["mes"], i["vlr_pago"]) for i in itens]
        assert chaves == sorted(chaves, key=lambda c: (c[0], c[1], c[2]), reverse=True)

    def test_paginacao_limit_offset_respeitados(self, api):
        pagina1 = api.get("/api/despesas", params={"ug": 6, "limit": 5, "offset": 0}).json()
        pagina2 = api.get("/api/despesas", params={"ug": 6, "limit": 5, "offset": 5}).json()
        import json as _json

        # Pós-dedup de acentos, fatos distintos podem compartilhar orgao_id;
        # unicidade garantida é por LINHA (dict completo), não por órgão.
        chaves1 = {_json.dumps(i, sort_keys=True) for i in pagina1["itens"]}
        chaves2 = {_json.dumps(i, sort_keys=True) for i in pagina2["itens"]}
        assert len(pagina1["itens"]) == 5 and len(pagina2["itens"]) == 5
        assert pagina1["total"] == pagina2["total"]
        assert not chaves1 & chaves2

    @pytest.mark.parametrize("query", ["mes=13", "mes=0", "limit=101", "limit=0", "offset=-1"])
    def test_422_parametros_invalidos(self, api, query):
        assert api.get(f"/api/despesas?ug={UG}&{query}").status_code == 422


class TestAggregates:
    def test_mensal_reais_e_sintetico_exato(self, api):
        reais = api.get("/api/agregados/mensal", params={"ano": 2024, "ug": 6}).json()
        assert reais and all(r["exercicio"] == 2024 and r["unidade_gestora_id"] == 6 for r in reais)

        sintetico = api.get("/api/agregados/mensal", params={"ano": EXERCICIO, "ug": UG}).json()
        assert sintetico == [
            {
                "unidade_gestora_id": UG,
                "exercicio": EXERCICIO,
                "mes": MES,
                "total_empenhado": 300,
                "total_liquidado": 270,
                "total_pago": 240,
            }
        ]

    def test_mensal_ordenado_desc(self, api):
        linhas = api.get("/api/agregados/mensal").json()
        chaves = [(r["exercicio"], r["mes"]) for r in linhas]
        assert chaves == sorted(chaves, reverse=True)

    def test_categorias_agregado(self, api):
        linhas = api.get("/api/agregados/categorias", params={"ano": EXERCICIO}).json()
        por_slug = {l["slug"]: l for l in linhas}
        assert por_slug["saude"]["total_pago"] == 160
        assert por_slug["saude"]["mes"] == MES
        assert por_slug["educacao"]["total_pago"] == 80
        filtro_mes = api.get(
            "/api/agregados/categorias", params={"ano": EXERCICIO, "mes": MES}
        ).json()
        assert len(filtro_mes) == 2

    def test_orgaos_agregado_ordenado_por_pago(self, api):
        linhas = api.get("/api/agregados/orgaos", params={"ug": UG, "ano": EXERCICIO}).json()
        pagos = [l["total_pago"] for l in linhas]
        assert pagos == sorted(pagos, reverse=True)
        assert linhas[0]["orgao_descricao"] == "HOSPITAL REGIONAL DE SINOP"
        assert linhas[0]["orgao_codigo"] == "05"

    def test_org_units_default_and_hard_limits(self, api):
        um = api.get("/api/agregados/orgaos", params={"ug": UG, "limit": 1}).json()
        assert len(um) == 1
        assert api.get("/api/agregados/orgaos?limit=201").status_code == 422


class TestDimensions:
    def test_categorias_lista_completa(self, api):
        linhas = api.get("/api/categorias").json()
        slugs = [c["slug"] for c in linhas]
        # Vocabulário vem de CATEGORY_SEEDS (v2 inclui marketing); ordem por id.
        esperados = [slug for _, slug, _ in CATEGORY_SEEDS]
        assert slugs == esperados
        assert set(linhas[0]) == {"id", "slug", "nome"}

    def test_orgaos_busca_case_acento_insensitive(self, api):
        # ug=UG(97) isola o dado sintético: órgãos reais de outras UGs também
        # contêm "hospital" e lotariam a primeira página.
        resp = api.get("/api/orgaos", params={"q": "HOSPITAL", "ug": UG})
        assert resp.status_code == 200
        descricoes = [o["descricao"] for o in resp.json()["itens"]]
        assert "HOSPITAL REGIONAL DE SINOP" in descricoes
        # Sem acento encontra descrição acentuada (JOÃO)
        joao = api.get("/api/orgaos", params={"q": "joao ramos", "ug": UG}).json()
        assert [o["descricao"] for o in joao["itens"]] == ["ESCOLA MUNICIPAL JOÃO RAMOS"]

    def test_org_units_ug_filter_no_results_schema(self, api):
        vazio = api.get("/api/orgaos", params={"ug": UG, "q": "zzz-inexistente"}).json()
        assert vazio["total"] == 0 and vazio["itens"] == []
        itens = api.get("/api/orgaos", params={"ug": UG}).json()["itens"]
        assert itens and set(itens[0]) == {"id", "codigo", "descricao", "unidade_gestora_id"}

    def test_orgaos_paginacao_leve(self, api):
        p1 = api.get("/api/orgaos", params={"ug": UG, "limit": 1, "offset": 0}).json()
        p2 = api.get("/api/orgaos", params={"ug": UG, "limit": 1, "offset": 1}).json()
        assert p1["total"] == 2 and p2["total"] == 2
        assert len(p1["itens"]) == len(p2["itens"]) == 1
        assert p1["itens"][0]["id"] != p2["itens"][0]["id"]


class TestExtractionStatus:
    def test_lista_execucoes_recentes(self, api):
        resp = api.get("/api/extracoes/status")
        assert resp.status_code == 200
        execucoes = resp.json()
        assert len(execucoes) <= 20
        ids = [e["id"] for e in execucoes]
        assert ids == sorted(ids, reverse=True)
        nossa = [e for e in execucoes if e["unidade_gestora_id"] == UG]
        assert nossa and nossa[0]["relatorio"] == "despesas_v1"
        campos = {
            "id",
            "relatorio",
            "unidade_gestora_id",
            "exercicio",
            "mes",
            "status",
            "paginas",
            "registros_recebidos",
            "inseridos",
            "atualizados",
            "iniciado_em",
            "finalizado_em",
        }
        assert set(nossa[0]) == campos
        assert nossa[0]["inseridos"] == len(LINHAS)


class TestAdminWithoutKey:
    def test_rotas_admin_404_sem_chave_configurada(self, api_integration):
        assert get_settings().admin_api_key is None
        assert api_integration.post("/api/admin/consolidar").status_code == 404
        assert api_integration.post("/api/admin/refresh-views").status_code == 404
