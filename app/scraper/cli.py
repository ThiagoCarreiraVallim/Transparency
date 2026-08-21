"""CLI do scraper: extração pontual, backfill, status, consolidação e views.

Uso:
    python -m app.scraper.cli extract --ug 1 --ano 2024 --mes 1
    python -m app.scraper.cli backfill --ug 1 --ano-ini 2023 --ano-fim 2025
    python -m app.scraper.cli status
    python -m app.scraper.cli consolidate
    python -m app.scraper.cli refresh-views
"""

import argparse
import asyncio
import logging

from sqlalchemy import select

from app.analytics.consolidation import consolidar
from app.analytics.views import refresh_views
from app.core.db import SessionFactory
from app.scraper.models import ExtracaoExecucao
from app.scraper.pipeline import run_extraction
from app.scraper.reports.despesas import UNIDADES_GESTORAS


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="app.scraper", description="Scraper ETL de despesas")
    sub = parser.add_subparsers(dest="comando", required=True)

    extract = sub.add_parser("extract", help="Extrai um mês específico")
    extract.add_argument("--ug", type=int, required=True, choices=sorted(UNIDADES_GESTORAS))
    extract.add_argument("--ano", type=int, required=True)
    extract.add_argument("--mes", type=int, required=True, choices=range(1, 13))

    backfill = sub.add_parser("backfill", help="Extrai todos os meses dos anos informados")
    backfill.add_argument("--ug", type=int, required=True, choices=sorted(UNIDADES_GESTORAS))
    backfill.add_argument("--ano-ini", type=int, required=True)
    backfill.add_argument("--ano-fim", type=int, required=True)

    sub.add_parser("status", help="Lista as últimas execuções")
    sub.add_parser(
        "consolidate", help="Consolida o staging no modelo dimensional (idempotente)"
    )
    sub.add_parser("refresh-views", help="Atualiza as materialized views analíticas")
    return parser


async def _cmd_extract(args: argparse.Namespace) -> int:
    metrics = await run_extraction(args.ug, args.ano, args.mes)
    print(
        f"[{metrics['status']}] UG={args.ug} {args.mes:02d}/{args.ano} — "
        f"páginas={metrics['paginas']} registros={metrics['registros_recebidos']} "
        f"inseridos={metrics['inseridos']} atualizados={metrics['atualizados']}"
    )
    return 0 if metrics["status"] == "done" else 1


async def _cmd_backfill(args: argparse.Namespace) -> int:
    total_inseridos = total_atualizados = falhas = 0
    for ano in range(args.ano_ini, args.ano_fim + 1):
        for mes in range(1, 13):
            try:
                metrics = await run_extraction(args.ug, ano, mes)
            except Exception as exc:  # noqa: BLE001 - backfill segue apesar de falhas
                print(f"UG={args.ug} {mes:02d}/{ano} → ERRO: {exc}")
                falhas += 1
                continue
            total_inseridos += metrics["inseridos"]
            total_atualizados += metrics["atualizados"]
            print(
                f"UG={args.ug} {mes:02d}/{ano} → [{metrics['status']}] "
                f"registros={metrics['registros_recebidos']} "
                f"inseridos={metrics['inseridos']} atualizados={metrics['atualizados']}"
            )
    print(
        f"\nBackfill concluído: inseridos={total_inseridos} atualizados={total_atualizados} falhas={falhas}"
    )
    return 0 if falhas == 0 else 1


async def _cmd_status(_: argparse.Namespace) -> int:
    async with SessionFactory() as session:
        result = await session.execute(
            select(ExtracaoExecucao).order_by(ExtracaoExecucao.id.desc()).limit(20)
        )
        execucoes = result.scalars().all()

    if not execucoes:
        print("Nenhuma execução registrada.")
        return 0

    print(
        f"{'id':>6} {'relatorio':<14} {'ug':>3} {'exerc':>5} {'mes':>3}  "
        f"{'status':<8} {'pag':>4} {'regs':>6} {'ins':>6} {'atu':>6}"
    )
    for e in execucoes:
        mes = f"{e.mes:02d}" if e.mes is not None else "—"
        print(
            f"{e.id:>6} {e.relatorio:<14} {e.unidade_gestora_id:>3} {e.exercicio:>5} "
            f"{mes:>3}  {e.status:<8} {e.paginas:>4} {e.registros_recebidos:>6} "
            f"{e.inseridos:>6} {e.atualizados:>6}"
        )
    return 0


async def _cmd_consolidate(_: argparse.Namespace) -> int:
    metricas = await consolidar()
    print(
        f"Consolidação concluída: órgãos_novos={metricas['orgaos_novos']} "
        f"fatos_inseridos={metricas['fatos_inseridos']} "
        f"fatos_atualizados={metricas['fatos_atualizados']}"
    )
    return 0


async def _cmd_refresh_views(_: argparse.Namespace) -> int:
    views = await refresh_views()
    print(f"Views atualizadas: {', '.join(views)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    args = _build_parser().parse_args(argv)
    handlers = {
        "extract": _cmd_extract,
        "backfill": _cmd_backfill,
        "status": _cmd_status,
        "consolidate": _cmd_consolidate,
        "refresh-views": _cmd_refresh_views,
    }
    return asyncio.run(handlers[args.comando](args))


if __name__ == "__main__":
    raise SystemExit(main())
