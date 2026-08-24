"""Validador read-only de SQL gerado por LLM (sqlglot).

Toda consulta que passa por ``query_sql`` é normalizada aqui antes de
executar: apenas uma instrução SELECT, tabelas dentro da whitelist, sem
funções perigosas e com LIMIT limitado (padrão 30, teto 50). Qualquer
violação levanta :class:`SqlGuardError` com mensagem GENÉRICA — os detalhes
(motivo exato e trecho) ficam só no log do servidor, para não virar oráculo
de enumeração para o LLM/usuário.
"""

import logging

import sqlglot
from sqlglot import exp

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 30
MAX_LIMIT = 50

REJECTED_MESSAGE = "Consulta não permitida pela política de leitura."

TABLE_WHITELIST: frozenset[str] = frozenset(
    {
        "despesas_fato",
        "despesas_detalhe_staging",
        "dim_orgaos",
        "dim_categorias",
        "mv_gasto_mensal",
        "mv_total_mensal",
        "mv_gasto_categoria",
        "mv_gasto_orgao",
    }
)

# Funções bloqueadas por nome (independente de casing/schema).
# Atenção especial à família *_to_xml / query_to_xml: elas EXECUTAM a string
# recebida como SQL no servidor (invisível à AST) e serializam catálogo —
# por isso estão explicitamente barradas junto com file/config/advisory.
FORBIDDEN_FUNCTIONS: frozenset[str] = frozenset(
    {
        # tempo/espera
        "pg_sleep",
        "pg_sleep_for",
        "pg_sleep_until",
        # arquivos do servidor
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "pg_stat_file",
        "pg_current_logfile",
        "pg_rotate_logfile",
        # backend/administração
        "pg_terminate_backend",
        "pg_cancel_backend",
        "pg_reload_conf",
        "pg_create_physical_replication_slot",
        "pg_drop_replication_slot",
        # XML que executa SQL-em-string / despeja catálogo
        "query_to_xml",
        "query_to_xmlschema",
        "query_to_xml_and_xmlschema",
        "cursor_to_xml",
        "cursor_to_xmlschema",
        "cursor_to_xmlschema_and_xmlschema",
        "table_to_xml",
        "table_to_xmlschema",
        "table_to_xml_and_xmlschema",
        "database_to_xml",
        "database_to_xmlschema",
        "database_to_xml_and_xmlschema",
        # config/sessão (recon de infra + envenenamento de sessão pooled)
        "set_config",
        "current_setting",
        "current_database",
        "current_schema",
        "current_user",
        "session_user",
        "user",
        "brin_summarize_new_values",
        # large objects
        "dblink",
        "dblink_exec",
        "copy",
        "lo_import",
        "lo_export",
        "lo_creat",
        "lo_create",
        "lo_unlink",
        "lo_open",
        "lo_get",
        "lo_put",
        # extensões/linguagens
        "load_extension",
        "pg_extension_update_paths",
        # advisory locks prendem conexões do pool
        "pg_advisory_lock",
        "pg_advisory_xact_lock",
        "pg_advisory_unlock",
        "pg_advisory_unlock_all",
        "pg_try_advisory_lock",
        "pg_try_advisory_xact_lock",
        # recon de infra
        "version",
        "current_version",  # sqlglot mapeia version() p/ CurrentVersion
        "inet_server_addr",
        "inet_server_port",
        "pg_backend_pid",
        "txid_current",
        "txid_current_if_assigned",
        "txid_snapshot_xip",
    }
)

# Nós de AST que indicam escrita/DDL/administração — proibidos em qualquer
# profundidade (inclui CTEs e subqueries, pois caminhamos a árvore inteira).
FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.Grant,
    exp.TruncateTable,
    exp.Command,
    exp.Set,
    exp.Use,
    exp.Analyze,
    exp.Declare,
    exp.Commit,
    exp.Rollback,
    exp.Copy,
    exp.Into,
    exp.Lock,  # FOR UPDATE / FOR SHARE prende row locks no pool
)


