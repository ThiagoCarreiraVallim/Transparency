"""CLI do agente: python -m app.agent.cli "pergunta" [--chat-id X]."""

import argparse
import asyncio
import sys

from app.agent.agent import respond
from app.agent.llm import AgentNotConfiguredError


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.agent.cli",
        description="Pergunte sobre os gastos públicos de Sinop-MT.",
    )
    parser.add_argument("mensagem", help="Pergunta em português brasileiro")
    parser.add_argument(
        "--chat-id",
        default="cli",
        help="Identificador da conversa (mantém contexto entre chamadas)",
    )
    args = parser.parse_args()

    try:
        answer = asyncio.run(respond(args.mensagem, args.chat_id))
    except AgentNotConfiguredError as error:
        print(f"[agente desabilitado] {error}", file=sys.stderr)
        return 2

    print(answer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
