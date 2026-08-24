"""Ferramentas de consulta read-only do agente contra o banco analítico.

Cada ferramenta retorna um dict serializável e compacto (numéricos arredondados,
strings curtas) para entrar no contexto do LLM sem estourá-lo. Erros NÃO
explodem: viram ``{"erro": "<mensagem amigável>"}`` e o LLM decide como falar
com o usuário.

As consultas usam a conexão dedicada do agente (``agent_database_url``, role
read-only ``agente_ro``); sem ela, caem para ``database_url`` com WARNING.
"""

import asyncio
import datetime
import inspect
import json
import logging
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.agent.llm import AgentNotConfiguredError
from app.agent.sql_guard import SqlGuardError, validate_select
from app.analytics.categorization import _normalize  # reuso sem ciclo de imports
from app.analytics.elementos import (
    categoria_do_elemento,
    nome_do_elemento,
    resolve_elementos,
)
from app.core.config import get_settings

logger = logging.getLogger(__name__)

SQL_QUERY_TIMEOUT_SECONDS = 8.0
MAX_SQL_ROWS = 30
MAX_SEARCH_ORG_UNITS = 15
DEFAULT_ORG_UNITS_LIMIT = 10
MAX_SUMMARY_ROWS = 60

# Busca contextual em empenhos individuais (despesas_detalhe_staging).
MAX_SEARCH_EXPENSE_GROUPS = 15
MAX_TOP_ITEMS = 5
MAX_ULTIMOS_EMPENHOS = 10
MAX_ELEMENT_RESULTS = 10
# Calibrado contra os dados reais (UG1 jan/2025): matches verdadeiros
# ("combustivel"→COMBUSTIVEIS, "tribunal"→TRIBUNAL...) ficam ≥0.8; ruído
# ("marketing"→MARTINS) fica ≤0.34. ILIKE exato continua valendo sempre.
SIMILARITY_MINIMA = 0.45
CAMPOS_BUSCA_EXPENSES = ("credor", "elemento")

_agent_engine_instance: AsyncEngine | None = None


class ToolError(Exception):
    """Argumentos inválidos para uma ferramenta (mensagem vira erro amigável)."""


def get_agent_engine() -> AsyncEngine:
    """Engine read-only dedicada do agente (lazy singleton do processo).

    Fail-closed em produção: sem ``AGENT_DATABASE_URL`` o isolamento read-only
    (role ``agente_ro``) não existe e o fallback usaria credenciais owner —
    nesse caso levanta erro em vez de operar desprotegido. Em dev, apenas
    avisa. ``statement_timeout`` server-side garante que consultas pesadas
    (cartesianos, recursões) morrem no banco mesmo se o cancelamento cliente
    falhar.
    """
    global _agent_engine_instance
    if _agent_engine_instance is None:
        settings = get_settings()
        url = settings.agent_database_url
        if url is None:
            if settings.app_env == "prod":
                msg = (
                    "AGENT_DATABASE_URL é obrigatória em produção: o agente não "
                    "pode usar as credenciais principais (owner) sem isolamento."
                )
                raise AgentNotConfiguredError(msg)
            logger.warning(
                "AGENT_DATABASE_URL não definida; o agente usará DATABASE_URL "
                "principal (sem isolamento read-only). Defina AGENT_DATABASE_URL."
            )
            url = settings.database_url
        _agent_engine_instance = create_async_engine(
            url,
            pool_pre_ping=True,
            connect_args={"server_settings": {"statement_timeout": "8000"}},
        )
    return _agent_engine_instance


async def close_agent_engine() -> None:
    """Descarta a engine do agente (shutdown/testes)."""
    global _agent_engine_instance
    if _agent_engine_instance is not None:
        await _agent_engine_instance.dispose()
        _agent_engine_instance = None


def _f(value: Any) -> float | None:
    return round(float(value), 2) if value is not None else None


