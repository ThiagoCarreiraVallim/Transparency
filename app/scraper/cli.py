"""CLI do scraper: extração pontual, backfill, status, consolidação e views.

Uso:
    python -m app.scraper.cli extract --ug 1 --ano 2024 --mes 1
    python -m app.scraper.cli extract-receitas --ug 1 --ano 2025 --mes 1
    python -m app.scraper.cli extract-despesas-detalhe --ug 1 --ano 2025 --mes 1
    python -m app.scraper.cli extract-contratos --ug 1 --ano 2025
    python -m app.scraper.cli extract-licitacoes --ug 1 --ano 2025
    python -m app.scraper.cli extract-remuneracao --ug 6 --ano 2026
    python -m app.scraper.cli extract-folha --ug 6 --ano 2025 --mes 7
    python -m app.scraper.cli backfill --ug 1 --ano-ini 2023 --ano-fim 2025
    python -m app.scraper.cli status
    python -m app.scraper.cli consolidate
    python -m app.scraper.cli refresh-views
"""

import argparse
import asyncio
import logging

from sqlalchemy import select

from app.analytics.consolidation import consolidate
from app.analytics.views import refresh_views
from app.core.db import SessionFactory
from app.scraper.models import ExtractionRun
from app.scraper.pipeline import run_extraction
from app.scraper.pipeline_contratos import run_extraction_contratos
from app.scraper.pipeline_despesas_detalhe import run_extraction_despesas_detalhe
from app.scraper.pipeline_folha import run_extraction_folha
from app.scraper.pipeline_licitacoes import run_extraction_licitacoes
from app.scraper.pipeline_receitas import run_extraction_receitas
from app.scraper.pipeline_remuneracao import run_extraction_remuneracao
from app.scraper.reports.despesas import MANAGING_UNITS

logger = logging.getLogger(__name__)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="app.scraper", description="Scraper ETL de despesas")
    sub = parser.add_subparsers(dest="command", required=True)

    extract = sub.add_parser("extract", help="Extrai um mês específico")
    extract.add_argument("--ug", type=int, required=True, choices=sorted(MANAGING_UNITS))
    extract.add_argument("--ano", type=int, required=True)
    extract.add_argument("--mes", type=int, required=True, choices=range(1, 13))

    extract_rec = sub.add_parser(
        "extract-receitas", help="Extrai o relatório de receitas de um mês (via browser)"
    )
    extract_rec.add_argument("--ug", type=int, required=True, choices=sorted(MANAGING_UNITS))
    extract_rec.add_argument("--ano", type=int, required=True)
    extract_rec.add_argument("--mes", type=int, required=True, choices=range(1, 13))

    extract_det = sub.add_parser(
        "extract-despesas-detalhe",
        help="Extrai os empenhos individuais emitidos em um mês (via browser)",
    )
    extract_det.add_argument("--ug", type=int, required=True, choices=sorted(MANAGING_UNITS))
    extract_det.add_argument("--ano", type=int, required=True)
    extract_det.add_argument("--mes", type=int, required=True, choices=range(1, 13))

    extract_con = sub.add_parser(
        "extract-contratos",
        help="Extrai os contratos de um exercício; sem filtro de mês (via browser)",
    )
    extract_con.add_argument("--ug", type=int, required=True, choices=sorted(MANAGING_UNITS))
    extract_con.add_argument("--ano", type=int, required=True)

    extract_lic = sub.add_parser(
        "extract-licitacoes",
        help="Extrai as licitações de um exercício; sem filtro de mês (via browser)",
    )
    extract_lic.add_argument("--ug", type=int, required=True, choices=sorted(MANAGING_UNITS))
    extract_lic.add_argument("--ano", type=int, required=True)

    extract_rem = sub.add_parser(
        "extract-remuneracao",
        help="Extrai a tabela salarial (cargos) vigente da UG; sem filtro de mês "
        "(via browser)",
    )
    extract_rem.add_argument("--ug", type=int, required=True, choices=sorted(MANAGING_UNITS))
    extract_rem.add_argument("--ano", type=int, required=True)

    extract_fol = sub.add_parser(
        "extract-folha",
        help="Extrai a folha de pagamento individual de um mês/competência (via browser)",
    )
    extract_fol.add_argument("--ug", type=int, required=True, choices=sorted(MANAGING_UNITS))
    extract_fol.add_argument("--ano", type=int, required=True)
    extract_fol.add_argument("--mes", type=int, required=True, choices=range(1, 13))

    backfill = sub.add_parser("backfill", help="Extrai todos os meses dos anos informados")
    backfill.add_argument("--ug", type=int, required=True, choices=sorted(MANAGING_UNITS))
    backfill.add_argument("--ano-ini", type=int, required=True)
    backfill.add_argument("--ano-fim", type=int, required=True)

    sub.add_parser("status", help="Lista as últimas execuções")
    sub.add_parser("consolidate", help="Consolida o staging no modelo dimensional (idempotente)")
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


async def _cmd_extract_receitas(args: argparse.Namespace) -> int:
    metrics = await run_extraction_receitas(args.ug, args.ano, args.mes)
    print(
        f"[{metrics['status']}] receitas UG={args.ug} {args.mes:02d}/{args.ano} — "
        f"páginas={metrics['paginas']} registros={metrics['registros_recebidos']} "
        f"inseridos={metrics['inseridos']} atualizados={metrics['atualizados']}"
    )
    return 0 if metrics["status"] == "done" else 1


async def _cmd_extract_despesas_detalhe(args: argparse.Namespace) -> int:
    metrics = await run_extraction_despesas_detalhe(args.ug, args.ano, args.mes)
    print(
        f"[{metrics['status']}] despesas_detalhe UG={args.ug} {args.mes:02d}/{args.ano} — "
        f"páginas={metrics['paginas']} registros={metrics['registros_recebidos']} "
        f"inseridos={metrics['inseridos']} atualizados={metrics['atualizados']}"
    )
    return 0 if metrics["status"] == "done" else 1


