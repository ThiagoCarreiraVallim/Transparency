"""Cria (idempotente) a role read-only ``agente_ro`` para o agente IA.

Roles são cluster-wide, então NÃO é migration Alembic — é script operacional.
Conecta com as credenciais principais (SessionFactory), cria a role se não
existir e concede apenas USAGE no schema + SELECT nas tabelas/matviews
analíticas.

Senha: default ``agente_ro_local`` é LOCAL ONLY (desenvolvimento). Override via
env ``AGENT_DB_PASSWORD``. Em produção, defina AGENT_DATABASE_URL com a password
forte correspondente.

Uso:
    python -m scripts.criar_role_agente            # cria role + grants
    python -m scripts.criar_role_agente --verificar  # + prova negativa de escrita

A verificação conecta como agente_ro e prova que SELECT funciona e INSERT/UPDATE
FALHAM (defesa real, não assumida).
"""

import argparse
import asyncio
import os
import sys

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.db import SessionFactory

DEFAULT_PASSWORD = "agente_ro_local"

ROLE = "agente_ro"

READ_TABLES: tuple[str, ...] = (
    "despesas_fato",
    "despesas_detalhe_staging",
    "dim_orgaos",
    "dim_categorias",
    "mv_gasto_mensal",
    "mv_total_mensal",
    "mv_gasto_categoria",
    "mv_gasto_orgao",
)


async def create_role() -> None:
    """Cria a role (se faltando) e concede leitura às tabelas da whitelist."""
    password = os.environ.get("AGENT_DB_PASSWORD", DEFAULT_PASSWORD)
    password_sql = password.replace("'", "''")  # escape p/ literal SQL
    async with SessionFactory() as session:
        async with session.begin():
            await session.execute(
                text(
                    "DO $$ BEGIN "
                    f"IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN "
                    f"CREATE ROLE {ROLE} LOGIN PASSWORD '{password_sql}'; "
                    "END IF; END $$;"
                )
            )
        async with session.begin():
            # Senha sempre sincronizada com AGENT_DB_PASSWORD (idempotência real)
            await session.execute(text(f"ALTER ROLE {ROLE} LOGIN PASSWORD '{password_sql}'"))
            await session.execute(text(f"GRANT USAGE ON SCHEMA public TO {ROLE}"))
            table_list = ", ".join(READ_TABLES)
            await session.execute(text(f"GRANT SELECT ON {table_list} TO {ROLE}"))
            # Hardening server-side: sem TEMP no banco, consultas pesadas
            # morrem no banco (8s) mesmo que o cancelamento cliente falhe.
            await session.execute(
                text(
                    "DO $$ BEGIN "
                    f"EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM {ROLE}', "
                    "current_database()); END $$;"
                )
            )
            await session.execute(text(f"ALTER ROLE {ROLE} SET statement_timeout = '8s'"))
    print(f"Role '{ROLE}' pronta (SELECT em: {table_list}; statement_timeout 8s).")


async def verify_role() -> bool:
    """Prova negativa: SELECT ok; INSERT/UPDATE falham. Retorna sucesso."""
    from sqlalchemy.ext.asyncio import create_async_engine

    password = os.environ.get("AGENT_DB_PASSWORD", DEFAULT_PASSWORD)
    base = os.environ.get(
        "AGENT_DATABASE_URL_VERIFICA",
        "postgresql+asyncpg://transparency:transparency@localhost:5433/transparency",
    )
    # Deriva a URL do agente trocando credenciais na URL de verificação.
    scheme = base.split("://", 1)[0]
    host_part = base.split("@", 1)[1]
    agent_url = f"{scheme}://{ROLE}:{password}@{host_part}"

    engine = create_async_engine(agent_url, pool_pre_ping=True)
    ok = True
    try:
        async with engine.connect() as conn:
            total = (await conn.execute(text("SELECT count(*) FROM despesas_fato"))).scalar_one()
            print(f"SELECT como {ROLE}: OK ({total} fatos visíveis).")

            for sql in (
                "INSERT INTO dim_categorias (id, slug, nome) VALUES (999,'x','x')",
                "UPDATE dim_categorias SET nome='x' WHERE id=1",
                "DELETE FROM dim_categorias WHERE id=1",
            ):
                try:
                    async with conn.begin():
                        await conn.execute(text(sql))
                except SQLAlchemyError as error:
                    print(f"{sql.split()[0]} bloqueado: OK ({type(error).__name__}).")
                else:
                    print(f"FALHA DE SEGURANÇA: {sql.split()[0]} passou!")
                    ok = False
    finally:
        await engine.dispose()
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verificar", action="store_true", help="prova SELECT ok / INSERT falha")
    args = parser.parse_args()

    asyncio.run(create_role())
    if args.verificar and not asyncio.run(verify_role()):
        print("Verificação FALHOU: role conseguiu escrever.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