def _int_or_raise(name: str, value: Any, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as error:
        raise ToolError(f"Parâmetro '{name}' deve ser um número inteiro.") from error
    if not minimum <= parsed <= maximum:
        raise ToolError(f"Parâmetro '{name}' fora da faixa permitida ({minimum}..{maximum}).")
    return parsed


def _str_or_raise(name: str, value: Any, maxlen: int = 80) -> str:
    texto = str(value or "").strip()
    if not texto:
        raise ToolError(f"Informe um valor para o parâmetro '{name}'.")
    return texto[:maxlen]


def _filtros_periodo_staging(
    ano: int | None, mes: int | None, ug: int | None, params: dict[str, Any]
) -> list[str]:
    """Fragmentos WHERE (exercicio/mes/unidade_gestora_id) do staging de detalhe.

    Todos os parâmetros são opcionais; os informados são validados por
    :func:`_int_or_raise` e registrados em ``params``.
    """
    filtros: list[str] = []
    if ano is not None:
        params["ano"] = _int_or_raise("ano", ano, 1900, 2200)
        filtros.append("exercicio = :ano")
    if mes is not None:
        params["mes"] = _int_or_raise("mes", mes, 1, 12)
        filtros.append("mes = :mes")
    if ug is not None:
        params["ug"] = _int_or_raise("ug", ug, 1, 9999)
        filtros.append("unidade_gestora_id = :ug")
    return filtros


def _match_credor_sql(params: dict[str, Any], termo: str) -> str:
    """Condição fuzzy trigram sobre credor_nome (ILIKE %termo% OU word_similarity).

    ``word_similarity(termo, nome)`` cobre variações morfológicas que o ILIKE
    puro perde (ex.: "combustivel" casa com "...COMBUSTIVEIS..."); ambas as
    formas são aceleradas pelos índices GIN gin_trgm_ops da migration
    f2b8e6a1d9c4.
    """
    params["credor_termo"] = termo
    params["credor_like"] = f"%{termo}%"
    params["sim_minima"] = SIMILARITY_MINIMA
    return (
        "(credor_nome ILIKE :credor_like "
        "OR word_similarity(:credor_termo, credor_nome) > :sim_minima)"
    )


def _serialize_cell(value: Any) -> Any:
    """Torna um valor de célula serializável em JSON compacto."""
    if isinstance(value, Decimal):
        return _f(value)
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, str):
        return value.strip()[:120]
    return value


# ---------------------------------------------------------------------------
# Ferramentas (uma por comportamento; todas retornam dict compacto)
# ---------------------------------------------------------------------------


async def resume_period(
    ano: int,
    mes: int | None = None,
    ug: int | None = None,
    *,
    engine: AsyncEngine | None = None,
) -> dict[str, Any]:
    """Totais OFICIAIS mensais (empenhado/liquidado/pago) de mv_total_mensal.

    Usa a linha de total que a própria API devolve — somas brutas dos cortes
    por dimensão inflariam ~7x.
    """
    ano = _int_or_raise("ano", ano, 1900, 2200)
    if mes is not None:
        mes = _int_or_raise("mes", mes, 1, 12)

    filters = ["exercicio = :ano"]
    params: dict[str, Any] = {"ano": ano}
    if mes is not None:
        filters.append("mes = :mes")
        params["mes"] = mes
    if ug is not None:
        ug = _int_or_raise("ug", ug, 1, 9999)
        filters.append("unidade_gestora_id = :ug")
        params["ug"] = ug

    sql = text(
        f"""
        SELECT unidade_gestora_id AS ug, exercicio, mes,
               total_empenhado, total_liquidado, total_pago
        FROM mv_total_mensal
        WHERE {" AND ".join(filters)}
        ORDER BY exercicio, mes, unidade_gestora_id
        LIMIT {MAX_SUMMARY_ROWS}
        """
    )

    conn = engine or get_agent_engine()
    async with conn.connect() as connection:
        rows = (await connection.execute(sql, params)).mappings().all()

    result: dict[str, Any] = {
        "ano": ano,
        "mes": mes,
        "ug": ug,
        "linhas": [
            {
                "ug": row["ug"],
                "exercicio": row["exercicio"],
                "mes": row["mes"],
                "total_empenhado": _f(row["total_empenhado"]),
                "total_liquidado": _f(row["total_liquidado"]),
                "total_pago": _f(row["total_pago"]),
            }
            for row in rows
        ],
    }
    if rows:
        result["totais"] = {
            "total_empenhado": _f(sum(row["total_empenhado"] or 0 for row in rows)),
            "total_liquidado": _f(sum(row["total_liquidado"] or 0 for row in rows)),
            "total_pago": _f(sum(row["total_pago"] or 0 for row in rows)),
        }
    return result