async def _cmd_extract_contratos(args: argparse.Namespace) -> int:
    metrics = await run_extraction_contratos(args.ug, args.ano)
    print(
        f"[{metrics['status']}] contratos UG={args.ug}/{args.ano} — "
        f"páginas={metrics['paginas']} registros={metrics['registros_recebidos']} "
        f"inseridos={metrics['inseridos']} atualizados={metrics['atualizados']}"
    )
    return 0 if metrics["status"] == "done" else 1


async def _cmd_extract_licitacoes(args: argparse.Namespace) -> int:
    metrics = await run_extraction_licitacoes(args.ug, args.ano)
    print(
        f"[{metrics['status']}] licitações UG={args.ug}/{args.ano} — "
        f"páginas={metrics['paginas']} registros={metrics['registros_recebidos']} "
        f"inseridos={metrics['inseridos']} atualizados={metrics['atualizados']}"
    )
    return 0 if metrics["status"] == "done" else 1


async def _cmd_extract_remuneracao(args: argparse.Namespace) -> int:
    metrics = await run_extraction_remuneracao(args.ug, args.ano)
    print(
        f"[{metrics['status']}] remuneracao UG={args.ug}/{args.ano} — "
        f"páginas={metrics['paginas']} registros={metrics['registros_recebidos']} "
        f"inseridos={metrics['inseridos']} atualizados={metrics['atualizados']}"
    )
    return 0 if metrics["status"] == "done" else 1


async def _cmd_extract_folha(args: argparse.Namespace) -> int:
    metrics = await run_extraction_folha(args.ug, args.ano, args.mes)
    print(
        f"[{metrics['status']}] folha UG={args.ug} {args.mes:02d}/{args.ano} — "
        f"páginas={metrics['paginas']} registros={metrics['registros_recebidos']} "
        f"inseridos={metrics['inseridos']} atualizados={metrics['atualizados']}"
    )
    return 0 if metrics["status"] == "done" else 1


async def _cmd_backfill(args: argparse.Namespace) -> int:
    total_inserted = total_updated = failures = 0
    for ano in range(args.ano_ini, args.ano_fim + 1):
        for mes in range(1, 13):
            try:
                # Consolidação fica para o fim: uma única passada em vez de
                # uma varredura completa do staging por mês.
                metrics = await run_extraction(args.ug, ano, mes, consolidate_after=False)
            except Exception as exc:  # noqa: BLE001 - backfill segue apesar de failures
                print(f"UG={args.ug} {mes:02d}/{ano} → ERRO: {exc}")
                failures += 1
                continue
            total_inserted += metrics["inseridos"]
            total_updated += metrics["atualizados"]
            print(
                f"UG={args.ug} {mes:02d}/{ano} → [{metrics['status']}] "
                f"registros={metrics['registros_recebidos']} "
                f"inseridos={metrics['inseridos']} atualizados={metrics['atualizados']}"
            )
    if failures < (args.ano_fim - args.ano_ini + 1) * 12:
        try:
            metrics = await consolidate()
            print(
                f"Consolidação final: órgãos_novos={metrics['orgaos_novos']} "
                f"fatos_inseridos={metrics['fatos_inseridos']} "
                f"fatos_atualizados={metrics['fatos_atualizados']}"
            )
        except Exception:
            logger.exception("Consolidação final do backfill falhou")
    print(
        f"\nBackfill concluído: inseridos={total_inserted} atualizados={total_updated} failures={failures}"
    )
    return 0 if failures == 0 else 1


async def _cmd_status(_: argparse.Namespace) -> int:
    async with SessionFactory() as session:
        result = await session.execute(
            select(ExtractionRun).order_by(ExtractionRun.id.desc()).limit(20)
        )
        runs = result.scalars().all()

    if not runs:
        print("Nenhuma execução registrada.")
        return 0

    print(
        f"{'id':>6} {'relatorio':<14} {'ug':>3} {'exerc':>5} {'mes':>3}  "
        f"{'status':<8} {'pag':>4} {'regs':>6} {'ins':>6} {'atu':>6}"
    )
    for e in runs:
        mes = f"{e.mes:02d}" if e.mes is not None else "—"
        print(
            f"{e.id:>6} {e.relatorio:<14} {e.unidade_gestora_id:>3} {e.exercicio:>5} "
            f"{mes:>3}  {e.status:<8} {e.paginas:>4} {e.registros_recebidos:>6} "
            f"{e.inseridos:>6} {e.atualizados:>6}"
        )
    return 0


async def _cmd_consolidate(_: argparse.Namespace) -> int:
    metrics = await consolidate()
    print(
        f"Consolidação concluída: órgãos_novos={metrics['orgaos_novos']} "
        f"fatos_inseridos={metrics['fatos_inseridos']} "
        f"fatos_atualizados={metrics['fatos_atualizados']}"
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
        "extract-receitas": _cmd_extract_receitas,
        "extract-despesas-detalhe": _cmd_extract_despesas_detalhe,
        "extract-contratos": _cmd_extract_contratos,
        "extract-licitacoes": _cmd_extract_licitacoes,
        "extract-remuneracao": _cmd_extract_remuneracao,
        "extract-folha": _cmd_extract_folha,
        "backfill": _cmd_backfill,
        "status": _cmd_status,
        "consolidate": _cmd_consolidate,
        "refresh-views": _cmd_refresh_views,
    }
    return asyncio.run(handlers[args.command](args))


if __name__ == "__main__":
    raise SystemExit(main())
