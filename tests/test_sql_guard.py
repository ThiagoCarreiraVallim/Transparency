"""Testes [UNIT] do validador read-only sql_guard (ataques + happy paths)."""

import pytest

from app.agent.sql_guard import SqlGuardError, validate_select


def test_accepts_simple_select_in_whitelist():
    sql = validate_select("SELECT mes, vlr_pago FROM despesas_fato WHERE exercicio = 2024")
    assert "despesas_fato" in sql
    assert "LIMIT 30" in sql  # sem LIMIT → injeta padrão


def test_accepts_cte_and_join_whitelist():
    sql = validate_select(
        """
        WITH mensal AS (
            SELECT mes, SUM(vlr_pago) AS pago
            FROM despesas_fato WHERE exercicio = 2024 GROUP BY mes
        )
        SELECT m.mes, m.pago, c.nome
        FROM mensal AS m
        JOIN dim_categorias AS c ON c.id = c.id
        """
    )
    assert "WITH" in sql.upper()


def test_rejects_empty_string():
    with pytest.raises(SqlGuardError):
        validate_select("")
    with pytest.raises(SqlGuardError):
        validate_select("   ")


def test_rejects_invalid_syntax():
    with pytest.raises(SqlGuardError, match="não permitida"):
        validate_select("SELEC x FROM y")


def test_rejects_multiple_statements():
    with pytest.raises(SqlGuardError, match="não permitida"):
        validate_select("SELECT 1; SELECT 2")


def test_rejects_drop_injection_after_semicolon():
    with pytest.raises(SqlGuardError):
        validate_select("SELECT * FROM despesas_fato; DROP TABLE dim_orgaos")


def test_rejects_quote_injection_and_drop():
    """Payload clássico de injeção via fechamento de string."""
    with pytest.raises(SqlGuardError):
        validate_select('"; DROP TABLE despesas_fato; --')


def test_rejects_insert_update_delete_drop():
    for sql in (
        "INSERT INTO dim_categorias VALUES (99,'x','x')",
        "UPDATE despesas_fato SET vlr_pago = 0",
        "DELETE FROM dim_orgaos",
        "DROP TABLE despesas_fato",
    ):
        with pytest.raises(SqlGuardError):
            validate_select(sql)


def test_rejects_union_with_table_outside_whitelist():
    with pytest.raises(SqlGuardError, match="não permitida"):
        validate_select("SELECT mes FROM despesas_fato UNION SELECT nome FROM usuarios")


def test_rejects_nonwhitelist_table_in_subquery():
    with pytest.raises(SqlGuardError, match="não permitida"):
        validate_select("SELECT * FROM dim_orgaos WHERE id IN (SELECT id FROM pg_catalog.pg_tables)")


@pytest.mark.parametrize(
    ("function",),
    [
        ("pg_sleep(10)",),
        ("dblink('host=x dbname=y', 'SELECT 1')",),
        ("lo_import('/etc/passwd')",),
    ],
)
def test_rejects_dangerous_functions(function):
    with pytest.raises(SqlGuardError, match="não permitida"):
        validate_select(f"SELECT {function}")


def test_rejects_comment_with_second_statement():
    with pytest.raises(SqlGuardError):
        validate_select("SELECT * FROM despesas_fato /* x */; DELETE FROM dim_orgaos")


def test_default_limit_injected_and_max_clamped():
    no_limit = validate_select("SELECT mes FROM despesas_fato")
    assert "LIMIT 30" in no_limit

    clamped = validate_select("SELECT mes FROM despesas_fato LIMIT 99999")
    assert "LIMIT 50" in clamped

    preserved = validate_select("SELECT mes FROM despesas_fato LIMIT 10")
    assert "LIMIT 10" in preserved


def test_normalized_sql_returned_is_executable():
    sql = validate_select("select   MES , VLR_PAGO from DESPESAS_FATO where EXERCICIO=2024 limit 5")
    assert sql == ("SELECT MES, VLR_PAGO FROM DESPESAS_FATO WHERE EXERCICIO = 2024 LIMIT 5")


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        # Família *_to_xml executa SQL-em-string invisível à AST (auditoria F4)
        (
            "SELECT query_to_xml('INSERT INTO dim_categorias VALUES(999,''pwn'',''pwn'')', true, true, '')",
            "função proibida",
        ),
        ("SELECT database_to_xml(true, true, '')", "função proibida"),
        ("SELECT table_to_xml('dim_orgaos', true, true, '')", "função proibida"),
        # Recon de infraestrutura / envenenamento de sessão
        ("SELECT current_setting('data_directory')", "função proibida"),
        ("SELECT set_config('search_path','pg_temp',false)", "função proibida"),
        ("SELECT pg_stat_file('/etc/passwd')", "função proibida"),
        ("SELECT pg_current_logfile()", "função proibida"),
        ("SELECT version()", "função proibida"),
        ("SELECT pg_backend_pid()", "função proibida"),
        # Advisory locks prendem conexões do pool
        ("SELECT pg_advisory_lock(123456789)", "função proibida"),
        # Large objects
        ("SELECT lo_get(12345)", "função proibida"),
    ],
)
def test_rejects_audit_vectors_phase4(sql: str, reason: str):
    with pytest.raises(SqlGuardError, match="não permitida"):
        validate_select(sql)


def test_blocks_for_update_row_lock():
    with pytest.raises(SqlGuardError, match="não permitida"):
        validate_select("SELECT * FROM despesas_fato FOR UPDATE SKIP LOCKED")


def test_clamps_fetch_first_ansi():
    sql = validate_select("SELECT orgao_id FROM despesas_fato FETCH FIRST 500000 ROWS ONLY")
    assert "LIMIT" in sql.upper()
    assert "500000" not in sql


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT current_database()",
        "SELECT current_user()",
        "SELECT session_user()",
        "SELECT current_schema()",
    ],
)
def test_rejects_context_functions(sql: str):
    with pytest.raises(SqlGuardError, match="não permitida"):
        validate_select(sql)