async def spend_by_category(
    ano: int,
    mes: int | None = None,
    ug: int | None = None,
    *,
    engine: AsyncEngine | None = None,
) -> dict[str, Any]:
    """Totais por categoria temática (slug/nome resolvidos), maior primeiro.

    Sem ``ug`` lê mv_gasto_categoria; com ``ug`` agrega despesas_fato direto
    (a matview não discrimina unidade gestora).
    """
    ano = _int_or_raise("ano", ano, 1900, 2200)
    if mes is not None:
        mes = _int_or_raise("mes", mes, 1, 12)

    params: dict[str, Any] = {"ano": ano}
    if ug is None:
        filters = "m.exercicio = :ano"
        from_clause = """
            FROM mv_gasto_categoria AS m
            JOIN dim_categorias AS c ON c.id = m.categoria_id"""
        sum_cols = """
               SUM(COALESCE(m.total_empenhado, 0)) AS total_empenhado,
               SUM(COALESCE(m.total_liquidado, 0)) AS total_liquidado,
               SUM(COALESCE(m.total_pago, 0))      AS total_pago"""
    else:
        ug = _int_or_raise("ug", ug, 1, 9999)
        params["ug"] = ug
        # NOT eh_total: a linha "DESPESAS" é o total oficial, não um corte por categoria.
        filters = "f.unidade_gestora_id = :ug AND f.exercicio = :ano AND NOT f.eh_total"
        from_clause = """
            FROM despesas_fato AS f
            JOIN dim_categorias AS c ON c.id = f.categoria_id"""
        sum_cols = """
               SUM(COALESCE(f.vlr_empenhado, 0)) AS total_empenhado,
               SUM(COALESCE(f.vlr_liquidado, 0)) AS total_liquidado,
               SUM(COALESCE(f.vlr_pago, 0))      AS total_pago"""
    if mes is not None:
        params["mes"] = mes
        filters += " AND m.mes = :mes" if ug is None else " AND f.mes = :mes"

    sql = text(
        f"""
        SELECT c.slug, c.nome,
        {sum_cols}
        {from_clause}
        WHERE {filters}
        GROUP BY c.slug, c.nome
        ORDER BY total_empenhado DESC
        LIMIT {MAX_SUMMARY_ROWS}
        """
    )

    conn = engine or get_agent_engine()
    async with conn.connect() as connection:
        rows = (await connection.execute(sql, params)).mappings().all()

    return {
        "ano": ano,
        "mes": mes,
        "ug": ug,
        "categorias": [
            {
                "slug": row["slug"],
                "nome": row["nome"],
                "total_empenhado": _f(row["total_empenhado"]),
                "total_liquidado": _f(row["total_liquidado"]),
                "total_pago": _f(row["total_pago"]),
            }
            for row in rows
        ],
    }


async def top_org_units(
    ano: int,
    mes: int | None = None,
    ug: int | None = None,
    limite: int = DEFAULT_ORG_UNITS_LIMIT,
    *,
    engine: AsyncEngine | None = None,
) -> dict[str, Any]:
    """Top órgãos por valor pago no período (mv_gasto_orgao)."""
    ano = _int_or_raise("ano", ano, 1900, 2200)
    limite = _int_or_raise("limite", limite or DEFAULT_ORG_UNITS_LIMIT, 1, 10)

    filters = ["exercicio = :ano"]
    params: dict[str, Any] = {"ano": ano, "limite": limite}
    if mes is not None:
        mes = _int_or_raise("mes", mes, 1, 12)
        filters.append("mes = :mes")
        params["mes"] = mes
    if ug is not None:
        ug = _int_or_raise("ug", ug, 1, 9999)
        filters.append("unidade_gestora_id = :ug")
        params["ug"] = ug

    sql = text(
        f"""
        SELECT unidade_gestora_id AS ug, exercicio, mes,
               orgao_codigo, orgao_descricao,
               total_empenhado, total_liquidado, total_pago
        FROM mv_gasto_orgao
        WHERE {" AND ".join(filters)}
        ORDER BY total_pago DESC, unidade_gestora_id, exercicio, mes, orgao_id
        LIMIT :limite
        """
    )

    conn = engine or get_agent_engine()
    async with conn.connect() as connection:
        rows = (await connection.execute(sql, params)).mappings().all()

    return {
        "ano": ano,
        "mes": mes,
        "ug": ug,
        "limite": limite,
        "orgaos": [
            {
                "ug": row["ug"],
                "exercicio": row["exercicio"],
                "mes": row["mes"],
                "codigo": row["orgao_codigo"],
                "descricao": row["orgao_descricao"],
                "total_empenhado": _f(row["total_empenhado"]),
                "total_liquidado": _f(row["total_liquidado"]),
                "total_pago": _f(row["total_pago"]),
            }
            for row in rows
        ],
    }