class SqlGuardError(ValueError):
    """SQL rejeitado pelo validador read-only."""


def validate_select(sql: str) -> str:
    """Valida e normaliza um SELECT read-only; retorna SQL canônico.

    Levanta :class:`SqlGuardError` se não for exatamente um SELECT único sobre
    as tabelas da whitelist, sem funções perigosas. Injeta/clampa LIMIT.
    """
    if not sql or not sql.strip():
        _reject("consulta vazia")

    try:
        expressions = sqlglot.parse(sql, read="postgres")
    except (sqlglot.errors.ParseError, sqlglot.errors.TokenError) as error:
        _reject(f"sintaxe inválida: {error}")

    if not expressions:
        _reject("consulta vazia")
    if len(expressions) > 1:
        _reject("múltiplas instruções")

    tree = expressions[0]
    # Query cobre SELECT e set operations (UNION/EXCEPT/INTERSECT) entre
    # SELECTs; a whitelist de tabelas segue valendo para todos os ramos.
    if not isinstance(tree, exp.Query):
        _reject(f"nó raiz não-SELECT ({type(tree).__name__})")

    _reject_forbidden_nodes(tree)
    _reject_dangerous_functions(tree)
    _validate_tables(tree)
    tree = _apply_limit(tree)

    return tree.sql(dialect="postgres")


def _reject(reason: str) -> None:
    """Loga o motivo real no servidor e levanta mensagem genérica ao chamador."""
    logger.warning("sql_guard rejeitou consulta (%s)", reason)
    raise SqlGuardError(REJECTED_MESSAGE)


def _reject_forbidden_nodes(tree: exp.Expression) -> None:
    """Caminha a AST inteira (CTEs/subqueries incluídos) atrás de escrita/DDL."""
    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            _reject(f"nó proibido: {type(node).key.upper()}")


def _function_name(node: exp.Expression) -> str | None:
    """Nome lowercase de um nó-função, se aplicável."""
    if isinstance(node, exp.Anonymous):
        return node.name.lower()
    if isinstance(node, exp.Func):
        sql_name = getattr(type(node), "sql_name", None)
        return sql_name().lower() if callable(sql_name) else None
    return None


def _reject_dangerous_functions(tree: exp.Expression) -> None:
    for node in tree.find_all(exp.Func):
        name = _function_name(node)
        if name and name in FORBIDDEN_FUNCTIONS:
            _reject(f"função proibida: {name}")


def _validate_tables(tree: exp.Expression) -> None:
    """Referências ⊆ whitelist; nomes de CTEs locais são ignorados."""
    cte_names = {cte.alias_or_name for cte in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        name = table.name.lower()
        if name in cte_names:
            continue
        if name not in TABLE_WHITELIST:
            _reject(f"tabela fora da whitelist: {name}")


def _apply_limit(tree: exp.Expression) -> exp.Expression:
    """Sem LIMIT → 30; LIMIT > 50 → clamped em 50.

    ``FETCH FIRST n ROWS ONLY`` chega como nó ``exp.Fetch`` dentro de
    ``args["limit"]`` no sqlglot 30.x — é convertido para LIMIT normalizado.
    """
    limit_node = tree.args.get("limit")

    if isinstance(limit_node, exp.Fetch):
        literal = limit_node.find(exp.Literal)
        try:
            requested = int(literal.this)  # type: ignore[union-attr]
        except (AttributeError, TypeError, ValueError):
            requested = DEFAULT_LIMIT
        tree.set(
            "limit",
            exp.Limit(expression=exp.Literal.number(min(max(requested, 1), MAX_LIMIT))),
        )
        return tree

    if limit_node is None:
        return tree.limit(DEFAULT_LIMIT)

    try:
        current = int(limit_node.expression.this)  # type: ignore[union-attr]
    except (AttributeError, TypeError, ValueError):
        current = DEFAULT_LIMIT

    if current > MAX_LIMIT:
        tree.set("limit", exp.Limit(expression=exp.Literal.number(MAX_LIMIT)))
    return tree
