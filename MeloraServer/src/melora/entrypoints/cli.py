"""CLI `melora`, con los subcomandos `api` y `worker`."""

from __future__ import annotations

import argparse
import sys

from melora.entrypoints import api_entrypoint, worker_entrypoint
from melora.platform.config import load_settings
from melora.platform.errors import ConfigurationError
from melora.platform.logging import configure_logging


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="melora", description="Servidor autohospedado de Melora")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("api", help="Arranca la API HTTP (migra, luego sirve)")
    subparsers.add_parser("worker", help="Arranca el worker (comprueba esquema, luego late)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    try:
        settings = load_settings()
    except ConfigurationError as exc:
        print(f"Configuración inválida: {exc}", file=sys.stderr)
        return 2

    configure_logging(settings.log_level)

    if args.command == "api":
        return api_entrypoint.run(settings)
    if args.command == "worker":
        return worker_entrypoint.run(settings)

    raise AssertionError(f"Subcomando no manejado: {args.command}")


if __name__ == "__main__":
    sys.exit(main())