async def search_org_units(termo: str, *, engine: AsyncEngine | None = None) -> dict[str, Any]:
    """Até 15 órgãos cuja descrição contém o termo, case/acento-insensitive.

    Normalização em Python reutiliza ``_normalize`` de
    ``app.analytics.categorization`` (minúsculas sem acentos) — import direto,
    sem ciclo: categorization não importa nada do pacote agent.
    """
    normalized_term = _normalize(termo or "").strip()
    if not normalized_term:
        raise ToolError("Informe um termo de busca para o órgão.")

    sql = text("SELECT id, codigo, descricao, unidade_gestora_id AS ug FROM dim_orgaos ORDER BY id")
    conn = engine or get_agent_engine()
    async with conn.connect() as connection:
        rows = (await connection.execute(sql)).mappings().all()

    matches = [
        {
            "id": row["id"],
            "codigo": row["codigo"],
            "descricao": row["descricao"],
            "ug": row["ug"],
        }
        for row in rows
        if normalized_term in _normalize(row["descricao"])
    ][:MAX_SEARCH_ORG_UNITS]
    return {
        "termo": termo.strip()[:80],
        "encontrados": len(matches),
        "orgaos": matches,
    }


async def search_expenses(
    termo: str,
    ano: int | None = None,
    mes: int | None = None,
    ug: int | None = None,
    campo: str = "credor",
    *,
    engine: AsyncEngine | None = None,
) -> dict[str, Any]:
    """Busca contextual fuzzy (pg_trgm) nos empenhos individuais do staging.

    ``campo="credor"`` busca por razão social; ``campo="elemento"`` resolve o
    termo contra o mapa Lei 4320 (nome ou código) e filtra pela coluna gerada
    ``elemento_codigo``. Retorna agregado POR CREDOR (somas, nº de empenhos),
    totais exatos e os maiores empenhos individuais.
    """
    campo_normalizado = str(campo or "credor").strip().lower()
    if campo_normalizado not in CAMPOS_BUSCA_EXPENSES:
        raise ToolError(
            f"Parâmetro 'campo' deve ser um de: {', '.join(CAMPOS_BUSCA_EXPENSES)}."
        )
    termo = _str_or_raise("termo", termo)

    params: dict[str, Any] = {}
    filtros = _filtros_periodo_staging(ano, mes, ug, params)
    if campo_normalizado == "credor":
        filtros.append(_match_credor_sql(params, termo))
    else:
        elementos = resolve_elementos(termo)
        if not elementos:
            raise ToolError(
                f"Nenhum elemento de despesa reconhecido para '{termo}'. "
                "Use o nome (ex.: 'Material de Consumo') ou o código (ex.: 30)."
            )
        params["codigos"] = [codigo for codigo, _ in elementos]
        filtros.append("elemento_codigo = ANY(:codigos)")
        # Termos longos demais não casam por ILIKE no nome — a similaridade
        # trigram do credor continua valendo para campo="credor" apenas.

    where = " AND ".join(filtros) if filtros else "TRUE"

    sql_grupos = text(
        f"""
        SELECT credor_nome,
               COUNT(*) AS qtd_empenhos,
               SUM(vlr_empenhado) AS total_empenhado,
               SUM(vlr_liquidado) AS total_liquidado,
               SUM(vlr_pago)      AS total_pago
        FROM despesas_detalhe_staging
        WHERE {where}
        GROUP BY credor_nome
        ORDER BY total_pago DESC NULLS LAST, credor_nome
        """
    )
    sql_itens = text(
        f"""
        SELECT empenho_numero, empenho_ano, data_empenho, elemento_codigo,
               credor_nome, vlr_pago
        FROM despesas_detalhe_staging
        WHERE {where}
        ORDER BY vlr_pago DESC NULLS LAST, portal_id
        LIMIT {MAX_TOP_ITEMS}
        """
    )

    conn = engine or get_agent_engine()
    async with conn.connect() as connection:
        grupos = (await connection.execute(sql_grupos, params)).mappings().all()
        itens = (await connection.execute(sql_itens, params)).mappings().all()

    ordenados = sorted(
        grupos,
        key=lambda g: (-(g["total_pago"] or 0), g["credor_nome"]),
    )
    resultado: dict[str, Any] = {
        "termo": termo,
        "campo": campo_normalizado,
        "ano": ano,
        "mes": mes,
        "ug": ug,
        "encontrados": len(ordenados),
        "credores": [
            {
                "credor": grupo["credor_nome"],
                "qtd_empenhos": int(grupo["qtd_empenhos"]),
                "total_empenhado": _f(grupo["total_empenhado"]),
                "total_liquidado": _f(grupo["total_liquidado"]),
                "total_pago": _f(grupo["total_pago"]),
            }
            for grupo in ordenados[:MAX_SEARCH_EXPENSE_GROUPS]
        ],
        "top_itens": [
            {
                "empenho": item["empenho_numero"],
                "ano_empenho": item["empenho_ano"],
                "data": _serialize_cell(item["data_empenho"]),
                "elemento_codigo": item["elemento_codigo"],
                "credor": item["credor_nome"],
                "vlr_pago": _f(item["vlr_pago"]),
            }
            for item in itens
        ],
        "totais": {
            "total_empenhado": _f(sum(g["total_empenhado"] or 0 for g in ordenados)),
            "total_liquidado": _f(sum(g["total_liquidado"] or 0 for g in ordenados)),
            "total_pago": _f(sum(g["total_pago"] or 0 for g in ordenados)),
        },
    }
    if campo_normalizado == "elemento":
        resultado["elementos"] = [
            {"codigo": codigo, "nome": nome}
            for codigo, nome in resolve_elementos(termo)[:MAX_ELEMENT_RESULTS]
        ]
    return resultado


