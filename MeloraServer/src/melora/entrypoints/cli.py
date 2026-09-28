"""CLI `melora`, con los subcomandos `api` y `worker`."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys

from melora.identity.permissions import CREATABLE_ROLES, Role
from melora.platform.config import load_settings
from melora.platform.errors import ConfigurationError
from melora.platform.logging import configure_logging


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="melora", description="Servidor autohospedado de Melora")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("api", help="Arranca la API HTTP (migra, luego sirve)")
    subparsers.add_parser("worker", help="Arranca el worker (comprueba esquema, luego late)")

    create_user = subparsers.add_parser(
        "create-user",
        help="Crea una cuenta (M5). No administra usuarios: eso es la app",
    )
    create_user.add_argument("--username", required=True)
    create_user.add_argument("--email", required=True)
    create_user.add_argument(
        "--role",
        required=True,
        choices=[role.value for role in CREATABLE_ROLES],
        help="El Owner se crea al arrancar el servidor, no aquí",
    )
    # La contraseña **no** es un argumento: lo que se escribe en la línea de
    # comandos queda en el historial del terminal y lo ve cualquiera que
    # liste los procesos de la máquina mientras corre. Se pide por entrada
    # estándar, sin eco.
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
        # Import perezoso, no por estilo: `api_entrypoint` carga Uvicorn (y
        # FastAPI) en el proceso que lo importa. El worker arranca a través
        # de esta misma CLI (`melora worker`), así que un import de este
        # módulo a nivel superior le metería el framework web sin que lo
        # necesite (ADR-0010 §2.3, F4 de la revisión de M1).
        from melora.entrypoints import api_entrypoint

        return api_entrypoint.run(settings)
    if args.command == "worker":
        from melora.entrypoints import worker_entrypoint

        return worker_entrypoint.run(settings)
    if args.command == "create-user":
        return _create_user(settings, args)

    raise AssertionError(f"Subcomando no manejado: {args.command}")


def _create_user(settings: object, args: argparse.Namespace) -> int:
    """`melora create-user`, el alta mínima de M5 (§11, P1).

    Import perezoso por el mismo motivo que `api`: este módulo lo carga
    también `melora worker`, y arrastrarle el hasheo de contraseñas y el
    motor de base de datos en cada arranque sería pagar por algo que no usa.
    """
    from melora.identity.user_provisioning import (
        NewUser,
        UserProvisioningError,
        create_user,
    )

    password = getpass.getpass("Contraseña de la cuenta nueva: ")
    if password != getpass.getpass("Repítela: "):
        print("Las contraseñas no coinciden.", file=sys.stderr)
        return 2

    new_user = NewUser(
        username=args.username.strip(),
        email=args.email.strip(),
        password=password,
        role=Role(args.role),
    )
    try:
        user_id = asyncio.run(create_user(settings, new_user))
    except UserProvisioningError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(f"Cuenta creada: {new_user.username} ({new_user.role.value}) · {user_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