async def spend_by_creditor(
    credor: str,
    ano: int,
    mes: int | None = None,
    ug: int | None = None,
    *,
    engine: AsyncEngine | None = None,
) -> dict[str, Any]:
    """Totais de um credor (match fuzzy trigram) + últimos empenhos emitidos.

    Agrega os seis valores da staging para todos os credores que casarem com o
    termo (case/acento-tolerante) e lista os últimos empenhos por data decrescente.
    """
    termo = _str_or_raise("credor", credor)
    params: dict[str, Any] = {}
    filtros = _filtros_periodo_staging(ano, mes, ug, params)
    ano = _int_or_raise("ano", ano, 1900, 2200)
    params["ano"] = ano
    filtros.append(_match_credor_sql(params, termo))
    where = " AND ".join(filtros)

    sql_agregado = text(
        f"""
        SELECT credor_nome,
               COUNT(*) AS qtd_empenhos,
               SUM(vlr_empenhado)          AS total_empenhado,
               SUM(vlr_anulacao_empenho)   AS total_anulacao_empenho,
               SUM(vlr_liquidado)          AS total_liquidado,
               SUM(vlr_anulacao_liquidacao) AS total_anulacao_liquidacao,
               SUM(vlr_pago)               AS total_pago,
               SUM(vlr_anulacao_pagamento) AS total_anulacao_pagamento
        FROM despesas_detalhe_staging
        WHERE {where}
        GROUP BY credor_nome
        ORDER BY total_pago DESC NULLS LAST, credor_nome
        """
    )
    sql_ultimos = text(
        f"""
        SELECT empenho_numero, empenho_ano, tipo, data_empenho, elemento_codigo,
               credor_nome, vlr_empenhado, vlr_pago
        FROM despesas_detalhe_staging
        WHERE {where}
        ORDER BY data_empenho DESC NULLS LAST, portal_id DESC
        LIMIT {MAX_ULTIMOS_EMPENHOS}
        """
    )

    conn = engine or get_agent_engine()
    async with conn.connect() as connection:
        grupos = (await connection.execute(sql_agregado, params)).mappings().all()
        ultimos = (await connection.execute(sql_ultimos, params)).mappings().all()

    if not grupos:
        return {
            "credor": termo,
            "ano": ano,
            "mes": mes,
            "ug": ug,
            "encontrados": 0,
            "mensagem": "Nenhum empenho encontrado para esse credor no período.",
        }

    def _soma(coluna: str) -> float | None:
        return _f(sum(grupo[coluna] or 0 for grupo in grupos))

    return {
        "credor": termo,
        "ano": ano,
        "mes": mes,
        "ug": ug,
        "encontrados": len(grupos),
        "correspondencias": [grupo["credor_nome"] for grupo in grupos[:MAX_SEARCH_ORG_UNITS]],
        "qtd_empenhos": sum(int(grupo["qtd_empenhos"]) for grupo in grupos),
        "totais": {
            "total_empenhado": _soma("total_empenhado"),
            "anulacoes_empenho": _soma("total_anulacao_empenho"),
            "total_liquidado": _soma("total_liquidado"),
            "anulacoes_liquidacao": _soma("total_anulacao_liquidacao"),
            "total_pago": _soma("total_pago"),
            "anulacoes_pagamento": _soma("total_anulacao_pagamento"),
        },
        "ultimos_empenhos": [
            {
                "numero": item["empenho_numero"],
                "ano_empenho": item["empenho_ano"],
                "tipo": item["tipo"],
                "data": _serialize_cell(item["data_empenho"]),
                "credor": item["credor_nome"],
                "elemento_codigo": item["elemento_codigo"],
                "elemento_nome": nome_do_elemento(item["elemento_codigo"]),
                "vlr_empenhado": _f(item["vlr_empenhado"]),
                "vlr_pago": _f(item["vlr_pago"]),
            }
            for item in ultimos
        ],
    }


async def spend_by_element(
    elemento: str,
    ano: int | None = None,
    mes: int | None = None,
    ug: int | None = None,
    *,
    engine: AsyncEngine | None = None,
) -> dict[str, Any]:
    """Gastos por ELEMENTO DE DESPESA (Lei 4320) aceitando nome ou código.

    Resolve o termo contra o mapa estático de elementos (ex.: 30/"Material de
    Consumo", 39/"Outros Serviços de Terceiros – PJ") e agrega a staging de
    empenhos individuais pelos códigos casados, com top credores e categoria
    temática derivada.
    """
    termo = _str_or_raise("elemento", elemento)

    elementos = resolve_elementos(termo)
    if not elementos:
        raise ToolError(
            f"Nenhum elemento de despesa reconhecido para '{termo}'. "
            "Use o nome (ex.: 'Material de Consumo') ou o código (ex.: 30)."
        )

    params: dict[str, Any] = {"codigos": [codigo for codigo, _ in elementos]}
    filtros = _filtros_periodo_staging(ano, mes, ug, params)
    filtros.append("elemento_codigo = ANY(:codigos)")
    where = " AND ".join(filtros)

    sql_grupos = text(
        f"""
        SELECT credor_nome,
               COUNT(*) AS qtd_empenhos,
               SUM(vlr_empenhado) AS total_empenhado,
               SUM(vlr_liquidado) AS total_liquidado,
               SUM(vlr_pago)      AS total_pago
        FROM despesas_detalhe_staging
        WHERE {where}
        GROUP BY credor_nome
        ORDER BY total_pago DESC NULLS LAST, credor_nome
        LIMIT {MAX_SUMMARY_ROWS}
        """
    )
    sql_qtd = text(
        f"""
        SELECT COUNT(*) AS qtd, COALESCE(SUM(vlr_pago), 0) AS total_pago,
               COALESCE(SUM(vlr_empenhado), 0) AS total_empenhado,
               COALESCE(SUM(vlr_liquidado), 0) AS total_liquidado
        FROM despesas_detalhe_staging
        WHERE {where}
        """
    )

    conn = engine or get_agent_engine()
    async with conn.connect() as connection:
        grupos = (await connection.execute(sql_grupos, params)).mappings().all()
        resumo = (await connection.execute(sql_qtd, params)).mappings().one()

    return {
        "elemento_busca": termo,
        "elementos": [
            {
                "codigo": codigo,
                "nome": nome,
                "categoria": categoria_do_elemento(codigo, nome),
            }
            for codigo, nome in elementos[:MAX_ELEMENT_RESULTS]
        ],
        "ano": ano,
        "mes": mes,
        "ug": ug,
        "qtd_empenhos": int(resumo["qtd"]),
        "totais": {
            "total_empenhado": _f(resumo["total_empenhado"]),
            "total_liquidado": _f(resumo["total_liquidado"]),
            "total_pago": _f(resumo["total_pago"]),
        },
        "top_credores": [
            {
                "credor": grupo["credor_nome"],
                "qtd_empenhos": int(grupo["qtd_empenhos"]),
                "total_empenhado": _f(grupo["total_empenhado"]),
                "total_liquidado": _f(grupo["total_liquidado"]),
                "total_pago": _f(grupo["total_pago"]),
            }
            for grupo in grupos
        ],
    }


async def query_sql(sql: str, *, engine: AsyncEngine | None = None) -> dict[str, Any]:
    """Valida com sql_guard e executa SELECT read-only na conexão do agente."""
    try:
        safe_sql = validate_select(sql or "")
    except SqlGuardError as error:
        return {
            "erro": (
                f"Consulta recusada pelo validador de segurança: {error} "
                "Use apenas SELECT sobre as tabelas permitidas."
            )
        }

    conn = engine or get_agent_engine()
    async with conn.connect() as connection:
        async with asyncio.timeout(SQL_QUERY_TIMEOUT_SECONDS):
            try:
                result = await connection.execute(text(safe_sql))
            except SQLAlchemyError as error:
                # Erros do Postgres (coluna/tabela inexistente etc.) voltam ao
                # LLM com o texto original (asyncpg inclui "Perhaps you meant")
                # para que ele corrija a consulta na próxima rodada.
                logger.warning("query_sql falhou: %s", error)
                return {
                    "erro": f"A consulta falhou no banco: {error}. "
                    "Corrija usando apenas colunas existentes no schema."
                }
            columns = list(result.keys())
            raw_rows = [tuple(row) for row in result.fetchmany(MAX_SQL_ROWS)]

    return {
        "sql": safe_sql[:300],
        "colunas": columns,
        "linhas": [[_serialize_cell(cell) for cell in row] for row in raw_rows],
    }


TOOLS: dict[str, Any] = {
    "resume_period": resume_period,
    "spend_by_category": spend_by_category,
    "top_org_units": top_org_units,
    "search_org_units": search_org_units,
    "search_expenses": search_expenses,
    "spend_by_creditor": spend_by_creditor,
    "spend_by_element": spend_by_element,
    "query_sql": query_sql,
}

TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "resume_period",
            "description": (
                "Totais mensais de gastos públicos (empenhado, liquidado, pago) "
                "do município de Sinop-MT por mês/unidade gestora, com total do período."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ano": {"type": "integer", "description": "Exercício (ex.: 2024)"},
                    "mes": {"type": "integer", "description": "Mês 1-12 (opcional)"},
                    "ug": {
                        "type": "integer",
                        "description": "ID da unidade gestora (opcional; UG6 é a prefeitura)",
                    },
                },
                "required": ["ano"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "spend_by_category",
            "description": (
                "Gastos agregados por categoria temática (saúde, educação, "
                "infraestrutura etc.) no período."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ano": {"type": "integer", "description": "Exercício"},
                    "mes": {"type": "integer", "description": "Mês 1-12 (opcional)"},
                    "ug": {"type": "integer", "description": "Unidade gestora (opcional)"},
                },
                "required": ["ano"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "top_org_units",
            "description": (
                "Ranking dos órgãos que mais gastaram (valor pago) no período, até 10 resultados."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ano": {"type": "integer", "description": "Exercício"},
                    "mes": {"type": "integer", "description": "Mês 1-12 (opcional)"},
                    "ug": {"type": "integer", "description": "Unidade gestora (opcional)"},
                    "limite": {
                        "type": "integer",
                        "description": "Quantos órgãos listar (1-10, padrão 10)",
                    },
                },
                "required": ["ano"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_org_units",
            "description": (
                "Busca órgãos por parte do nome (ignora maiúsculas e acentos); "
                "use antes de consultar gastos de um órgão específico para descobrir "
                "sua descrição exata e unidade gestora."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "termo": {"type": "string", "description": "Parte do nome do órgão"}
                },
                "required": ["termo"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_expenses",
            "description": (
                "Busca contextual fuzzy nos EMPENHOS INDIVIDUAIS (despesas_detalhe_staging): "
                "por credor (razão social, tolerante a variações) ou por elemento de despesa "
                "(Lei 4320, nome ou código). Retorna agregado POR CREDOR com somas, número de "
                "empenhos, totais do período e os maiores empenhos. Ideal para perguntas tipo "
                "'quem vendeu combustível para a prefeitura?' ou 'gastos com material de consumo'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "termo": {
                        "type": "string",
                        "description": "Termo buscado: parte do nome do credor OU nome/código do elemento",
                    },
                    "ano": {"type": "integer", "description": "Exercício (opcional)"},
                    "mes": {"type": "integer", "description": "Mês 1-12 (opcional)"},
                    "ug": {"type": "integer", "description": "Unidade gestora (opcional)"},
                    "campo": {
                        "type": "string",
                        "enum": ["credor", "elemento"],
                        "description": "Onde buscar: 'credor' (padrão) ou 'elemento'",
                    },
                },
                "required": ["termo"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "spend_by_creditor",
            "description": (
                "Totais completos (empenhado/anulações/liquidado/pago) de um CREDOR específico "
                "nos empenhos individuais, incluindo os últimos empenhos emitidos com data e "
                "elemento de despesa. Use search_expenses primeiro se não souber o nome exato."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "credor": {
                        "type": "string",
                        "description": "Nome (ou parte) da razão social do credor",
                    },
                    "ano": {"type": "integer", "description": "Exercício"},
                    "mes": {"type": "integer", "description": "Mês 1-12 (opcional)"},
                    "ug": {"type": "integer", "description": "Unidade gestora (opcional)"},
                },
                "required": ["credor", "ano"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "spend_by_element",
            "description": (
                "Gastos por ELEMENTO DE DESPESA da Lei 4320 (ex.: 30=Material de Consumo, "
                "39=Outros Serviços de Terceiros-PJ, 13=Obrigações Patronais) sobre os empenhos "
                "individuais; aceita nome ou código e devolve categoria temática, totais e top "
                "credores."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "elemento": {
                        "type": "string",
                        "description": "Nome ou código do elemento (ex.: 'Material de Consumo' ou '30')",
                    },
                    "ano": {"type": "integer", "description": "Exercício (opcional)"},
                    "mes": {"type": "integer", "description": "Mês 1-12 (opcional)"},
                    "ug": {"type": "integer", "description": "Unidade gestora (opcional)"},
                },
                "required": ["elemento"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_sql",
            "description": (
                "Consulta SQL avançada READ-ONLY. Apenas um único SELECT sobre as "
                "tabelas despesas_fato, despesas_detalhe_staging (empenhos individuais), "
                "dim_orgaos, dim_categorias, mv_gasto_mensal, mv_total_mensal, "
                "mv_gasto_categoria ou mv_gasto_orgao. Use EXATAMENTE "
                "as colunas do schema no prompt do sistema (órgão = dim_orgaos.descricao; "
                "não existe coluna nome). Totais oficiais exigem eh_total=true ou a view "
                "mv_total_mensal — somar detalhes infla ~7x."
            ),
            "parameters": {
                "type": "object",
                "properties": {"sql": {"type": "string", "description": "Instrução SELECT única"}},
                "required": ["sql"],
            },
        },
    },
]


async def execute_tool(
    name: str, arguments_json: str, *, engine: AsyncEngine | None = None
) -> dict[str, Any]:
    """Executa uma ferramenta pelo nome com argumentos JSON do LLM.

    Nunca levanta: qualquer falha vira ``{"erro": ...}`` para o LLM tratar.
    Argumentos desconhecidos são ignorados; tipos são validados por ferramenta.
    """
    func = TOOLS.get(name)
    if func is None:
        return {"erro": f"Ferramenta desconhecida: '{name}'."}

    try:
        raw_args = json.loads(arguments_json or "{}")
    except json.JSONDecodeError as error:
        return {"erro": f"Argumentos JSON inválidos: {error}"}
    if not isinstance(raw_args, dict):
        return {"erro": "Argumentos devem ser um objeto JSON."}

    accepted = set(inspect.signature(func).parameters) - {"engine"}
    kwargs = {key: raw_args[key] for key in raw_args if key in accepted}

    try:
        return await func(**kwargs, engine=engine)
    except ToolError as error:
        return {"erro": str(error)}
    except Exception:
        logger.exception("Ferramenta '%s' falhou", name)
        return {"erro": f"Falha ao executar '{name}': tente novamente com outros parâmetros."}
