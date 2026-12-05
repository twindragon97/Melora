"""CLI `melora`, con los subcomandos `api` y `worker`."""

from __future__ import annotations

import argparse
import asyncio
import enum
import getpass
import logging
import sys
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, NoReturn

from melora.identity.permissions import CREATABLE_ROLES, Role
from melora.platform.config import (
    Environment,
    Settings,
    load_declared_environment,
    load_settings,
)
from melora.platform.config_validation import configuration_errors_header, validate_configuration
from sqlalchemy.exc import SQLAlchemyError

from melora.platform.errors import ConfigurationError, DatabaseUnavailableError
from melora.platform.logging import configure_logging

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import Any

    from melora.audit.entry import ChangeSummary
    from melora.backup.new_instance_assessment import NewInstanceAssessment
    from melora.platform.keyring import Keyring, SetAsideExposure
    from melora.platform.security_journal.journal_import import JournalImportResult, JournalImportValidation
    from melora.platform.security_journal.rebuild import JournalRebuildResult, JournalRebuildValidation

logger = logging.getLogger(__name__)


def _build_parser(environment: Environment) -> argparse.ArgumentParser:
    """Construye el parser de `melora`.

    `environment` decide si `seed` existe como subcomando (M6 §5.1 guarda 4).
    Se recibe ya resuelto -- en vez de leerlo aquí dentro -- porque quien
    llama (`main`) lo obtiene con `load_declared_environment()`, que es una
    lectura parcial independiente de `Settings`: `_build_parser()` se sigue
    pudiendo invocar (y `melora --help` sigue funcionando) sin que existan
    credenciales de base de datos válidas, la misma razón por la que ya se
    llamaba antes de `load_settings()`.
    """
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

    delete_user = subparsers.add_parser(
        "delete-user",
        help="Elimina una cuenta y seudonimiza su rastro de auditoría. Irreversible",
    )
    delete_user.add_argument("--username", required=True)
    # No hay `--yes`: la confirmación es teclear el nombre de la cuenta, y un
    # script que de verdad lo quiera puede dárselo por entrada estándar.

    subparsers.add_parser(
        "break-glass",
        help="Restablece la contraseña del Owner (D-101). Emergencia: solo en el host del servidor",
    )
    # Sin argumentos: no hay `--username` porque el Owner activo es uno solo, ni
    # contraseña ni `--yes` por las mismas razones que en `create-user` y
    # `delete-user`. Tampoco hay ruta HTTP equivalente, y no debe haberla.

    restore = subparsers.add_parser(
        "restore",
        help="Restaura una copia de seguridad (M25 P3). Sobrescribe base y ficheros; con `api` y `worker` parados",
    )
    restore.add_argument("backup_directory", help="Directorio de la copia (dentro de /backups)")
    restore.add_argument("--yes", action="store_true", help="Confirma la restauración; sin él no se hace nada")
    restore.add_argument(
        "--key-file",
        default=None,
        help="Fichero con la clave maestra de la copia, para restaurar en una instancia sin clave",
    )

    restore_historical = subparsers.add_parser(
        "restore-historical",
        help="Resucita cuentas eliminadas anulando sus tombstones (M25 P9). Peligrosa: solo en el host, con `api` y `worker` parados",
    )
    restore_historical.add_argument(
        "--ignore-tombstones",
        action="store_true",
        help="Reconoce que los tombstones de las cuentas elegidas dejan de aplicarse; sin ella no se hace nada",
    )

    artists = subparsers.add_parser("artists", help="Operaciones sobre la identidad de artistas")
    artists_commands = artists.add_subparsers(dest="artists_command", required=True)
    backfill = artists_commands.add_parser(
        "backfill-provider-ids",
        help="Rellena la referencia de YouTube Music de artistas existentes (M10 S24)",
    )
    backfill.add_argument(
        "--limit", type=int, default=None, help="Máximo de artistas a examinar (>= 1)"
    )
    backfill.add_argument(
        "--dry-run",
        action="store_true",
        help="Consulta al proveedor pero no escribe nada",
    )

    lastfm = subparsers.add_parser("lastfm", help="Operaciones sobre la integración con Last.fm")
    lastfm_commands = lastfm.add_subparsers(dest="lastfm_command", required=True)
    lastfm_commands.add_parser(
        "clear-stop",
        help="Levanta la parada `suspended` (error 26) de Last.fm tras resolverla con Last.fm (M22)",
    )

    lastfm_commands.add_parser(
        "purge-data",
        help="Borra de toda la instancia lo leído de Last.fm, mixes y recomendaciones incluidos (M23b S16c)",
    ).add_argument("--yes", action="store_true", help="Confirma el borrado; sin él no se hace nada")

    lastfm_commands.add_parser(
        "dismiss-purge-notice",
        help="Retira el aviso de purgado pendiente sin borrar datos; no cumple la obligación (D-398)",
    ).add_argument("--yes", action="store_true", help="Confirma que has evaluado el aviso; sin él sólo explica")

    journal = subparsers.add_parser("journal", help="Operaciones sobre el diario de seguridad (M25 P9)")
    journal_commands = journal.add_subparsers(dest="journal_command", required=True)
    journal_rebuild = journal_commands.add_parser(
        "rebuild-from-db",
        help="Reconstruye el diario perdido desde su espejo en la base. Sin bandera, sólo si la base NO se restauró; "
        "con --database-was-restored, si SÍ se restauró (ADR-0004 §8.7)",
    )
    journal_rebuild.add_argument(
        "--database-was-restored",
        action="store_true",
        help="Reconoce que la base SÍ se restauró desde una copia y que los borrados posteriores al volcado son "
        "incognoscibles: esas cuentas resucitarán. Sustituye a la declaración «la base no se restauró»",
    )
    journal_import = journal_commands.add_parser(
        "import-from-backup",
        help="Importa la exportación del diario de una copia cuando el diario se perdió y la base se restauró (ADR-0004 §8.7)",
    )
    journal_import.add_argument("backup_directory", help="Directorio de la copia que lleva la exportación del diario")
    journal_import.add_argument(
        "--accept-journal-loss",
        action="store_true",
        help="Reconoce que los borrados posteriores a la exportación son incognoscibles y esas cuentas resucitarán; "
        "sin ella sólo explica",
    )

    personalization = subparsers.add_parser(
        "personalization", help="Comprobación de la personalización con Last.fm (M23a)"
    )
    personalization_commands = personalization.add_subparsers(dest="personalization_command", required=True)
    for name, help_text in (
        ("show", "Muestra recuentos y estado de un usuario, sin nombres. Sólo lectura"),
        ("evaluate", "Reevalúa la readiness de un usuario ahora, sin llamadas a Last.fm"),
        ("generate", "Adelanta el turno de generación de mixes de un usuario (sólo `not_before`; M23b S19)"),
    ):
        personalization_commands.add_parser(name, help=help_text).add_argument(
            "--user", required=True, help="Usuario de Melora"
        )

    if environment is Environment.DEVELOPMENT:
        # Guarda de registro (M6 §5.1 guarda 4): en cualquier entorno que no
        # sea development, este bloque no se ejecuta y `seed` no existe como
        # subcomando -- ni `melora --help` lo menciona ni `melora seed ...`
        # se puede invocar, porque argparse ni siquiera sabe que la palabra
        # existe. Es una medida de usabilidad, no la guarda real: la guarda
        # real se repite en tiempo de ejecución dentro de `_seed` contra
        # `Settings.is_development`, para el caso de un parser construido en
        # un momento distinto al de la ejecución.
        seed = subparsers.add_parser(
            "seed",
            help="Siembra o retira el catálogo de demostración (M6 §5, solo desarrollo)",
        )
        seed_target = seed.add_mutually_exclusive_group(required=True)
        seed_target.add_argument(
            "--demo-catalog",
            action="store_true",
            help="Siembra el catálogo de demostración fijo y determinista",
        )
        seed_target.add_argument(
            "--reset-demo-catalog",
            action="store_true",
            help="Retira exactamente el lote sembrado, y nada más",
        )

    return parser


def main(argv: list[str] | None = None) -> int:
    declared_environment = load_declared_environment()
    args = _build_parser(declared_environment).parse_args(argv)

    # Antes de `load_settings()`, a proposito: retirar el aviso solo toca el directorio de instancia (ruta fija) y no
    # necesita configuracion. Tras restaurar, la instancia puede estar a medio configurar, y un comando que no arranca
    # empuja al operador al `rm` a mano, que no deja constancia (D-398).
    if args.command == "lastfm" and args.lastfm_command == "dismiss-purge-notice":
        return _lastfm_dismiss_purge_notice(args)

    if args.command in ("api", "worker"):
        # Los dos procesos que sirven validan toda la configuración (Last.fm a
        # medias y URL pública incluidas) y la informan junta, por stderr: aún no
        # hay logging configurado porque éste necesita `settings`.
        configuration_errors: list[ConfigurationError] = []
        try:
            settings = load_settings()
        except ConfigurationError as exc:
            configuration_errors.append(exc)
        configuration_errors.extend(validate_configuration())
        if configuration_errors:
            print(configuration_errors_header(len(configuration_errors)), file=sys.stderr)
            for error in configuration_errors:
                print(f"  - {error}", file=sys.stderr)
            return 2
    else:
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

        return api_entrypoint.run(settings, configuration_validated=True)
    if args.command == "worker":
        from melora.entrypoints import worker_entrypoint

        return worker_entrypoint.run(settings, configuration_validated=True)
    if args.command == "create-user":
        return _create_user(settings, args)
    if args.command == "delete-user":
        return _delete_user(settings, args)
    if args.command == "break-glass":
        return _break_glass(settings)
    if args.command == "seed":
        return _seed(settings, args)
    if args.command == "restore":
        return _restore(settings, args)
    if args.command == "restore-historical":
        return _restore_historical(settings, args)
    if args.command == "journal":
        if args.journal_command == "import-from-backup":
            return _journal_import_from_backup(settings, args)
        if args.journal_command == "rebuild-from-db":
            return _journal_rebuild_from_db(settings, database_was_restored=args.database_was_restored)
        raise AssertionError(f"Subcomando de journal no manejado: {args.journal_command}")
    if args.command == "artists":
        return _artists_backfill(settings, args)
    if args.command == "lastfm":
        if args.lastfm_command == "purge-data":
            return _lastfm_purge_data(settings, args)
        return _lastfm_clear_stop(settings)

    if args.command == "personalization":
        return _personalization(settings, args)

    raise AssertionError(f"Subcomando no manejado: {args.command}")


def _personalization(settings: Settings, args: argparse.Namespace) -> int:
    """`melora personalization show|evaluate` (M23a S15). Rol propietario; ver `personalization_commands`."""
    from datetime import datetime, timezone

    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.lastfm import personalization_commands as commands
    from melora.lastfm.readiness_store import PostgresReadinessEvaluator
    from melora.personalization import generation_report

    login = args.user.strip()

    async def run() -> int:
        engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
        try:
            user_id = await commands.find_user_id(engine, login)
            if user_id is None:
                print(f"No existe el usuario `{login}`.", file=sys.stderr)
                return 2
            if args.personalization_command == "generate":
                demand = await generation_report.request_generation(engine, user_id)
                if demand is None:
                    print(
                        f"user: {login}  no se pide turno: el motor no está `ready` o no hay vínculo con Last.fm",
                        file=sys.stderr,
                    )
                    return 1
                if demand == "none":
                    print(f"user: {login}  mixes al día (demand: none); no hay turno")
                    return 0
                print(f"user: {login}  generation turn due now  demand: {demand}")
                return 0
            evaluator = PostgresReadinessEvaluator(engine)
            now = datetime.now(timezone.utc)
            if args.personalization_command == "show":
                print(commands.render_report(await commands.load_report(engine, evaluator, user_id, login, now)))
                print(generation_report.render_generation_report(
                    await generation_report.load_generation_report(engine, user_id)
                ))
                return 0
            result = await evaluator.evaluate(user_id, now, force=True)
            print(commands.render_evaluation(login, result))
            return 0 if result is not None else 1
        finally:
            await engine.dispose()

    try:
        return asyncio.run(run())
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return 2


def _restore(settings: Settings, args: argparse.Namespace) -> int:
    """`melora restore <copia> --yes` (M25 P3-3, ADR-0044 P3). Rol propietario.

    Corre en el servicio `restore` de compose, no en `api` (que monta `media` en solo lectura). Orden de
    las guardas: copia válida -> confirmación -> autenticación de la copia con la clave maestra -> servicios
    parados. La validación va primero para que una copia inválida se rechace sin pedir nada, la autenticación
    va antes de tocar la base o los ficheros, y la comprobación de conexiones va al final porque es la única
    que abre conexión con la base.
    """
    from pathlib import Path

    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.backup.errors import BackupError
    from melora.backup.new_instance import NotNewInstanceReason
    from melora.backup.new_instance_assessment import describe_assessment
    from melora.backup.restore import (
        UNSETTLED_NOTICE_STATUSES,
        RestoreIncompleteAfterDatabaseError,
        purge_notice_message,
        restore_backup,
    )
    from melora.backup.restore_guard import application_role_names, count_application_connections
    from melora.backup.restore_plan import validate_backup
    from melora.media.servable_audio import DEFAULT_MEDIA_ROOT
    from melora.platform.config import SECRET_KEY_ENV, SECRET_KEY_FILE_ENV, load_keyring_settings
    from melora.platform.keyring import (
        INITIAL_KEY_VERSION,
        Keyring,
        check_key_destination_writable,
        read_key_source,
    )
    from melora.platform.storage_access import StorageAccessError, check_writable_dir

    backup_directory = Path(args.backup_directory)
    try:
        plan = validate_backup(backup_directory)
    except (BackupError, OSError) as exc:
        print(f"Copia no válida; no se ha hecho nada: {exc}", file=sys.stderr)
        return 2

    manifest = plan.manifest
    if not args.yes:
        print(
            f"Se iba a restaurar la copia {backup_directory}\n"
            f"  instance_id: {manifest.instance_id}\n"
            f"  revisión de Alembic: {manifest.database.alembic_revision}\n"
            f"  fecha del manifiesto: {manifest.finished_at}\n"
            "Una restauración SOBRESCRIBE la base de datos entera y los ficheros de todos los usuarios, y no "
            "se puede deshacer. No se ha hecho nada: repite la orden con --yes para ejecutarla."
        )
        return 0

    supplied_keyring: Keyring | None = None
    supplied_key: bytes | None = None
    key_destination: Path | None = None
    key_file = getattr(args, "key_file", None)
    if key_file is not None:
        # `api` usaría la clave de la variable e ignoraría la que se instalaría en el llavero.
        keyring_settings = load_keyring_settings()
        if keyring_settings.secret_key_file is not None or keyring_settings.inline_secret_key is not None:
            print(
                f"Con --key-file no puede haber {SECRET_KEY_FILE_ENV} ni {SECRET_KEY_ENV} definidas: `api` usaría "
                "esa clave e ignoraría la aportada. Quita la variable y repite; no se ha hecho nada.",
                file=sys.stderr,
            )
            return 2
        try:
            # La clave validada se instala en el llavero tras restaurar la base, no antes.
            supplied_key = read_key_source(Path(key_file))
        except ConfigurationError as exc:
            print(f"{exc}\nNo se ha hecho nada.", file=sys.stderr)
            return 2
        supplied_keyring = Keyring(active_version=INITIAL_KEY_VERSION, keys_by_version={INITIAL_KEY_VERSION: supplied_key})
        key_destination = keyring_settings.default_key_file

    # Primero la clave: sin ella `api` no arrancaría tras restaurar, y el instance_id del manifiesto no es de fiar
    # hasta que el MAC de la exportación lo respalde.
    copy_instance_id = _authenticated_copy_instance_id(backup_directory, manifest, supplied_keyring)
    if copy_instance_id is None:
        return 2

    if key_destination is not None:
        # Tras restaurar la base ya no hay vuelta atrás: si la clave no se va a poder instalar hay que saberlo ahora.
        try:
            check_key_destination_writable(key_destination)
        except ConfigurationError as exc:
            unsafe_destination_remedy = _unsafe_destination_remedy(exc)
            print(
                f"No se podrá instalar la clave aportada: {exc}\n"
                + (f"{unsafe_destination_remedy}\n" if unsafe_destination_remedy else "")
                + "Si el llavero está montado en sólo lectura, el servicio `restore` del compose tiene que montarlo "
                "con escritura. No se ha hecho nada.",
                file=sys.stderr,
            )
            return 2

    # Antes de escribir nada: una carpeta de media ajena haría fallar la restauración a medias.
    try:
        check_writable_dir(DEFAULT_MEDIA_ROOT)
    except StorageAccessError as exc:
        print(f"{exc}\nNo se ha hecho nada.", file=sys.stderr)
        return 2

    async def count_connections() -> int:
        engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
        try:
            return await count_application_connections(engine, settings)
        finally:
            await engine.dispose()

    try:
        connections = asyncio.run(count_connections())
    except (SQLAlchemyError, OSError) as exc:
        print(f"Error de base de datos ({type(exc).__name__}) al comprobar las conexiones; no se ha hecho nada.", file=sys.stderr)
        return 2
    if connections:
        print(
            f"Hay {connections} conexión(es) abierta(s) de {', '.join(application_role_names(settings))}: "
            "`api` o `worker` siguen en marcha. Páralos (docker compose stop api worker) y repite; "
            "no se ha hecho nada.",
            file=sys.stderr,
        )
        return 2

    assessment = _assess_restore_destination(settings, backup_directory, copy_instance_id, supplied_keyring)
    new_instance_text = describe_assessment(assessment)
    destination_is_new = assessment.verdict is not None and assessment.verdict.is_new_instance

    try:
        result = asyncio.run(restore_backup(backup_directory, settings))
    except RestoreIncompleteAfterDatabaseError as exc:
        # Base ya restaurada y ficheros sin restaurar, con el aviso de purgado en el estado que sea: no es un fallo
        # que repetir (un reintento ante «≠0» repetiria una restauracion destructiva), asi que sale 3.
        print(f"Restauración incompleta: {exc}", file=sys.stderr)
        if supplied_key is not None and key_destination is not None:
            try:
                _, key_message, key_warnings = _install_supplied_key(
                    supplied_key, key_destination, backup_directory, destination_is_new
                )
            except BaseException as interrupted:
                _reraise_unless_interruption(interrupted)
                _exit_after_interruption(key_destination, interrupted_during_install=True)
            print(key_message, file=sys.stderr)
            for warning in key_warnings:
                print(warning, file=sys.stderr)
        return 3
    except (BackupError, ConfigurationError) as exc:
        print(f"Restauración fallida: {exc}", file=sys.stderr)
        return 1
    except BaseException as interrupted:
        if supplied_key is None or key_destination is None:
            raise
        _reraise_unless_interruption(interrupted)
        _exit_after_interruption(key_destination, interrupted_during_install=False)

    # La base restaurada es la de la copia y solo se descifra con su clave: se instala antes de cualquier salida,
    # pero el fallo se cuenta después de los avisos de la restauración para que no se pierdan.
    key_failure_message: str | None = None
    if supplied_key is not None and key_destination is not None:
        try:
            key_installed, key_message, key_warnings = _install_supplied_key(
                supplied_key, key_destination, backup_directory, destination_is_new
            )
        except BaseException as interrupted:
            _reraise_unless_interruption(interrupted)
            _exit_after_interruption(key_destination, interrupted_during_install=True)
        if key_installed:
            print(key_message)
        else:
            key_failure_message = key_message
        for warning in key_warnings:
            print(warning, file=sys.stderr)

    notice_unsettled = result.purge_notice in UNSETTLED_NOTICE_STATUSES
    notice_message = purge_notice_message(
        result.purge_notice, result.purge_backup_taken_at, result.purge_last_purge_at
    )
    if notice_message is not None:
        # Informativo (sin marca de agua, copia dada por posterior, indeterminado con aviso dejado) va a stdout y
        # sale 0: cambiar el codigo haria que la restauracion sana, que es la rama mas comun, saliera 3. El resto
        # es una obligacion sin dejar y va a stderr.
        print(notice_message, file=sys.stderr if notice_unsettled else sys.stdout)
    print(
        f"Restaurada la copia {backup_directory} (revisión de Alembic {result.plan.manifest.database.alembic_revision}). "
        f"Ficheros devueltos: media {result.files.media}, carátulas {result.files.artwork}, "
        f"avatares {result.files.avatars}.\n"
        "El marcador S1 (restore-pending) está puesto y la instancia NO está lista todavía: la reconciliación "
        "se hará al arrancar `api`. No uses la instancia hasta que termine."
    )
    print(new_instance_text)
    if key_failure_message is not None:
        if notice_unsettled and destination_is_new:
            # El remedio de la clave manda importar el diario después; sin esto no se sabe por qué no se hizo ya.
            print(
                "El diario de la copia NO se ha importado porque queda una obligación de purgado sin dejar.",
                file=sys.stderr,
            )
        print(key_failure_message, file=sys.stderr)
        return 3
    # 0 restaurada (aviso informativo o dejado en disco); 1 fallo ANTES de tocar la base (`pg_restore` es una sola
    # transaccion: repetible); 2 rechazada sin tocar nada; 3 la base YA se restauro y queda algo que hacer a mano:
    # ficheros sin restaurar (excepcion arriba) u obligacion de purgado sin dejar. Con 3 no se repite la restauracion.
    # 4 la base esta restaurada pero el diario NO se importo (perdida de registros, validacion fallida o no se pudo
    # apartar lo del destino): se sigue a mano con `journal import-from-backup`. Tampoco se repite la restauracion.
    if notice_unsettled:
        if destination_is_new:
            print(
                "El diario de la copia NO se ha importado porque queda una obligación de purgado sin dejar. "
                f"{_JOURNAL_IMPORT_HINT.format(directory=backup_directory)}",
                file=sys.stderr,
            )
        return 3
    if not destination_is_new:
        # Restaurar sobre la misma instancia deja su diario donde estaba: no hay nada que importar.
        same_instance = assessment.verdict is not None and NotNewInstanceReason.SAME_INSTANCE_ID in assessment.verdict.reasons
        if not same_instance:
            print(
                f"{_JOURNAL_IMPORT_HINT.format(directory=backup_directory)}. El diario del destino tiene que estar "
                "ausente antes: apártalo (renómbralo) y repite solo esa orden."
            )
        return 0
    return _import_journal_after_restore(settings, backup_directory, manifest, copy_instance_id, supplied_keyring)


# Rotar la clave maestra no se puede hacer todavía, y generar otra dejaría los secretos guardados sin descifrar:
# el aviso no puede mandar a ninguna de las dos cosas.
_COMPROMISED_KEY_ADVICE = (
    "Restringe el acceso al llavero y a sus copias. Esta versión no permite rotar la clave maestra: no generes "
    "otra clave, porque dejaría indescifrables los secretos guardados."
)

_REMOVE_UNSAFE_ENTRY_REMEDY = (
    "Primero retira o aparta esa entrada de secret.key (no copies encima: un `cp` sobre un enlace simbólico "
    "escribiría la clave en su destino)."
)

# `api` genera una clave nueva si arranca sin `secret.key` y la base no tiene estado cifrado: no hay que arrancarla
# para arreglar el propietario. La imagen `melora-api` fija `USER root` y quien baja privilegios es el entrypoint;
# con `--entrypoint` se lo salta, así que el `chown` corre como root.
_FOREIGN_OWNER_REMEDY = (
    "Cambia el propietario del contenido del llavero al usuario del servicio (PUID:PGID) sin arrancar `api`, p. ej. "
    "`docker compose run --rm --entrypoint chown restore -R <PUID>:<PGID> /keyring`, y repite la orden. "
    "No arranques `api` antes de instalar la clave."
)


def _unsafe_destination_remedy(exc: BaseException) -> str:
    """Pasos previos cuando el destino de la clave se rechazó por su tipo o su propietario; vacío si no es el caso."""
    from melora.platform.keyring import UnsafeKeyDestinationError, UnsafeKeyDestinationReason

    if not isinstance(exc, UnsafeKeyDestinationError):
        return ""
    if exc.reason is UnsafeKeyDestinationReason.NOT_REGULAR:
        return _REMOVE_UNSAFE_ENTRY_REMEDY
    if exc.reason is UnsafeKeyDestinationReason.FOREIGN_OWNER:
        return f"{_REMOVE_UNSAFE_ENTRY_REMEDY} {_FOREIGN_OWNER_REMEDY}"
    return ""


def _set_aside_exposure_sentence(
    exposure: SetAsideExposure, set_aside_path: Path | None, content_was_readable: bool
) -> str:
    """Estado del fichero apartado según se pudo restringir o no; no afirma un 600 que no se comprobó."""
    from melora.platform.keyring import SetAsideExposure

    if exposure is SetAsideExposure.RESTRICTED:
        return "El apartado ya se ha dejado con permisos 600."
    if content_was_readable:
        return f"No se pudo dejar {set_aside_path} con permisos 600: restríngelo a mano (`chmod 600`)."
    return (
        f"No se pudieron cambiar los permisos de {set_aside_path} ni comprobar su contenido: restríngelo a mano "
        "(`chmod 600`)."
    )


def _install_supplied_key(
    key: bytes, destination: Path, backup_directory: Path, destination_is_new: bool
) -> tuple[bool, str, list[str]]:
    """Instala la clave aportada; devuelve (éxito, mensaje, avisos para stderr). Nunca lanza ni muestra la clave."""
    from melora.platform.keyring import SetAsideExposure, install_key

    try:
        installed = install_key(key, destination)
    except Exception as exc:  # noqa: BLE001 - se convierte en mensaje: la base ya está restaurada y hay que informar
        reason = str(exc) if isinstance(exc, ConfigurationError) else type(exc).__name__
        copy_remedy = (
            f"Copia el fichero de la clave aportada como secret.key en el llavero ({destination}) con permisos 600 "
            "y como propietario el usuario del servicio, antes de arrancar `api`."
        )
        unsafe_destination_remedy = _unsafe_destination_remedy(exc)
        remedy = f"{unsafe_destination_remedy} Después: {copy_remedy}" if unsafe_destination_remedy else copy_remedy
        if destination_is_new:
            remedy += f" Después importa el diario: {_JOURNAL_IMPORT_HINT.format(directory=backup_directory)}"
        return False, f"La base está restaurada pero la clave maestra NO está instalada: {reason}\n{remedy}", []

    warnings: list[str] = []
    if not installed.durability_confirmed:
        # La clave ya está publicada: no es un fallo, pero un corte inmediato podría perderla.
        warnings.append(
            f"La clave está instalada en {destination}, pero no se pudo confirmar que el sistema de ficheros la haya "
            "guardado. Comprueba que el fichero sigue ahí y con su contenido tras un reinicio, antes de arrancar `api`."
        )
    if installed.set_aside_exposure is not SetAsideExposure.NOT_EXPOSED:
        set_aside_content = _compare_set_aside_key(key, installed.set_aside_path)
        permissions_sentence = _set_aside_exposure_sentence(
            installed.set_aside_exposure,
            installed.set_aside_path,
            content_was_readable=set_aside_content is not _SetAsideContent.UNREADABLE,
        )
        if set_aside_content is _SetAsideContent.SAME:
            # Mismos bytes: la clave que sigue en uso es la que estuvo expuesta, no solo la apartada.
            warnings.append(
                f"La clave instalada en {destination} estuvo expuesta: el fichero anterior, apartado en "
                f"{installed.set_aside_path}, tenía los mismos bytes y era legible por otros usuarios. Considérala "
                f"comprometida. {_COMPROMISED_KEY_ADVICE} {permissions_sentence}"
            )
        else:
            same_key_caveat = ""
            if set_aside_content is _SetAsideContent.UNREADABLE:
                # Sin poder leerlo no se sabe si coincide con la instalada.
                same_key_caveat = (
                    " No se puede descartar que la clave instalada sea la misma que estuvo expuesta."
                )
            warnings.append(
                f"La clave anterior, apartada en {installed.set_aside_path}, era o pudo ser legible por otros "
                f"usuarios: considérala comprometida. {_COMPROMISED_KEY_ADVICE} {permissions_sentence}"
                f"{same_key_caveat}"
            )
    if installed.already_installed:
        return True, f"La clave aportada ya estaba instalada en {destination}.", warnings
    if installed.set_aside_path is None:
        return True, f"Clave aportada instalada en {destination} (no había clave anterior).", warnings
    return True, (
        f"Clave aportada instalada en {destination}; la clave anterior quedó apartada en {installed.set_aside_path}."
    ), warnings


class _SetAsideContent(enum.Enum):
    SAME = enum.auto()
    DIFFERENT = enum.auto()
    UNREADABLE = enum.auto()


def _compare_set_aside_key(key: bytes, set_aside_path: Path | None) -> _SetAsideContent:
    """Compara el fichero apartado con la clave instalada; distingue «distinta» de «no se pudo leer»."""
    import hmac

    from melora.platform.keyring import read_set_aside_key

    if set_aside_path is None:
        return _SetAsideContent.UNREADABLE
    set_aside_key = read_set_aside_key(set_aside_path)
    if set_aside_key is None:
        return _SetAsideContent.UNREADABLE
    if hmac.compare_digest(set_aside_key, key):
        return _SetAsideContent.SAME
    return _SetAsideContent.DIFFERENT


def _reraise_unless_interruption(raised: BaseException) -> None:
    """Deja pasar lo que no sea una interrupción (`Exception`, `SystemExit`): solo Ctrl-C y similares se convierten."""
    if isinstance(raised, (Exception, SystemExit)):
        raise raised


def _exit_after_interruption(key_destination: Path, interrupted_during_install: bool) -> NoReturn:
    """Ctrl-C con --key-file: no se sabe si `pg_restore` llegó a correr, así que se dice lo que consta y sale 3.

    Sale 3 y no 130 porque un envoltorio que reintente ante una interrupción repetiría una restauración destructiva.
    """
    if interrupted_during_install:
        # La instalación solo empieza con la base ya restaurada, así que aquí no hay duda sobre ella.
        database_state = "la base ya está restaurada"
        key_state = (
            f"la interrupción llegó durante la instalación de la clave aportada: comprueba si {key_destination} la "
            "contiene antes de arrancar `api`. Pueden quedar ficheros `secret.key.set-aside-*` en el llavero: no los "
            "borres sin comprobar que `secret.key` contiene una clave válida. Mira antes su modo: si era legible "
            "por otros, la clave apartada está comprometida y, si coincide con `secret.key`, también la instalada "
            f"({_COMPROMISED_KEY_ADVICE}). Después déjalos con permisos 600"
        )
    else:
        database_state = "puede que la base ya esté restaurada"
        key_state = (
            "la clave aportada NO se ha instalado: si `api` no arranca, copia el fichero de la clave como "
            f"secret.key en el llavero ({key_destination}) con permisos 600"
        )
    print(
        f"La restauración se interrumpió; {database_state}. {key_state}. No repitas la "
        "restauración sin comprobar el estado de la base.",
        file=sys.stderr,
    )
    raise SystemExit(3)


_EXIT_RESTORED_JOURNAL_NOT_IMPORTED = 4

_JOURNAL_IMPORT_HINT = (
    "Para importar el diario de la copia, desde un terminal: "
    "melora journal import-from-backup {directory} --accept-journal-loss"
)

_DESTINATION_JOURNAL_ASIDE_SUFFIX = ".replaced-by-restore-"


class _UnsettableCheckpoint(Exception):
    """El punto de control del destino no es ni de la copia ni de otra instancia: no se sabe que es."""


def _set_aside_destination_journal(keyring: Keyring, copy_instance_id: str) -> list[Path]:
    """Renombra (nunca borra) el diario de una linea del destino y, solo si es del destino, su punto de control.

    El diario vive en el volumen de instancia, que no se traslada: se aparta siempre. El punto de control vive en el
    llavero, que el operador si traslada: si es de la instancia de la copia (usable) es justo lo que permite medir
    los registros perdidos y se deja; solo se aparta el que es de otra instancia. Cualquier otro caso inverificable
    no se toca y se rechaza con `_UnsettableCheckpoint`.

    Si un renombrado falla lanza la excepcion con `moved_aside` (lo ya apartado, que se queda apartado): quien llama
    dice donde.
    """
    import secrets
    from datetime import datetime, timezone

    from melora.platform.config import security_journal_checkpoint_directory, security_journal_directory
    from melora.platform.safe_read import path_presence
    from melora.platform.security_journal.checkpoint import (
        CHECKPOINT_FILE_NAME,
        CheckpointState,
        UnverifiableReason,
        read_checkpoint,
    )
    from melora.platform.security_journal.writer import journal_path

    checkpoint_file = security_journal_checkpoint_directory() / CHECKPOINT_FILE_NAME
    reading = read_checkpoint(checkpoint_file, keyring, copy_instance_id)
    if reading.state is CheckpointState.UNVERIFIABLE and reading.reason is not UnverifiableReason.OTHER_INSTANCE:
        raise _UnsettableCheckpoint
    to_set_aside = [journal_path(security_journal_directory())]
    if reading.state is CheckpointState.UNVERIFIABLE:
        to_set_aside.append(checkpoint_file)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    moved: list[Path] = []
    for original in to_set_aside:
        target = original.with_name(
            f"{original.name}{_DESTINATION_JOURNAL_ASIDE_SUFFIX}{stamp}-{secrets.token_hex(2)}"
        )
        try:
            # `path_presence` no sigue enlaces y distingue «ausente» de «no se sabe»: un fichero que no se puede
            # mirar no se da por ausente, porque entonces el diario del destino se quedaria sin apartar.
            presence = path_presence(original)
            if presence is None:
                raise PermissionError(f"no se pudo comprobar si existe {original.name}")
            if not presence:
                continue
            original.replace(target)
        except Exception as exc:
            # Cualquier fallo, no solo `OSError`: lo ya renombrado no debe quedar sin avisar.
            exc.moved_aside = moved  # type: ignore[attr-defined]
            raise
        moved.append(target)
    return moved


@dataclass
class _JournalImportProgress:
    """Etapa alcanzada por la importacion automatica, para que la red de seguridad sepa que significa el diario."""

    destination_set_aside: bool = False


def _import_journal_after_restore(
    settings: Settings,
    backup_directory: Path,
    manifest: Any,
    copy_instance_id: str,
    supplied_keyring: Keyring | None = None,
) -> int:
    """Red de seguridad: la base ya esta restaurada, asi que ninguna excepcion puede salir como 1 («repetible»)."""
    from melora.platform.config import security_journal_directory
    from melora.platform.security_journal.writer import journal_path

    progress = _JournalImportProgress()
    try:
        return _import_journal_steps(settings, backup_directory, manifest, copy_instance_id, progress, supplied_keyring)
    except BaseException as exc:  # noqa: BLE001 - la base ya esta restaurada: «1, repetible» o 130 sin aviso serian falsos
        if isinstance(exc, SystemExit):
            raise
        # Un Ctrl-C (o similar) tambien cae aqui: sin esto sale 130 y sin mensaje con la base ya restaurada.
        what_happened = "Error inesperado" if isinstance(exc, Exception) else "Interrupción"
        journal_written = False
        # Antes de apartar el diario del destino, el contenido que haya es del propio destino y no prueba que la
        # importacion escribiera nada.
        if progress.destination_set_aside:
            try:
                journal_written = _journal_has_content(journal_path(security_journal_directory()))
            except Exception:  # noqa: BLE001 - sin poder mirar el diario se asume que no hay nada que proteger
                journal_written = False
        already = ", ".join(path.name for path in getattr(exc, "moved_aside", []))
        if journal_written:
            advice = (
                "El diario ya tiene contenido: NO repitas la importación y revisa el estado antes de arrancar los "
                "servicios."
            )
        else:
            advice = "La base está restaurada y el diario NO se ha importado. " + _JOURNAL_IMPORT_HINT.format(
                directory=backup_directory
            )
            # El diario es lo primero que se aparta: si ya hay algo apartado, el diario ya no esta y pedirlo confunde.
            if not progress.destination_set_aside and not already:
                advice += (
                    ". El diario del destino tiene que estar ausente antes de importar: apártalo (renómbralo), "
                    "no lo borres."
                )
        # Solo el nombre del tipo: `str(exc)` puede llevar datos de la entrada.
        print(
            f"{what_happened} ({type(exc).__name__}) al importar el diario. "
            + (f"Apartados del destino (renombrados, no borrados): {already}. " if already else "")
            + advice,
            file=sys.stderr,
        )
        return 3 if journal_written else _EXIT_RESTORED_JOURNAL_NOT_IMPORTED


def _import_journal_steps(
    settings: Settings,
    backup_directory: Path,
    manifest: Any,
    copy_instance_id: str,
    progress: _JournalImportProgress,
    supplied_keyring: Keyring | None = None,
) -> int:
    """Importa el diario de la copia en un destino nuevo, sin ceremonia, solo si no se pierde ningun registro.

    La unica excepcion a la regla de que las declaraciones se teclean: la copia ya se autentico con la clave y el
    destino se evaluo como nuevo. Con perdida (`records_lost > 0`) o con cualquier fallo no se importa nada.
    """
    from melora.backup.errors import BackupError
    from melora.backup.restore_plan import check_journal_export
    from melora.platform.security_journal.journal_import import JournalImportError, JournalImportRestoreFailed
    from melora.platform.security_journal.restore_pending import RestoreStateNotLeftPending
    from melora.platform.security_journal.writer import JournalWrittenButNotClosed

    from melora.platform.config import load_keyring_settings, security_journal_directory
    from melora.platform.keyring import load_keyring_if_present
    from melora.platform.security_journal.writer import journal_path

    hint = _JOURNAL_IMPORT_HINT.format(directory=backup_directory)
    not_imported = f"El diario de la copia NO se ha importado; la base está restaurada. {hint}"

    # La clave aportada es la de la base restaurada; el llavero del destino puede tener otra o ninguna. Sin ella, se
    # carga una vez y solo si existe: cargarla con la ruta que puede generar una dejaria una clave nueva sin que nadie
    # la haya pedido.
    keyring = supplied_keyring
    if keyring is None:
        try:
            keyring = load_keyring_if_present(load_keyring_settings())
        except ConfigurationError as exc:
            print(f"No se puede leer la clave maestra ({type(exc).__name__}). {not_imported}", file=sys.stderr)
            return _EXIT_RESTORED_JOURNAL_NOT_IMPORTED
    if keyring is None:
        print(f"No hay clave maestra para importar el diario. {not_imported}", file=sys.stderr)
        return _EXIT_RESTORED_JOURNAL_NOT_IMPORTED

    # Pasaron minutos desde la comprobacion inicial y la restauracion: un servicio arrancado entretanto escribiria en
    # el diario que se va a apartar.
    if _application_services_block(settings, after_restore=True) is not None:
        print(f"No se ha apartado ni importado nada del diario. {not_imported}", file=sys.stderr)
        return _EXIT_RESTORED_JOURNAL_NOT_IMPORTED

    journal_file = journal_path(security_journal_directory())
    try:
        moved = _set_aside_destination_journal(keyring, copy_instance_id)
    except _UnsettableCheckpoint:
        print(
            "El punto de control del destino no es verificable y no se sabe de quién es; no se ha tocado. "
            f"{not_imported}",
            file=sys.stderr,
        )
        return _EXIT_RESTORED_JOURNAL_NOT_IMPORTED
    except OSError as exc:
        already = ", ".join(path.name for path in getattr(exc, "moved_aside", []))
        print(
            f"No se pudo apartar el diario o el punto de control del destino ({type(exc).__name__}); el diario de la "
            "copia NO se ha importado."
            + (f" Ya apartados, sin borrar: {already}." if already else "")
            + f" La base está restaurada. {hint}",
            file=sys.stderr,
        )
        return _EXIT_RESTORED_JOURNAL_NOT_IMPORTED
    progress.destination_set_aside = True
    if moved:
        print("Apartados del destino (renombrados, no borrados): " + ", ".join(str(path) for path in moved))

    try:
        # Se vuelve a leer y a autenticar aqui: lo comprobado antes de `pg_restore` no se reutiliza.
        export_file = check_journal_export(backup_directory, manifest)
        export_block = manifest.journal_export
        validation = asyncio.run(_validate_journal_import(settings, keyring, export_file, export_block))
        if validation.records_lost:
            print(
                f"La exportación faltaría al menos {validation.records_lost} registro(s) del diario: eso exige la "
                f"ceremonia. {not_imported}",
                file=sys.stderr,
            )
            return _EXIT_RESTORED_JOURNAL_NOT_IMPORTED
        result = asyncio.run(_run_journal_import(settings, keyring, export_file, export_block, 0))
    except JournalWrittenButNotClosed as exc:
        print(
            f"El diario ya está escrito pero no se cerró ({type(exc).__name__}). NO repitas la importación; "
            "revisa el estado antes de arrancar los servicios.",
            file=sys.stderr,
        )
        return 3
    except RestoreStateNotLeftPending:
        print(f"{_RESTORE_STATE_NOT_LEFT_MESSAGE}\n{not_imported}", file=sys.stderr)
        return _EXIT_RESTORED_JOURNAL_NOT_IMPORTED
    except JournalImportRestoreFailed as exc:
        # Se toco algo (punto de control apartado sin devolver): sale 3 y no se remite a importar, que no ayuda.
        _print_refusal_with_pending_note(str(exc), settings, database_was_restored=True)
        return 3
    except JournalImportError as exc:
        print(f"{exc}\n{not_imported}", file=sys.stderr)
        return _EXIT_RESTORED_JOURNAL_NOT_IMPORTED
    except (BackupError, ConfigurationError, DatabaseUnavailableError, SQLAlchemyError, OSError) as exc:
        print(f"Error ({type(exc).__name__}) al importar el diario. {not_imported}", file=sys.stderr)
        return _EXIT_RESTORED_JOURNAL_NOT_IMPORTED
    except BaseException as exc:
        # Ctrl-C posterior al `fsync`: el diario esta entero y no hay auditoria.
        _exit_if_interrupted_after_journal_written(exc, journal_file)
        raise

    freshness_proven = _freshness_proven(result)
    notice_failure_remedy: str | None = None
    try:
        _settle_restore_notice(security_journal_directory(), freshness_proven, backup_directory)
    except Exception as exc:  # noqa: BLE001 - el diario ya esta escrito: se sigue y se avisa con el remedio
        notice_failure_remedy = _restore_notice_failure_remedy(exc, freshness_proven, backup_directory)
    except BaseException as exc:
        # Ctrl-C entre importar y auditar: el diario esta entero y no hay auditoria.
        _print_interrupted_settling_notice(exc, result, freshness_proven)
        raise SystemExit(3) from None

    try:
        summary = _journal_import_new_instance_summary(copy_instance_id, backup_directory, result)
        asyncio.run(_record_journal_import_new_instance_audit(settings, summary))
    except BaseException as exc:
        # Devuelve 3 aqui mismo: la red de `_import_journal_after_restore` podria leerlo como un fallo anterior a
        # escribir.
        _print_journal_written_without_audit(exc, result)
        if result.checkpoint_left_contradicting:
            print(_CONTRADICTING_CHECKPOINT_REMEDY, file=sys.stderr)
        if notice_failure_remedy is not None:
            print(notice_failure_remedy, file=sys.stderr)
        if not isinstance(exc, Exception):
            raise SystemExit(3) from None
        return 3

    print(
        f"Diario importado: {result.lines_imported} línea(s), hasta la generación {result.last_generation}. "
        f"{_freshness_sentence(freshness_proven)}"
    )
    if result.checkpoint_left_contradicting:
        print(_CONTRADICTING_CHECKPOINT_REMEDY, file=sys.stderr)
    if notice_failure_remedy is not None:
        print(notice_failure_remedy, file=sys.stderr)
    return 3 if result.checkpoint_left_contradicting or notice_failure_remedy is not None else 0


def _freshness_proven(result: JournalImportResult) -> bool:
    """El punto de control de la copia atestigua la frescura solo si es utilizable y no se aparto.

    Un punto de control apartado por perdida de registros esta superado: ya no atestigua nada.
    """
    from melora.platform.security_journal.checkpoint import CheckpointState

    return result.checkpoint_state is CheckpointState.USABLE and not result.checkpoint_set_aside


_FRESHNESS_PROVEN_SENTENCE = "La frescura queda atestiguada por el punto de control de la copia."
_FRESHNESS_NOT_PROVEN_SENTENCE = "La frescura NO se ha probado."


def _freshness_sentence(freshness_proven: bool) -> str:
    return _FRESHNESS_PROVEN_SENTENCE if freshness_proven else _FRESHNESS_NOT_PROVEN_SENTENCE


def _print_journal_written_without_audit(exc: BaseException, result: JournalImportResult) -> None:
    # Solo la clase: el `DETAIL` de PostgreSQL puede llevar datos.
    print(
        f"Error ({type(exc).__name__}) al auditar DESPUÉS de importar: el diario ya está escrito "
        f"({result.lines_imported} línea(s), hasta la generación {result.last_generation}) pero no hay apunte de "
        "auditoría. NO repitas la importación y NO arranques los servicios sin dejar constancia.",
        file=sys.stderr,
    )


def _print_interrupted_settling_notice(
    exc: BaseException, result: JournalImportResult, freshness_proven: bool, leftover: str = ""
) -> None:
    """Interrupcion entre importar el diario y auditar, mientras se ponia o retiraba el aviso de frescura."""
    notice_state = (
        "El aviso de una restauración anterior puede NO haberse retirado."
        if freshness_proven
        else "El aviso de frescura no probada puede NO haber quedado puesto."
    )
    # Solo la clase: el texto de la excepcion puede llevar rutas o datos.
    print(
        f"Interrumpido ({type(exc).__name__}) tras importar el diario y antes de auditar: el diario ya está escrito "
        f"({result.lines_imported} línea(s), hasta la generación {result.last_generation}) pero no hay apunte de "
        f"auditoría. {notice_state} NO repitas la importación y NO arranques los servicios sin dejar constancia."
        + leftover,
        file=sys.stderr,
    )
    if result.checkpoint_left_contradicting:
        print(_CONTRADICTING_CHECKPOINT_REMEDY, file=sys.stderr)


def _settle_restore_notice(instance_directory: Path, freshness_proven: bool, backup_directory: Path) -> None:
    """Con la frescura sin probar pone el aviso; con ella probada retira el de una restauracion anterior."""
    from datetime import UTC, datetime

    from melora.backup.database_dump import parse_backup_mark
    from melora.backup.restore_notice_marker import raise_restore_notice, withdraw_restore_notice

    if freshness_proven:
        withdraw_restore_notice(instance_directory)
    else:
        raise_restore_notice(instance_directory, datetime.now(UTC), parse_backup_mark(backup_directory.name))


def _restore_notice_failure_remedy(exc: Exception, freshness_proven: bool, backup_directory: Path) -> str:
    """Solo la clase de la excepcion: el texto puede llevar rutas o datos."""
    from melora.backup.database_dump import parse_backup_mark

    if freshness_proven:
        return (
            f"Error ({type(exc).__name__}) al retirar el aviso de frescura no probada de una restauración anterior: "
            "puede seguir visible en Administración aunque esta copia sí atestigua la frescura. Se descarta desde "
            "Administración; si Administración dice que no se puede leer, el operador debe retirar el fichero del "
            "aviso del volumen de instancia."
        )
    mark = parse_backup_mark(backup_directory.name)
    since = f" del {mark.isoformat()}" if mark is not None else ""
    return (
        f"Error ({type(exc).__name__}) al poner el aviso de frescura no probada. El aviso NO quedó puesto en "
        f"Administración: los borrados de cuentas posteriores a la copia{since} no se conocen. Repórtalo al Owner."
    )


def _journal_import_new_instance_summary(
    copy_instance_id: str, backup_directory: Path, result: JournalImportResult
) -> ChangeSummary:
    """Los hechos de la importacion automatica. Sin fecha si el nombre de la copia no es una marca canonica."""
    from melora.audit.entry import ChangeSummary, ImportedCheckpointState, InstanceId
    from melora.backup.database_dump import parse_backup_mark

    return ChangeSummary.journal_imported_new_instance(
        InstanceId(copy_instance_id),
        parse_backup_mark(backup_directory.name),
        result.lines_imported,
        result.last_generation,
        ImportedCheckpointState(result.checkpoint_state.value),
        freshness_proven=_freshness_proven(result),
    )


async def _record_journal_import_new_instance_audit(settings: Settings, summary: ChangeSummary) -> None:
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.audit.entry import AuditAction, AuditActor, AuditEntry, AuditOutcome
    from melora.audit.store import record

    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await record(
                connection,
                AuditEntry(
                    action=AuditAction.JOURNAL_IMPORTED_NEW_INSTANCE,
                    outcome=AuditOutcome.SUCCEEDED,
                    actor=AuditActor.system(),
                    change_summary=summary,
                ),
            )
    finally:
        await engine.dispose()


def _authenticated_copy_instance_id(
    backup_directory: Path, manifest: Any, supplied_keyring: Keyring | None = None
) -> str | None:
    """El `instance_id` de la copia autenticado con la clave maestra, o `None` tras imprimir el motivo.

    Con `supplied_keyring` (la clave aportada con --key-file) autentica con ella; sin él, con la del llavero.
    Solo lee: no genera la clave ni toca la base. Los mensajes nunca llevan bytes de clave ni la ruta del llavero.
    """
    from melora.backup.errors import BackupError
    from melora.backup.restore_plan import JOURNAL_EXPORT_MAX_BYTES, check_journal_export
    from melora.platform.config import load_keyring_settings
    from melora.platform.keyring import load_keyring_if_present
    from melora.platform.safe_read import NotARegularFileError, read_regular_file_capped
    from melora.platform.security_journal.journal_import import JournalImportError, authenticated_export_instance_id

    if supplied_keyring is not None:
        keyring = supplied_keyring
    else:
        try:
            keyring = load_keyring_if_present(load_keyring_settings())
        except ConfigurationError as exc:
            print(f"No se puede leer la clave maestra ({type(exc).__name__}); no se ha hecho nada.", file=sys.stderr)
            return None
        if keyring is None:
            print(
                "No hay clave maestra: la clave de la instancia de la copia tiene que estar en el llavero (o definida "
                "por variable) antes de restaurar, porque `api` no podría arrancar sin ella. No se ha hecho nada.",
                file=sys.stderr,
            )
            return None

    try:
        export_file = check_journal_export(backup_directory, manifest)
        raw_export = read_regular_file_capped(export_file, JOURNAL_EXPORT_MAX_BYTES)
        if raw_export is None or len(raw_export) > JOURNAL_EXPORT_MAX_BYTES:
            raise BackupError("la exportación del diario desapareció o supera el tope")
        lines = raw_export.decode("utf-8").splitlines()
        signed_instance_id = authenticated_export_instance_id(lines, manifest.journal_export, keyring)
    except (BackupError, JournalImportError, NotARegularFileError, OSError, UnicodeDecodeError) as exc:
        # Los textos de `JournalImportError` que alcanza esta ruta solo llevan numeros de linea, de generacion y de
        # version de clave, o descripciones de tipo y longitud; nunca bytes de clave ni rutas. Eso vale porque
        # `check_journal_export` ya exigio que `lines` y `last_generation` del manifiesto sean enteros: sin esa
        # comprobacion un manifiesto hostil colaria texto arbitrario en el mensaje. Los demas, solo el tipo.
        detail = f": {exc}" if isinstance(exc, JournalImportError) else ""
        print(
            "La exportación del diario de la copia no verifica con la clave maestra "
            f"{'aportada' if supplied_keyring is not None else 'de este llavero'} "
            f"({type(exc).__name__}{detail}); no se ha hecho nada.",
            file=sys.stderr,
        )
        return None
    if signed_instance_id != manifest.instance_id:
        print(
            "El instance_id del manifiesto no es el firmado en la exportación del diario: la copia no es íntegra. "
            "No se ha hecho nada.",
            file=sys.stderr,
        )
        return None
    return signed_instance_id


def _assess_restore_destination(
    settings: Settings, backup_directory: Path, copy_instance_id: str, supplied_keyring: Keyring | None = None
) -> NewInstanceAssessment:
    """Pregunta si el destino es una instancia nueva. Solo lee; un fallo aqui nunca aborta la restauracion.

    Con `supplied_keyring` usa esa clave y no lee el llavero del destino, que puede estar vacio o tener otra.
    """
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from pathlib import Path

    from melora.backup.new_instance_assessment import NewInstanceAssessment, assess_new_instance
    from melora.platform.config import (
        load_keyring_settings,
        security_journal_checkpoint_directory,
        security_journal_directory,
    )
    from melora.platform.keyring import load_keyring_if_present
    from melora.platform.security_journal.checkpoint import CHECKPOINT_FILE_NAME
    from melora.platform.security_journal.startup import read_mirror_state_if_present
    from melora.platform.security_journal.writer import journal_path

    async def read_state():
        engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
        try:
            return await read_mirror_state_if_present(engine)
        finally:
            await engine.dispose()

    try:
        keyring = supplied_keyring if supplied_keyring is not None else load_keyring_if_present(load_keyring_settings())
        journal_file = journal_path(security_journal_directory())
        checkpoint_file = security_journal_checkpoint_directory() / CHECKPOINT_FILE_NAME
        backup_root = Path(settings.backup_dir)
    except Exception as error:  # noqa: BLE001 - un fallo al preparar las entradas es «no se pudo comprobar»
        return NewInstanceAssessment(
            None, f"no se pudieron preparar las entradas de la comprobación ({type(error).__name__})"
        )
    return assess_new_instance(
        copy_directory=backup_directory,
        copy_instance_id=copy_instance_id,
        backup_root=backup_root,
        keyring=keyring,
        journal_file=journal_file,
        checkpoint_file=checkpoint_file,
        read_destination_state=lambda: asyncio.run(read_state()),
    )


@dataclass(frozen=True, slots=True)
class _ResurrectionCandidate:
    """Una cuenta de `app_user` cuyo digest coincide con un tombstone vigente del diario.

    El digest, el id y las generaciones se guardan para el efecto y NO se muestran nunca. `generations` son las de TODOS
    los `user_deleted` vigentes que casan: dejar uno vigente haria que el paso 4A volviera a contener y purgar la cuenta.
    """

    username: str
    digest_key_version: int
    subject_digest: bytes = field(repr=False)
    user_id: uuid.UUID = field(repr=False)
    generations: tuple[int, ...] = field(repr=False)


def _load_keyring_read_only(settings: Settings) -> Keyring:
    """Carga el llavero sin `verify_or_record_check_value`, que puede escribir en la base.

    No escribe en la base (la orden si escribe despues, en `_apply_resurrection`). Contrapartida: con una clave
    equivocada no hay error, solo ninguna coincidencia.
    """
    from melora.data.keyring_check import read_key_versions_in_use
    from melora.platform.config import load_keyring_settings
    from melora.platform.keyring import load_keyring

    return load_keyring(
        load_keyring_settings(),
        read_versions_in_use=lambda: asyncio.run(read_key_versions_in_use(settings.owner_database_url)),
    )


async def _read_resurrection_state(settings: Settings, keyring: Keyring) -> tuple[str, list[_ResurrectionCandidate]]:
    """`instance_id` de la base y cuentas que coinciden por digest con un tombstone vigente del diario. Solo lectura.

    Mismo emparejamiento que el paso 4 de la reconciliacion (`reconcile.contain_resurrected_identities`): el digest de
    cada `app_user.id` con cada version de clave presente en los registros, nunca `app_user.subject_digest`. Aquella
    funcion tambien contiene y revoca, asi que no se llama; esta solo lee.
    """
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.audit.tombstone import compute_subject_digest
    from melora.platform.config import security_journal_directory
    from melora.platform.security_journal.reconcile import read_effective_records
    from melora.platform.security_journal.startup import read_mirror_state
    from melora.platform.security_journal.writer import journal_path

    records = await asyncio.to_thread(read_effective_records, journal_path(security_journal_directory()), keyring)
    generations_by_digest: dict[tuple[int, bytes], list[int]] = {}
    for record in records:
        generations_by_digest.setdefault((record.digest_key_version, record.subject_digest), []).append(record.generation)
    versions = sorted({version for version, _ in generations_by_digest})

    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
    try:
        instance_id = (await read_mirror_state(engine)).instance_id
        async with engine.connect() as connection:
            users = (await connection.execute(text("SELECT id, username FROM app_user ORDER BY username"))).all()
            await connection.rollback()
    finally:
        await engine.dispose()

    candidates = []
    for user in users:
        for version in versions:
            digest = compute_subject_digest(keyring, user.id, key_version=version)
            generations = generations_by_digest.get((version, digest))
            if generations is not None:
                candidates.append(
                    _ResurrectionCandidate(str(user.username), version, digest, user.id, tuple(sorted(generations)))
                )
    return instance_id, candidates


def _group_by_account(candidates: list[_ResurrectionCandidate]) -> list[_ResurrectionCandidate]:
    """Una entrada por cuenta, con la union de generaciones de todas sus versiones de clave.

    Sin esto la misma cuenta sale dos veces con el mismo nombre en la lista y elegir solo una deja vigente el
    `user_deleted` de la otra: la orden diria «Hecho» y el paso 4A volveria a contener y purgar la cuenta.
    """
    by_account: dict[uuid.UUID, _ResurrectionCandidate] = {}
    for candidate in candidates:
        known = by_account.get(candidate.user_id)
        if known is None:
            by_account[candidate.user_id] = candidate
            continue
        by_account[candidate.user_id] = _ResurrectionCandidate(
            known.username,
            min(known.digest_key_version, candidate.digest_key_version),
            known.subject_digest,
            known.user_id,
            tuple(sorted(set(known.generations) | set(candidate.generations))),
        )
    return list(by_account.values())


def _typed_answer(prompt: str) -> str:
    """Lee una respuesta tecleada; una entrada cerrada (`EOFError`) cuenta como respuesta vacia, es decir, rechazo."""
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


_SELECT_ALL = "all"
_CONFIRM_ALL_PHRASE = "RESUCITAR TODAS"


def _parse_selection(answer: str, candidate_count: int) -> list[int] | None:
    """Indices (base 0) elegidos a partir de `all` o de numeros 1..N separados por comas; `None` si no es valido."""
    if answer.lower() == _SELECT_ALL:
        return list(range(candidate_count))
    try:
        numbers = {int(part) for part in answer.split(",")}
    except ValueError:
        return None
    if not numbers or not all(1 <= number <= candidate_count for number in numbers):
        return None
    return sorted(number - 1 for number in numbers)


def _restore_historical(settings: Settings, args: argparse.Namespace) -> int:
    """`melora restore-historical --ignore-tombstones` (M25 P9 S2a, ADR-0004 §8.6). Rol propietario, solo consola.

    Tras las confirmaciones (S2b): revoca sesiones, deja `disabled` a las cuentas elegidas (D-93, porque la
    reconciliacion no lo hara: el 4A solo desactiva las que siguen vigentes), anexa `tombstones_overridden` al diario
    y audita, y pide arrancar los servicios. NO reconcilia: eso lo hace `api` al arrancar, con la anulacion ya puesta.
    Salidas: 0 hecho; 1 fallo antes de anexar (repetible); 2 rechazada; 3 diario escrito y cuentas sin dejar. Se despacha DESPUES de `load_settings()`: necesita la base y el llavero de todos modos, asi
    que no tiene sentido correr con la configuracion rota (a diferencia de `lastfm dismiss-purge-notice`).

    Orden de las guardas (ninguna toca nada; las que rechazan salen 2 salvo donde se dice): bandera -> servicios
    parados -> terminal interactivo (D-404) -> `instance_id` tecleado -> seleccion -> segunda confirmacion si es
    `all` -> servicios parados DE NUEVO (las preguntas duran minutos).
    La de terminal va justo antes de la primera pregunta y no antes: asi a quien le falte un requisito se le dice
    ese, y no que le falta un TTY.
    Un fallo de lectura del estado (base, disco, diario, llavero) sale 1, y tambien un error al CONTAR conexiones
    (repetible); conexiones abiertas sale 2 (hay que parar los servicios antes).
    """
    from melora.platform.security_journal.reconcile import JournalReconciliationError

    if not args.ignore_tombstones:
        print(
            "Esta orden resucita cuentas eliminadas anulando sus tombstones. Sin --ignore-tombstones no se hace "
            "nada: repite la orden con la bandera si de verdad lo quieres.",
            file=sys.stderr,
        )
        return 2

    services_exit = _application_services_block(settings)
    if services_exit is not None:
        return services_exit

    try:
        keyring = _load_keyring_read_only(settings)
        instance_id, versioned_candidates = asyncio.run(_read_resurrection_state(settings, keyring))
        candidates = _group_by_account(versioned_candidates)
    except (SQLAlchemyError, OSError) as exc:
        print(f"Error de base de datos o de disco ({type(exc).__name__}) al leer el estado; no se ha hecho nada.", file=sys.stderr)
        return 1
    except (ConfigurationError, JournalReconciliationError) as exc:
        # Solo la clase: los mensajes de `ConfigurationError` del llavero no estan auditados y pueden nombrar rutas o valores.
        print(f"No se puede leer el estado ({type(exc).__name__}); no se ha hecho nada.", file=sys.stderr)
        return 1

    if not _require_interactive_terminal():
        return _EXIT_REFUSED

    print(
        "Se va a ANULAR el tombstone de cuentas eliminadas para resucitarlas. Vuelven desactivadas y sin sesiones, "
        "pero su auditoría conservará su IDENTIDAD REAL, no el seudónimo: es una consecuencia de privacidad que "
        "esta acción asume y no se puede deshacer.",
        file=sys.stderr,
    )
    if _typed_answer("Escriba el instance_id de esta instancia para confirmar: ") != instance_id:
        print("Confirmación distinta del instance_id; no se ha hecho nada.", file=sys.stderr)
        return 2

    if not candidates:
        print("Ninguna cuenta de la base coincide con un tombstone vigente; no se ha hecho nada.", file=sys.stderr)
        return 2
    for position, candidate in enumerate(candidates, start=1):
        print(f"  {position}. {candidate.username}")
    answer = _typed_answer(f"Cuentas a resucitar (números separados por comas, o `{_SELECT_ALL}`): ")
    selected = _parse_selection(answer, len(candidates))
    if selected is None:
        print("Selección no válida; no se ha hecho nada.", file=sys.stderr)
        return 2
    if answer.lower() == _SELECT_ALL and _typed_answer(
        f"Has elegido TODAS ({len(candidates)}). Escriba {_CONFIRM_ALL_PHRASE} para confirmar: "
    ) != _CONFIRM_ALL_PHRASE:
        print("Segunda confirmación distinta; no se ha hecho nada.", file=sys.stderr)
        return 2

    chosen = [candidates[index] for index in selected]
    accounts = {candidate.user_id for candidate in chosen}
    print(f"Se van a resucitar {len(accounts)} cuenta(s), desactivadas y sin sesiones:")
    for username in sorted({candidate.username for candidate in chosen}):
        print(f"  - {username}")

    # Las tres preguntas pueden haber tardado minutos: si `api` arrancó mientras tanto, la reconciliación podría
    # leer los vigentes antes de que el override exista y purgar la cuenta. Es la comprobación que sostiene la
    # premisa de `append_overridden_to_journal`; va justo antes de los efectos.
    services_exit = _application_services_block(settings)
    if services_exit is not None:
        return services_exit

    progress = _ResurrectionProgress()
    try:
        override_lines = asyncio.run(_apply_resurrection(settings, keyring, chosen, progress))
    except BaseException as exc:
        # BaseException: un Ctrl-C durante el anexo no interrumpe el hilo, que termina de escribir; sin esto la
        # orden saldria sin avisar con el tombstone anulado y la cuenta activa.
        # Solo la clase: el `DETAIL` de PostgreSQL no lo oculta `hide_parameters` y puede llevar datos (ver
        # `backup/reconciliation_run.py`). `from None` por lo mismo.
        reason = type(exc).__name__
        if progress.journal_written:
            print(
                f"Error ({reason}) DESPUÉS de anexar al diario: la anulación del tombstone ya está escrita, pero las "
                "cuentas NO han quedado desactivadas ni auditadas, y esta orden ya no las lista. NO arranques los "
                "servicios: desactiva esas cuentas a mano antes de que corra la reconciliación.",
                file=sys.stderr,
            )
            if not isinstance(exc, Exception):
                # SystemExit y no `raise`: el codigo de salida tiene que ser 3 («se toco algo, queda trabajo manual»)
                # y no 130; sigue desenrollando la pila, asi que los `finally` y `atexit` corren igual.
                raise SystemExit(3) from None
            return 3
        if not isinstance(exc, (SQLAlchemyError, OSError, DatabaseUnavailableError, JournalReconciliationError)):
            raise
        print(f"Error ({reason}) antes de anexar al diario; no se ha anulado ningún tombstone. Repite la orden.", file=sys.stderr)
        return 1

    print(
        f"Hecho: {len(accounts)} cuenta(s) resucitada(s), desactivada(s) y sin sesiones; {override_lines} línea(s) "
        "añadida(s) al diario (una por versión de clave, no una por cuenta). Su auditoría conservará la identidad "
        "real de esas cuentas, no un seudónimo.\n"
        "Arranca ahora los servicios (docker compose up -d api worker): la reconciliación corre al arrancar `api`, "
        "con la anulación ya puesta."
    )
    return 0


_EXIT_RETRYABLE = 1
_EXIT_REFUSED = 2


def _application_services_block(settings: Settings, after_restore: bool = False) -> int | None:
    """Imprime el motivo y devuelve el codigo de salida si hay que parar; `None` si se puede seguir.

    `2` si `api`/`worker` siguen conectados (hay que pararlos antes: repetir sin cambiar nada no sirve). `1` si no se
    pudo CONTAR las conexiones (la base puede volver: repetir si puede ayudar). En ambos casos no se ha tocado nada.
    Con `after_restore` la base ya esta restaurada: el texto no manda repetir ni dice «no se ha hecho nada».
    """
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.backup.restore_guard import application_role_names, count_application_connections

    async def count_connections() -> int:
        engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
        try:
            return await count_application_connections(engine, settings)
        finally:
            await engine.dispose()

    try:
        connections = asyncio.run(count_connections())
    except (SQLAlchemyError, OSError) as exc:
        # Tras restaurar, el llamante dice que se hizo (o no) con el diario; aqui no se repite.
        outcome = "." if after_restore else "; no se ha hecho nada."
        print(f"Error de base de datos ({type(exc).__name__}) al comprobar las conexiones{outcome}", file=sys.stderr)
        return _EXIT_RETRYABLE
    if not connections:
        return None
    what_to_do = (
        "Páralos (docker compose stop api worker) y después importa el diario con la orden indicada."
        if after_restore
        else "Páralos (docker compose stop api worker) y repite; no se ha hecho nada."
    )
    print(
        f"Hay {connections} conexión(es) abierta(s) de {', '.join(application_role_names(settings))}: "
        f"`api` o `worker` siguen en marcha. {what_to_do}",
        file=sys.stderr,
    )
    return _EXIT_REFUSED


_DATABASE_NOT_RESTORED_PHRASE = "LA BASE NO SE HA RESTAURADO"
# Sin tilde a proposito: se teclea. Es la inversa exacta de la anterior y las dos no pueden convivir.
_DATABASE_WAS_RESTORED_PHRASE = "LA BASE SI SE HA RESTAURADO"

_JOURNAL_REBUILD_RESTORED_EXPLANATION = (
    "Se va a RECONSTRUIR el diario de seguridad desde su espejo en la base, y declaras que la base SÍ se restauró "
    "desde una copia. El espejo restaurado NO tiene los borrados posteriores a la copia: son INCOGNOSCIBLES, el "
    "diario reconstruido no los contendrá y esas cuentas RESUCITARÁN con su identidad real en la auditoría; el "
    "administrador podrá volver a eliminarlas a mano. No hay forma de recuperarlos desde esta orden."
)

_CHECKPOINT_MISMATCH_CAUSES = (
    "Hay DOS causas posibles y esta orden no puede distinguirlas: (1) el espejo de la base se manipuló, o (2) un "
    "vaciado del diario se interrumpió entre escribir una línea y marcarla (la reconstrucción sólo toma filas ya "
    "marcadas, así que un corte de luz o un reinicio ahí deja el punto de control una generación por delante). "
    "No asumas una manipulación sin descartar antes un corte. No se ha escrito nada: el diario sigue sin existir."
)


_RESTORED_DATABASE_REFUSAL = (
    "No se ha hecho nada. La base da señales de ser una restauración, y reconstruir el diario desde un espejo "
    "restaurado borraría del diario los borrados posteriores a la copia, dejando esas cuentas sin prueba de su "
    "eliminación. Hay dos salidas. (1) Si conservas la exportación del diario "
    "que viajó en la copia, impórtala con `melora journal import-from-backup <directorio de la copia>`; si el punto "
    "de control firmado va por delante de la exportación, añade `--accept-journal-loss`, que reconoce que la "
    "exportación es auténtica y completa solo hasta su copia, que los borrados posteriores a ella no se pueden "
    "conocer y que esas cuentas resucitarán (con su identidad real en la auditoría; el administrador puede volver "
    "a eliminarlas a mano). Si existe una exportación más nueva, búscala antes de aceptar esa pérdida. "
    "(2) Reconocer explícitamente que la base SÍ se restauró, que esos borrados son incognoscibles y que esas "
    "cuentas resucitarán, y reconstruir desde el espejo restaurado: "
    "`melora journal rebuild-from-db --database-was-restored` (con los servicios parados; enseña cuántos registros "
    "se pierden como mínimo antes de pedir la declaración). "
    "Repetir esta orden tal cual no la fuerza: sin esa bandera no hay ninguna opción que salte esta guarda."
)


def _restore_marker_blocks_rebuild(instance_directory: Path, *, database_was_restored: bool = False) -> bool:
    """`True` (y mensaje) si el marcador `restore-pending` bloquea. Falla cerrada, igual que
    `restore_gate._read_marker`: `path_presence` (lstat) cuenta un enlace colgante, `Path.exists` no.

    Marcador PRESENTE: bloquea solo sin la bandera; con ella significa «la base se restauro», que es lo que se
    declara. Presencia INDETERMINABLE: bloquea SIEMPRE, tambien con la bandera. No significa «la base se restauro»
    sino «el volumen esta roto» (`RestoreSignal.S1_MARKER_UNVERIFIABLE`): declarar una restauracion no arregla un
    permiso o un montaje, y dejarla pasar convertiria un fallo cerrado en uno abierto."""
    from melora.backup.restore_plan import RESTORE_MARKER_NAME
    from melora.platform.safe_read import path_presence

    presence = path_presence(instance_directory / RESTORE_MARKER_NAME)
    if presence is False:
        return False
    if presence is None:
        message = (
            "No se puede comprobar si existe el marcador `restore-pending`: esto NO es una restauración, es un "
            "problema del volumen de instancia (montaje o permisos). Arréglalo y repite la orden; declarar una "
            "restauración no lo soluciona y por eso esta guarda no se salta con `--database-was-restored`. No se ha "
            "hecho nada."
            if database_was_restored
            else "No se puede comprobar si existe el marcador `restore-pending`; se trata como una restauración "
            f"pendiente. {_RESTORED_DATABASE_REFUSAL}"
        )
    elif database_was_restored:
        return False
    else:
        message = f"Existe el marcador `restore-pending`: hay una restauración pendiente. {_RESTORED_DATABASE_REFUSAL}"
    print(message, file=sys.stderr)
    return True


async def _read_reconciliation_state(settings: Settings) -> str:
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.backup.restore_gate import READ_RECONCILIATION_STATE_SQL

    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
    try:
        async with engine.connect() as connection:
            return str((await connection.execute(READ_RECONCILIATION_STATE_SQL)).scalar_one())
    finally:
        await engine.dispose()


def _journal_written_without_audit_message(reason: str, extra: str = "") -> str:
    """Aviso de «el fichero ya esta completo pero no hay apunte de auditoria»: lo comparten las dos ordenes y los
    dos caminos (un `OSError` tras el `fsync` y una interrupcion). `extra` lo anade una orden con datos propios."""
    message = (
        f"Error ({reason}) DESPUÉS de escribir el diario: el fichero ya está completo en disco pero "
        "no hay apunte de auditoría. NO repitas la orden (el fichero ya existe) y NO arranques los servicios sin "
        "dejar constancia."
    )
    return message + extra


def _journal_import_loss_leftover(
    records_lost: int, *, superseded_by: str = "la exportación", checkpoint_reseeded: bool | None = None
) -> str:
    """Lo que le queda al operador de la pérdida aceptada cuando la orden sale 3: el punto de control quedó
    apartado y N no consta en la auditoría. Vacío si no se perdió nada (no se apartó ningún punto de control); si no,
    empieza por un espacio para pegarse al aviso que ya había. `superseded_by` nombra lo que superó al punto de
    control (la exportación al importar, lo reconstruido al reconstruir). `checkpoint_reseeded` es `None` si aún no
    se sabe (la orden no llegó a devolver resultado) y `True`/`False` si ya se midió."""
    if not records_lost:
        return ""
    if checkpoint_reseeded is None:
        reseed = "y puede no haberse resembrado: hasta el vaciado siguiente las copias de seguridad no se admitirán. "
    elif checkpoint_reseeded:
        reseed = "y se resembró uno nuevo desde la cola del diario. "
    else:
        reseed = "y NO se pudo resembrar: hasta el vaciado siguiente las copias de seguridad no se admitirán. "
    return (
        f" Además, el punto de control quedó APARTADO (superado por {superseded_by}) {reseed}"
        f"Se perdieron al menos {records_lost} registro(s) y ese número NO queda auditado: anótalo."
    )


_CONTRADICTING_CHECKPOINT_REMEDY = (
    "ATENCIÓN: el diario está escrito y entero, pero la resiembra falló y en el directorio del punto de control quedó "
    "un punto de control PRESENTE que contradice al diario: el arranque SE NEGARÁ y repetir la orden no ayuda (el "
    "diario ya existe). Trabajo manual: retira ese fichero del directorio del punto de control (renómbralo o muévelo "
    "fuera, no lo borres); el arranque dejará de negarse y el vaciado siguiente repondrá uno nuevo. NO arranques los "
    "servicios hasta hacerlo."
)


def _journal_has_content(journal_file: Path) -> bool:
    """Si el diario tiene contenido. Se usa tras una interrupcion o un fallo, nunca como comprobacion general: solo
    es fiable si el diario no tenia contenido antes de empezar (la orden lo comprobo o lo aparto) y depende de que la
    primitiva (`writer._write_new_journal`) trunque a 0 antes de relanzar cualquier fallo anterior al `fsync` (y ademas
    lo borra), asi que un fichero con contenido solo puede ser uno ya sincronizado."""
    try:
        return journal_file.stat().st_size > 0
    except OSError:
        return False


def _exit_if_interrupted_after_journal_written(exc: BaseException, journal_file: Path, extra: str = "") -> None:
    """Para el `except BaseException` de la escritura. Un Ctrl-C (o `SystemExit`...) tras el `fsync` no pasa por
    `JournalWrittenButNotClosed`, que solo envuelve `OSError`: sin esto la orden saldria 130 con el diario completo y
    sin ningun aviso. Si el diario NO esta escrito (o es una `Exception` que ya trataban los demas `except`) no
    hace nada y el llamante relanza: un aviso de «ya escrito» falso tambien es un defecto.

    `SystemExit(3)` y no `raise`, como en `restore-historical`: el codigo tiene que ser 3 («se toco algo, queda
    trabajo manual») y no 130; sigue desenrollando la pila, asi que los `finally` y `atexit` corren igual."""
    if isinstance(exc, Exception) or not _journal_has_content(journal_file):
        return
    print(_journal_written_without_audit_message(type(exc).__name__, extra), file=sys.stderr)
    raise SystemExit(3) from None


def _journal_rebuild_loss_floor_notice(records_lost: int) -> str:
    """N es el suelo que mide el motor y la consola solo lo transporta. Cuenta registros del diario de CUALQUIER
    clase, no cuentas de usuario: decir «N cuentas» seria falso."""
    if not records_lost:
        return (
            "PÉRDIDA: no hay punto de control por delante del espejo, así que el suelo medido es 0. Eso NO prueba que "
            "no se perdiera nada: un punto de control ausente, inverificable o por detrás no puede delatar la pérdida."
        )
    return (
        f"PÉRDIDA: el punto de control firmado atestigua una generación posterior a la última del espejo: faltan AL "
        f"MENOS {records_lost} registro(s) del diario. Es un SUELO y cuenta registros de cualquier clase, no cuentas "
        "de usuario. Esos registros, y los borrados posteriores al volcado, son INCOGNOSCIBLES. El punto de control "
        "quedará apartado (renombrado, no borrado) y se resembrará acto seguido con la cola reconstruida; sólo si esa "
        "resiembra fallase quedaría ausente hasta el vaciado siguiente, y se avisaría."
    )


def _confirm_restored_database(instance_id: str, records_lost: int) -> bool:
    """Las dos preguntas de la declaracion INVERSA, tras ensenar N y el aviso de sesiones. `False` rechaza (sale 2).
    Teclear la declaracion de que la base NO se restauro aqui es un error del operador y se dice, no se elige una."""
    print(_JOURNAL_REBUILD_RESTORED_EXPLANATION, file=sys.stderr)
    print(_journal_rebuild_loss_floor_notice(records_lost), file=sys.stderr)
    print(_JOURNAL_IMPORT_SESSIONS_NOTICE, file=sys.stderr)
    if _typed_answer("Escriba el instance_id de esta instancia para confirmar: ") != instance_id:
        print("Confirmación distinta del instance_id; no se ha hecho nada.", file=sys.stderr)
        return False
    declaration = _typed_answer(f"Escriba {_DATABASE_WAS_RESTORED_PHRASE} para declarar que la base SÍ se restauró: ")
    if declaration == _DATABASE_NOT_RESTORED_PHRASE:
        print(
            "Has afirmado a la vez que la base se restauró (--database-was-restored) y que NO: son declaraciones "
            "contrarias y no se elige una por ti. No se ha hecho nada; repite la orden sin la bandera o con ella y "
            "la declaración correcta.",
            file=sys.stderr,
        )
        return False
    if declaration != _DATABASE_WAS_RESTORED_PHRASE:
        print("Declaración distinta; no se ha hecho nada.", file=sys.stderr)
        return False
    return True


def _journal_rebuild_from_db(settings: Settings, database_was_restored: bool = False) -> int:
    """`melora journal rebuild-from-db [--database-was-restored]` (M25 P9 S4, ADR-0004 §8.7, D-403/D-404). Rol
    propietario, solo consola.

    Reconstruye el diario de seguridad perdido desde su espejo en la base. Se despacha DESPUES de `load_settings()`.
    Orden de las guardas (ninguna toca nada; las que rechazan salen 2 salvo donde se dice): servicios parados ->
    marcador `restore-pending` (presente o indeterminable) -> estado de reconciliacion en la base (pendiente/en
    curso/fallida) -> terminal interactivo (D-404) -> `instance_id` tecleado -> declaracion tecleada de que la base
    NO se restauro -> servicios parados DE NUEVO (las preguntas duran minutos). La de terminal va justo antes de la
    primera pregunta y no antes: asi a quien le falte un requisito se le dice ese, y no que le falta un TTY. Las dos senales de restauracion van ANTES de cualquier pregunta: la declaracion tecleada sola
    deja que un operador equivocado destruya la prueba que usa la compuerta (S2 compara espejo con diario y la
    reconstruccion iguala justo esos dos numeros). Sin falsos positivos: si el volumen se perdio de verdad el
    marcador tampoco esta, y sin restauracion pendiente la base no dice lo contrario; el marcador se pierde con el
    volumen, el estado de la base sobrevive. Un estado pendiente/en curso/fallido tampoco es un falso positivo: o lo
    dejo la compuerta al dispararse (por el marcador, S2 o una reconciliacion sin terminar, porque la reconciliacion
    solo corre desde el arranque de `api` con la compuerta disparada), o lo dejo un intento previo de ESTA orden o de
    su hermana (`leave_restore_pending`; la hermana NO lleva bandera: ahi la base restaurada es la premisa de la
    orden). Las dos procedencias significan lo mismo para esta guarda:
    la base se restauro. Antes de P9 la primera era la unica, y decirlo asi caduco el dia en que estas dos ordenes
    empezaron a escribir ese estado ellas mismas.

    Con `--database-was-restored` (la otra mitad de D-403) el operador declara lo INVERSO: que la base SI se
    restauro y que los borrados posteriores al volcado son incognoscibles. Esa declaracion no convive con la de
    arriba (teclear la vieja ante la nueva se rechaza, no se elige una) y a la vieja no se le pide. El marcador
    `restore-pending` PRESENTE y el estado de reconciliacion sin cerrar NO bloquean con la bandera: solo significan
    «la base se restauro», que es justo lo que se declara. Que una reconciliacion VIVA no corra en paralelo no lo
    garantiza ninguna de esas guardas sino `_application_services_block` (servicios parados, comprobado dos veces),
    que sigue en pie en los dos caminos; con los servicios parados un estado «en curso» son restos de una ejecucion
    cortada. SI siguen bloqueando, con la bandera: un marcador de presencia INDETERMINABLE (significa «el volumen
    esta roto», no «se restauro»: declarar no arregla un permiso), los servicios en marcha, el diario que ya existe,
    la ausencia de terminal y el instance_id. N se mide
    ANTES de la primera pregunta con la entrada de solo validar y la consola solo lo transporta.
    Salidas: 0 hecho; 1 fallo antes de escribir el diario (repetible; tambien no poder contar las conexiones);
    2 rechazada sin tocar nada y sin que repetir ayude (incluidos el diario que ya existe, los rechazos del motor y
    no poder dejar la restauracion pendiente, que exige reparar la fila unica antes de repetir);
    3 queda trabajo manual: diario ya escrito (fallo al cerrar tras el `fsync`, o al auditar) pero sin apunte de
    auditoria, o punto de control apartado que no se pudo devolver (`JournalRebuildRestoreFailed`).
    """
    from melora.backup.restore_gate import PENDING_RECONCILIATION_STATES
    from melora.platform.config import security_journal_directory
    from melora.platform.security_journal.rebuild import (
        JournalCheckpointMismatch,
        JournalRebuildError,
        JournalRebuildRestoreFailed,
        require_journal_is_lost,
    )
    from melora.platform.security_journal.reconcile import JournalReconciliationError
    from melora.platform.security_journal.restore_pending import RestoreStateNotLeftPending
    from melora.platform.security_journal.writer import JournalWrittenButNotClosed, journal_path

    services_exit = _application_services_block(settings)
    if services_exit is not None:
        return services_exit

    if _restore_marker_blocks_rebuild(security_journal_directory(), database_was_restored=database_was_restored):
        return 2

    # Doble comprobacion, como la de los servicios: esta evita pedir dos confirmaciones para que luego se niegue; la
    # del motor (bajo el cerrojo) sigue siendo la autoritativa y cubre que el fichero aparezca entre una y otra.
    try:
        require_journal_is_lost(journal_path(security_journal_directory()))
    except JournalRebuildError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    try:
        keyring = _load_keyring_read_only(settings)
        instance_id = asyncio.run(_read_mirror_instance_id(settings))
        reconciliation_state = None if database_was_restored else asyncio.run(_read_reconciliation_state(settings))
    except (SQLAlchemyError, OSError) as exc:
        print(f"Error de base de datos o de disco ({type(exc).__name__}) al leer el estado; no se ha hecho nada.", file=sys.stderr)
        return 1
    except (ConfigurationError, JournalReconciliationError) as exc:
        print(f"No se puede leer el estado ({type(exc).__name__}); no se ha hecho nada.", file=sys.stderr)
        return 1

    if reconciliation_state in PENDING_RECONCILIATION_STATES:
        print(
            f"La base tiene una reconciliación de restauración sin terminar (estado «{reconciliation_state}»): la "
            f"base SÍ procede de una restauración. {_RESTORED_DATABASE_REFUSAL}",
            file=sys.stderr,
        )
        return 2

    records_lost = 0
    if database_was_restored:
        # Solo valida, sin efectos, y ANTES de la primera pregunta: el operador ve N antes de declarar nada.
        try:
            records_lost = asyncio.run(_validate_journal_rebuild(settings, keyring)).records_lost
        except JournalCheckpointMismatch as exc:
            print(f"{exc} {_CHECKPOINT_MISMATCH_CAUSES}", file=sys.stderr)
            return 2
        except JournalRebuildError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        except (SQLAlchemyError, OSError, DatabaseUnavailableError) as exc:
            print(f"Error ({type(exc).__name__}) al validar la reconstrucción; no se ha hecho nada.", file=sys.stderr)
            return 1

    if not _require_interactive_terminal():
        return _EXIT_REFUSED

    if database_was_restored:
        if not _confirm_restored_database(instance_id, records_lost):
            return 2
    else:
        print(
            "Se va a RECONSTRUIR el diario de seguridad desde su espejo en la base. Esto sólo es correcto si la base de "
            "datos NO se ha restaurado desde una copia de seguridad: si SÍ se restauró, el espejo restaurado no tiene los "
            "borrados posteriores a la copia, y reconstruir el diario desde él RESUCITARÍA a las cuentas borradas después "
            "de esa copia. Esa declaración no es una formalidad: es la premisa de la que depende que el resultado sea "
            "correcto, y sólo tú puedes afirmarla.",
            file=sys.stderr,
        )
        if _typed_answer("Escriba el instance_id de esta instancia para confirmar: ") != instance_id:
            print("Confirmación distinta del instance_id; no se ha hecho nada.", file=sys.stderr)
            return 2
        if _typed_answer(
            f"Escriba {_DATABASE_NOT_RESTORED_PHRASE} para declarar que la base no se restauró: "
        ) != _DATABASE_NOT_RESTORED_PHRASE:
            print("Declaración distinta; no se ha hecho nada.", file=sys.stderr)
            return 2

    services_exit = _application_services_block(settings)
    if services_exit is not None:
        return services_exit

    loss_leftover = _journal_import_loss_leftover(records_lost, superseded_by="lo reconstruido")
    # La nota de «quedó pendiente» se MIDE, con `_restore_pending_note`, y DESPUES del fallo: calcularla aqui la
    # convertiria en una inferencia, y la inferencia es falsa porque `_read_mirror` corre ANTES de
    # `leave_restore_pending`, asi que un fallo suyo sale por aqui con el estado todavia en reposo.
    #
    # La llevan los caminos que afirmarian «nada tocado» si no la llevaran: las dos salidas 2 del motor, la salida 1
    # y el punto de control apartado sin devolver. NO la llevan los caminos en que el diario YA esta escrito
    # (`JournalWrittenButNotClosed` y el `BaseException` posterior al `fsync`): ahi el mensaje habla de trabajo
    # manual, no de «nada tocado», asi que no hay nada que corregir y la nota solo restaria claridad.
    try:
        result = asyncio.run(_run_journal_rebuild(settings, keyring, database_was_restored=database_was_restored))
    except RestoreStateNotLeftPending:
        # NO es un `JournalRebuildError` ni un `OSError`: sin este `except` caeria al `except BaseException` de abajo y
        # saldria como traza. Corre ANTES de escribir el diario, asi que no se ha tocado nada; 2 y no 1 porque repetir
        # tal cual no ayuda: hay que reparar la fila unica primero.
        print(_RESTORE_STATE_NOT_LEFT_MESSAGE, file=sys.stderr)
        return _EXIT_REFUSED
    except JournalRebuildRestoreFailed as exc:
        # Subclase de `JournalRebuildError`: va ANTES. Aqui SI se toco algo (punto de control apartado sin devolver),
        # pero el diario NO se escribio y el operador va a repetir: por eso lleva la nota del estado, igual que las
        # salidas 2 y 1.
        _print_refusal_with_pending_note(str(exc), settings, database_was_restored=database_was_restored)
        return 3
    except JournalCheckpointMismatch as exc:
        _print_refusal_with_pending_note(
            f"{exc} {_CHECKPOINT_MISMATCH_CAUSES}", settings, database_was_restored=database_was_restored
        )
        return 2
    except JournalRebuildError as exc:
        _print_refusal_with_pending_note(str(exc), settings, database_was_restored=database_was_restored)
        return 2
    except JournalWrittenButNotClosed as exc:
        # El `fsync` fue bien: el fichero esta entero en disco. Repetir daria «ya existe» y no hay apunte de auditoria.
        print(_journal_written_without_audit_message(type(exc).__name__, loss_leftover), file=sys.stderr)
        return 3
    except (SQLAlchemyError, OSError, DatabaseUnavailableError) as exc:
        _print_refusal_with_pending_note(
            f"Error ({type(exc).__name__}) al reconstruir; el diario no queda escrito. Repite la orden.",
            settings,
            database_was_restored=database_was_restored,
        )
        return 1
    except BaseException as exc:
        # Ctrl-C posterior al `fsync` (p. ej. al soltar el cerrojo): el diario esta entero y no hay auditoria.
        _exit_if_interrupted_after_journal_written(exc, journal_path(security_journal_directory()), loss_leftover)
        raise

    try:
        asyncio.run(_record_journal_rebuild_audit(settings, result, database_was_restored=database_was_restored))
    except BaseException as exc:
        # BaseException: el diario ya esta escrito, asi que un Ctrl-C mientras espera el INSERT dejaria 130 sin aviso.
        # Solo la clase: el `DETAIL` de PostgreSQL puede llevar datos.
        print(
            f"Error ({type(exc).__name__}) al auditar DESPUÉS de reconstruir: el diario ya está escrito "
            f"({result.lines_rebuilt} línea(s), hasta la generación {result.last_generation}) pero no hay apunte de "
            "auditoría. NO repitas la orden (el fichero ya existe) y NO arranques los servicios sin dejar constancia."
            + _journal_import_loss_leftover(
                result.records_lost, superseded_by="lo reconstruido", checkpoint_reseeded=result.checkpoint_reseeded
            ),
            file=sys.stderr,
        )
        if result.checkpoint_left_contradicting:
            print(_CONTRADICTING_CHECKPOINT_REMEDY, file=sys.stderr)
        if not isinstance(exc, Exception):
            raise SystemExit(3) from None
        return 3

    print(
        f"Hecho: {result.lines_rebuilt} línea(s) reconstruida(s), hasta la generación {result.last_generation}.\n"
        f"{_describe_checkpoint(result)}"
    )
    if database_was_restored:
        lost = (
            f"Se perdieron al menos {result.records_lost} registro(s) del diario (suelo; de cualquier clase, no "
            "cuentas de usuario); la declaración y ese número constan en la auditoría."
            if result.records_lost
            else "El suelo de registros perdidos medido es 0, lo que NO prueba que no se perdiera nada; la declaración "
            "consta en la auditoría."
        )
        print(f"Declaraste que la base SÍ se restauró: los borrados posteriores al volcado son incognoscibles. {lost}")
        print(
            "La restauración ha quedado marcada como pendiente: al arrancar `api` la reconciliación revocará TODAS las "
            "sesiones y refrescos, incluidos los de las cuentas resucitadas."
        )
    if result.checkpoint_left_contradicting:
        print(_CONTRADICTING_CHECKPOINT_REMEDY, file=sys.stderr)
        return 3
    print("Arranca ahora los servicios (docker compose up -d api worker).")
    return 0


# El estado de restauracion se deja pendiente ANTES de escribir el diario, asi que un fallo ahi no deja nada escrito y
# NO hay remedio manual que ofrecer: se repara la fila y se repite. Aqui vivia `_restore_state_not_left_message`, que
# ofrecia «revoca a mano todas las sesiones y refrescos» -- una instruccion INCOMPLETA, porque la reconciliacion hace
# cuatro cosas mas: pasa a `disabled` las identidades resucitadas y revoca invitaciones pendientes y vales de
# restablecimiento de credenciales. Quien la siguiera al pie de la letra se quedaba con cuentas resucitadas HABILITADAS
# y vales del volcado vivos. Una instruccion incompleta en un camino de recuperacion es peor que ninguna, porque se
# sigue con confianza. Si alguna vez hace falta un remedio manual aqui, tiene que enumerar los CUATRO efectos.
_RESTORE_STATE_NOT_LEFT_MESSAGE = (
    "No se ha escrito nada: el diario sigue sin existir. No se pudo dejar la restauración marcada como pendiente, y "
    "sin esa marca la compuerta abriría sin reconciliar y las sesiones y refrescos de las cuentas que esta orden "
    "resucita SOBREVIVIRÍAN. La fila única de `restore_reconciliation` falta o no se pudo mover: puede que el volcado "
    "del operador no la trajera. Repónla con el rol propietario "
    "(`INSERT INTO restore_reconciliation (id, state) VALUES (1, 'pending')`) y repite la orden. Repetirla tal cual, "
    "sin reparar la fila, no ayuda."
)

# Se añade a las salidas 1 y 2 de las órdenes que escriben el diario cuando la base se declaró restaurada. Estas
# órdenes dejan `restore_reconciliation.state='pending'` ANTES de escribir el diario y después aún pueden fallar, así
# que el mensaje del motor («no se escribe nada») dejaba al operador creyendo que la orden no hizo nada, cuando la
# compuerta SÍ quedó cerrada. NO se sube el código de 2 a 3 por esto: no queda trabajo manual, el estado `pending` es
# el correcto y deseado y repetir la orden sigue siendo lo que toca. Lo que se corrige es lo que se DICE, no el código.
# No se añade a `RestoreStateNotLeftPending`: ahí el `pending` NO quedó puesto y su mensaje ya lo explica.
#
# **Y nunca se añade por inferencia, siempre midiendo** (`_restore_pending_note`). La primera versión la ponía con
# sólo mirar la bandera, sobre la premisa de que todas las excepciones de ese bloque ocurren DESPUÉS de dejar el
# estado pendiente. Esa premisa es FALSA: `_read_mirror` y `_read_export_and_mirror` corren **antes**, así que un
# fallo de base o de disco llega al mismo `except` con el estado todavía en reposo y la nota habría afirmado algo
# falso. En un camino de recuperación una afirmación falsa se cree, y el operador no tiene otra forma de
# comprobarlo. Hay tres resultados y ninguno se afirma de más: «quedó pendiente» lleva esta nota, «no se pudo
# comprobar» lleva la suya, y «sigue en reposo» NO lleva nota — porque ahí el mensaje del motor («no se escribe
# nada») ya es exacto por sí solo y añadir texto sólo restaría claridad.
# Sin espacio inicial: estas notas se imprimen en su PROPIA línea, nunca concatenadas (ver
# `_print_refusal_with_pending_note`, donde el orden de impresión es la protección).
_RESTORE_LEFT_PENDING_NOTE = (
    "La restauración ha quedado marcada como pendiente: al arrancar `api` la reconciliación correrá y revocará TODAS "
    "las sesiones y refrescos. Repetir la orden sigue siendo lo que toca."
)

_RESTORE_PENDING_UNKNOWN_NOTE = (
    "NO se ha podido comprobar si la restauración quedó marcada como pendiente. Antes de arrancar los servicios, "
    "compruébalo: si quedó en reposo, la compuerta abriría sin reconciliar y las sesiones y refrescos de las cuentas "
    "que esta orden resucita sobrevivirían."
)


def _print_refusal_with_pending_note(message: str, settings: Settings, *, database_was_restored: bool) -> None:
    """Imprime PRIMERO el mensaje del rechazo y DESPUES la nota, nunca al reves.

    El orden **es** la proteccion. La nota lee la base, y una interrupcion durante esa lectura se propaga a proposito
    (no se traga un Ctrl-C). Si se construyera el texto completo antes de imprimir, esa interrupcion se llevaria por
    delante el mensaje del rechazo: el operador no veria NADA y el codigo de salida tampoco se respetaria, en un
    camino de recuperacion. Asi, lo peor que se pierde es la nota.
    """
    print(message, file=sys.stderr)
    note = _restore_pending_note(settings, database_was_restored=database_was_restored)
    if note:
        print(note, file=sys.stderr)


def _restore_pending_note(settings: Settings, *, database_was_restored: bool) -> str:
    """La nota de «quedó pendiente», **medida** y no inferida. Para los caminos de error, tras un fallo ya capturado.

    Nació de un defecto mío: afirmé como medido que todas las excepciones de este bloque ocurren DESPUES de
    `leave_restore_pending`, y es falso. `_read_mirror` corre **antes** (`rebuild.py`), asi que un fallo de base o de
    disco ahi sale por el camino de la salida 1 con el estado todavia en reposo. Una nota inferida mentiria justo en
    el caso que el operador no puede comprobar de otra forma, y en un camino de recuperacion una afirmacion falsa se
    cree. Asi que se LEE el estado.

    Cualquiera de los estados que cierran la compuerta vale: da igual si lo dejo esta orden o la compuerta al
    dispararse, porque lo que la nota promete --que la reconciliacion correra y revocara-- es cierto en los dos
    casos. Se pregunta a `PENDING_RECONCILIATION_STATES` y **no** se escribe `!= "idle"`: eso era una tercera
    codificacion del mismo conjunto, y habria afirmado en falso el dia que se anadiera un quinto estado al `CHECK`.

    Se traga `Exception` a proposito y devuelve la nota de «no se ha podido comprobar»: el fallo original ya esta
    capturado y no se debe enmascarar con uno nuevo. Una interrupcion SI se propaga. Y el coste de leer aqui es
    aceptable porque es una orden de consola sobre una instancia parada, pero conviene saberlo: en el camino de la
    salida 1 la base puede ser justo lo que acaba de fallar, y entonces esta lectura falla tambien y se dice.
    """
    from melora.backup.restore_gate import PENDING_RECONCILIATION_STATES

    if not database_was_restored:
        return ""
    try:
        state = asyncio.run(_read_reconciliation_state(settings))
    except Exception:  # noqa: BLE001 - cualquier fallo significa «no lo se», y no se afirma nada
        return _RESTORE_PENDING_UNKNOWN_NOTE
    return _RESTORE_LEFT_PENDING_NOTE if state in PENDING_RECONCILIATION_STATES else ""


def _describe_checkpoint(result: JournalRebuildResult) -> str:
    from melora.platform.security_journal.checkpoint import CheckpointState

    if result.checkpoint_set_aside:
        # Antes que la generacion: aqui es la del punto de control SUPERADO, por delante del diario, y ya no avala nada.
        return (
            f"Punto de control: SUPERADO y APARTADO (atestiguaba la generación {result.checkpoint_generation}, "
            f"posterior a la {result.last_generation} reconstruida) y ya no avala nada; "
            + (
                "se resembró uno nuevo desde la cola reconstruida, así que no prueba frescura. "
                if result.checkpoint_reseeded
                else "NO se pudo resembrar uno nuevo y hay un punto de control PRESENTE que contradice al diario "
                "(el arranque se negará). "
                if result.checkpoint_left_contradicting
                else "NO se pudo resembrar uno nuevo: el punto de control queda AUSENTE y lo repondrá el vaciado "
                "siguiente (el arranque no se negará). "
            )
            + f"Faltan al menos {result.records_lost} registro(s) (suelo, de cualquier clase)."
        )
    # Decide solo la generacion atestiguada: «prueba completa» no se puede anunciar sin una.
    attested = result.checkpoint_generation
    if attested is not None:
        if attested < result.last_generation:
            unattested = result.last_generation - attested
            return (
                f"Punto de control: PARCIAL. Avala hasta la generación {attested} y coincide, pero las "
                f"{unattested} línea(s) por encima (generaciones {attested + 1} a {result.last_generation}) NO están "
                "atestiguadas por nadie. Que el punto de control vaya por detrás es legítimo (volumen de solo lectura "
                "o un fallo de escritura tragado), pero la prueba es de prefijo, no completa."
            )
        return "Punto de control: VERIFICADO en la cola, coincide con lo reconstruido: la prueba es completa."
    if result.checkpoint_state is CheckpointState.ABSENT:
        return "Punto de control: AUSENTE (no existe), así que el diario se ha reconstruido SIN contraste."
    return (
        "Punto de control: INVERIFICABLE (existe pero no se pudo comprobar con este llavero o esta instancia), "
        "así que el diario se ha reconstruido SIN contraste."
    )


async def _read_mirror_instance_id(settings: Settings) -> str:
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.platform.security_journal.startup import read_mirror_state

    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
    try:
        return (await read_mirror_state(engine)).instance_id
    finally:
        await engine.dispose()


async def _validate_journal_rebuild(settings: Settings, keyring: Keyring) -> JournalRebuildValidation:
    """Solo valida, sin efectos. Siempre con `database_was_restored=True`: es la unica situacion en la que se
    necesita N, y con `False` un punto de control por delante rechazaria y no se podria ensenar."""
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.platform.config import security_journal_directory
    from melora.platform.security_journal.rebuild import validate_journal_rebuild_from_mirror
    from melora.platform.security_journal.startup import default_checkpoint_file
    from melora.platform.security_journal.writer import journal_path

    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
    try:
        return await validate_journal_rebuild_from_mirror(
            engine,
            journal_path(security_journal_directory()),
            keyring,
            default_checkpoint_file(),
            database_was_restored=True,
        )
    finally:
        await engine.dispose()


async def _run_journal_rebuild(
    settings: Settings, keyring: Keyring, *, database_was_restored: bool = False
) -> JournalRebuildResult:
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.platform.config import security_journal_directory
    from melora.platform.security_journal.rebuild import rebuild_journal_from_mirror
    from melora.platform.security_journal.startup import default_checkpoint_file
    from melora.platform.security_journal.writer import journal_path

    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
    try:
        return await rebuild_journal_from_mirror(
            engine,
            journal_path(security_journal_directory()),
            keyring,
            default_checkpoint_file(),
            database_was_restored=database_was_restored,
        )
    finally:
        await engine.dispose()


async def _record_journal_rebuild_audit(
    settings: Settings, result: JournalRebuildResult, *, database_was_restored: bool = False
) -> None:
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.audit.entry import (
        AuditAction,
        AuditActor,
        AuditEntry,
        AuditOutcome,
        ChangeSummary,
        ImportedCheckpointState,
    )
    from melora.audit.store import record
    from melora.platform.security_journal.checkpoint import CheckpointState

    # Sin la declaracion el apunte es el de siempre; con ella lleva ademas la declaracion, N y el estado. Con el punto
    # de control apartado, su generacion va POR DELANTE del diario y ya no avala nada: `journal_rebuilt` la registra
    # como superada, nunca como «avalado hasta N».
    declaration_facts = (
        {
            "database_declared_restored": True,
            "records_lost": result.records_lost,
            "checkpoint_set_aside": result.checkpoint_set_aside,
            "checkpoint_reseeded": result.checkpoint_reseeded,
            "checkpoint_left_contradicting": result.checkpoint_left_contradicting,
            "checkpoint_state": ImportedCheckpointState(result.checkpoint_state.value),
        }
        if database_was_restored
        else {}
    )
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await record(
                connection,
                AuditEntry(
                    action=AuditAction.JOURNAL_REBUILT_FROM_MIRROR,
                    outcome=AuditOutcome.SUCCEEDED,
                    actor=AuditActor.system(),
                    change_summary=ChangeSummary.journal_rebuilt(
                        result.lines_rebuilt,
                        result.last_generation,
                        result.checkpoint_verified and not result.checkpoint_set_aside,
                        # Con el punto de control apartado, «ausente» describe lo que queda tras la orden (lo esta si la
                        # resiembra fallo SIN dejar uno contradictorio): el estado leido era USABLE y leerlo como tal
                        # diria «inverificable». Si quedo uno contradictorio, el fichero existe.
                        result.checkpoint_state is CheckpointState.ABSENT
                        or (
                            result.checkpoint_set_aside
                            and not result.checkpoint_reseeded
                            and not result.checkpoint_left_contradicting
                        ),
                        result.checkpoint_generation,
                        **declaration_facts,
                    ),
                ),
            )
    finally:
        await engine.dispose()


_JOURNAL_LOSS_EXPLANATION = (
    "Esta orden importa la exportación del diario de seguridad que viajó en la copia. La exportación es auténtica y "
    "completa HASTA SU COPIA, pero nada prueba que sea la más reciente que existió: los borrados de cuentas "
    "posteriores a ella son INCOGNOSCIBLES y esas cuentas RESUCITARÁN. Sin --accept-journal-loss no se hace nada: "
    "repite la orden con la bandera si de verdad lo aceptas."
)

_JOURNAL_IMPORT_SESSIONS_NOTICE = (
    "AVISO: al arrancar `api` tras importar o reconstruir tras una restauración, la reconciliación revoca TODAS las sesiones y refrescos de la instancia: "
    "todos los usuarios tendrán que volver a entrar."
)


def _journal_loss_floor_notice(records_lost: int) -> str:
    """N es el suelo que mide el motor y la consola solo lo transporta. Cuenta registros del diario de CUALQUIER
    clase, no cuentas de usuario: decir «N cuentas» seria falso."""
    return (
        f"PÉRDIDA: el punto de control firmado atestigua una generación posterior a la última de la exportación: "
        f"faltan AL MENOS {records_lost} registro(s) del diario. Es un SUELO y cuenta registros de cualquier clase, "
        "no cuentas de usuario. Esos registros, y los borrados posteriores a la exportación, son INCOGNOSCIBLES. El "
        "punto de control quedará apartado (renombrado, no borrado) y la importación lo resembrará acto seguido con "
        "la cola de la exportación. Si esa resiembra fallase hay dos desenlaces y los dos se avisan: lo normal es "
        "que quede AUSENTE hasta el vaciado siguiente, que no impide arrancar; y en el caso raro de que quedase un "
        "punto de control PRESENTE que contradiga al diario, el arranque SÍ se negaría y habría que retirar ese "
        "fichero a mano, con el diario ya escrito."
    )


def _stdin_is_terminal() -> bool:
    return sys.stdin.isatty()


def _require_interactive_terminal() -> bool:
    """`False` (y mensaje) si la entrada no es un terminal. Las declaraciones tecleadas son la ceremonia de una orden
    destructiva: `printf '...' | melora ...` las cumpliria sin que nadie las teclee (D-404)."""
    if _stdin_is_terminal():
        return True
    print(
        "Esta orden exige un terminal interactivo: las declaraciones se teclean y no se aceptan por una tubería ni "
        "por un fichero. Ejecútala desde un terminal (docker compose run -it ...); no se ha hecho nada.",
        file=sys.stderr,
    )
    return False


def _describe_journal_import(result: JournalImportResult) -> str:
    from melora.platform.security_journal.checkpoint import CheckpointState

    if result.checkpoint_set_aside:
        # Antes que `checkpoint_state`: la generacion es la del punto de control SUPERADO, que ya no avala nada.
        checkpoint = (
            f"Punto de control: SUPERADO y APARTADO (atestiguaba la generación {result.checkpoint_generation}, "
            "posterior a la de la exportación) y ya no avala nada; "
            + (
                "se resembró uno nuevo desde la cola de la exportación, así que no prueba frescura: sólo el MAC de la "
                "exportación respalda el diario. "
                if result.checkpoint_reseeded
                else "NO se pudo resembrar uno nuevo y hay un punto de control PRESENTE que contradice al diario (el "
                "arranque se negará). "
                if result.checkpoint_left_contradicting
                else "NO se pudo resembrar uno nuevo: sólo el MAC de la exportación respalda el diario. "
            )
            + f"Faltan al menos {result.records_lost} registro(s) (suelo, de cualquier clase)."
        )
    elif result.checkpoint_state is CheckpointState.USABLE:
        checkpoint = f"Punto de control: coincide con la exportación (avala hasta la generación {result.checkpoint_generation})."
    elif result.checkpoint_state is CheckpointState.ABSENT:
        checkpoint = "Punto de control: AUSENTE; sólo el MAC de la exportación la respalda."
    else:
        checkpoint = "Punto de control: INVERIFICABLE; sólo el MAC de la exportación la respalda."
    beyond = (
        f"{result.lines_beyond_mirror} línea(s) quedan por encima del espejo (generaciones "
        f"{result.mirror_cross_checked_through + 1} a {result.last_generation}): validadas por cadena y MAC, sin fila "
        "del espejo con la que contrastarlas."
        if result.lines_beyond_mirror
        else "Todas las líneas se contrastaron con el espejo."
    )
    return f"Contraste con el espejo hasta la generación {result.mirror_cross_checked_through}. {beyond}\n{checkpoint}"


def _journal_import_from_backup(settings: Settings, args: argparse.Namespace) -> int:
    """`melora journal import-from-backup <copia> [--accept-journal-loss]` (M25 P9, ADR-0004 §8.7, D-403/D-404).

    Para el diario PERDIDO con la base RESTAURADA: importa la exportacion del diario de la copia. No usa
    `validate_backup`: este comprueba tambien el volcado, y la exportacion mas reciente puede estar en una copia cuyo
    volcado no sirve. Se despacha DESPUES de `load_settings()`.

    Orden de las guardas (todas rechazan sin tocar nada y antes de preguntar): servicios parados (2, o 1 si no se
    pueden contar) -> nombre del directorio (no `.partial`/`.purging`), manifiesto y exportacion de la copia (2) -> destino vacio (2) -> llavero y espejo (1 si fallan
    la base o el disco). Luego: sin `--accept-journal-loss` explica y sale 0; sin terminal sale 2; `instance_id`
    tecleado (2); servicios parados DE NUEVO (las preguntas duran minutos).
    Antes de explicar o preguntar se VALIDA (sin efectos) para ensenar N, el suelo de registros perdidos, y se pasa
    como reconocimiento al camino que escribe: la consola no recalcula, solo transporta lo que mide el motor.
    Salidas: 0 hecho (o explicacion); 1 fallo antes de escribir (repetible); 2 rechazada, no se toco nada y repetir no
    ayuda; 3 queda trabajo manual, NO repetir: diario ya escrito (fallo tras el `fsync`, o al auditar), o el punto de
    control quedo apartado y no se pudo devolver (`JournalImportRestoreFailed`).
    """
    from pathlib import Path

    from melora.backup.errors import BackupError
    from melora.backup.restore_plan import check_directory_name, check_journal_export, read_backup_manifest
    from melora.platform.config import security_journal_directory
    from melora.platform.security_journal.journal_import import (
        JournalImportError,
        JournalImportRestoreFailed,
        require_destination_is_empty,
    )
    from melora.platform.security_journal.reconcile import JournalReconciliationError
    from melora.platform.security_journal.restore_pending import RestoreStateNotLeftPending
    from melora.platform.security_journal.writer import JournalWrittenButNotClosed, journal_path

    services_exit = _application_services_block(settings)
    if services_exit is not None:
        return services_exit

    backup_directory = Path(args.backup_directory)
    try:
        check_directory_name(backup_directory)
        manifest = read_backup_manifest(backup_directory)
        export_file = check_journal_export(backup_directory, manifest)
    except (BackupError, OSError) as exc:
        print(f"La copia no sirve para importar el diario; no se ha hecho nada: {exc}", file=sys.stderr)
        return _EXIT_REFUSED
    export_block = manifest.journal_export
    assert export_block is not None  # `check_journal_export` rechaza un manifiesto sin el bloque

    journal_file = journal_path(security_journal_directory())
    try:
        require_destination_is_empty(journal_file)
    except JournalImportError as exc:
        print(str(exc), file=sys.stderr)
        return _EXIT_REFUSED

    try:
        keyring = _load_keyring_read_only(settings)
        instance_id = asyncio.run(_read_mirror_instance_id(settings))
    except (SQLAlchemyError, OSError) as exc:
        print(f"Error de base de datos o de disco ({type(exc).__name__}) al leer el estado; no se ha hecho nada.", file=sys.stderr)
        return _EXIT_RETRYABLE
    except (ConfigurationError, JournalReconciliationError) as exc:
        print(f"No se puede leer el estado ({type(exc).__name__}); no se ha hecho nada.", file=sys.stderr)
        return _EXIT_RETRYABLE

    try:
        validation = asyncio.run(_validate_journal_import(settings, keyring, export_file, export_block))
    except JournalImportError as exc:
        print(str(exc), file=sys.stderr)
        return _EXIT_REFUSED
    except (SQLAlchemyError, OSError, DatabaseUnavailableError) as exc:
        print(f"Error ({type(exc).__name__}) al validar la exportación; no se ha hecho nada.", file=sys.stderr)
        return _EXIT_RETRYABLE
    except Exception as exc:  # noqa: BLE001 - frontera estructural, ver comentario
        # Compromiso aceptado: esto clasifica como «rechazado» tambien un error de programacion. Se acepta porque
        # `_validate_journal_import` SOLO LEE, asi que «nada tocado» es verdad en todos los casos, y porque
        # enumerar tipos no converge. Solo el nombre del tipo: `str(exc)` puede llevar datos de la entrada.
        print(f"Error inesperado ({type(exc).__name__}) al validar la exportación; no se ha hecho nada.", file=sys.stderr)
        return _EXIT_REFUSED
    records_lost = validation.records_lost

    if not args.accept_journal_loss:
        print(_JOURNAL_LOSS_EXPLANATION)
        if records_lost:
            print(_journal_loss_floor_notice(records_lost))
        print(_JOURNAL_IMPORT_SESSIONS_NOTICE)
        return 0

    if not _require_interactive_terminal():
        return _EXIT_REFUSED

    if records_lost:
        print(_journal_loss_floor_notice(records_lost))
    print(_JOURNAL_IMPORT_SESSIONS_NOTICE)
    if _typed_answer("Escriba el instance_id de esta instancia para confirmar: ") != instance_id:
        print("Confirmación distinta del instance_id; no se ha hecho nada.", file=sys.stderr)
        return _EXIT_REFUSED

    services_exit = _application_services_block(settings)
    if services_exit is not None:
        return services_exit

    try:
        result = asyncio.run(_run_journal_import(settings, keyring, export_file, export_block, records_lost))
    except RestoreStateNotLeftPending:
        # Igual que en la hermana: no es un `JournalImportError`, corre antes de escribir y repetir tal cual no ayuda.
        print(_RESTORE_STATE_NOT_LEFT_MESSAGE, file=sys.stderr)
        return _EXIT_REFUSED
    except JournalImportRestoreFailed as exc:
        # Subclase de `JournalImportError`: va ANTES. Aqui SI se toco algo (punto de control apartado sin devolver),
        # pero el diario NO se escribio y el operador va a repetir: lleva la nota, igual que en la hermana.
        _print_refusal_with_pending_note(str(exc), settings, database_was_restored=True)
        return 3
    except JournalImportError as exc:
        # Importar siempre presupone la base restaurada, asi que la nota SIEMPRE se mide; pero se MIDE, porque
        # `_read_export_and_mirror` corre antes de `leave_restore_pending` y un fallo suyo llega aqui con el estado
        # todavia en reposo.
        _print_refusal_with_pending_note(str(exc), settings, database_was_restored=True)
        return _EXIT_REFUSED
    except JournalWrittenButNotClosed as exc:
        # El `fsync` fue bien: el fichero esta entero en disco. Repetir daria «ya existe» y no hay apunte de auditoria.
        print(
            _journal_written_without_audit_message(type(exc).__name__, _journal_import_loss_leftover(records_lost)),
            file=sys.stderr,
        )
        return 3
    except (SQLAlchemyError, OSError, DatabaseUnavailableError) as exc:
        _print_refusal_with_pending_note(
            f"Error ({type(exc).__name__}) al importar; el diario no queda escrito. Repite la orden.",
            settings,
            database_was_restored=True,
        )
        return _EXIT_RETRYABLE
    except BaseException as exc:
        # Ctrl-C posterior al `fsync` (p. ej. al soltar el cerrojo): el diario esta entero y no hay auditoria.
        _exit_if_interrupted_after_journal_written(exc, journal_file, _journal_import_loss_leftover(records_lost))
        raise

    freshness_proven = _freshness_proven(result)
    notice_failure_remedy: str | None = None
    try:
        _settle_restore_notice(security_journal_directory(), freshness_proven, backup_directory)
    except Exception as exc:  # noqa: BLE001 - el diario ya esta escrito: se sigue y se avisa con el remedio
        notice_failure_remedy = _restore_notice_failure_remedy(exc, freshness_proven, backup_directory)
    except BaseException as exc:
        _print_interrupted_settling_notice(exc, result, freshness_proven, _journal_import_loss_leftover(result.records_lost))
        raise SystemExit(3) from None

    try:
        asyncio.run(_record_journal_import_audit(settings, result))
    except BaseException as exc:
        # BaseException: el diario ya esta escrito, asi que un Ctrl-C mientras espera el INSERT dejaria 130 sin aviso.
        # Solo la clase: el `DETAIL` de PostgreSQL puede llevar datos.
        print(
            f"Error ({type(exc).__name__}) al auditar DESPUÉS de importar: el diario ya está escrito "
            f"({result.lines_imported} línea(s), hasta la generación {result.last_generation}) pero no hay apunte de "
            "auditoría. NO repitas la orden (el fichero ya existe) y NO arranques los servicios sin dejar constancia."
            + _journal_import_loss_leftover(result.records_lost),
            file=sys.stderr,
        )
        if result.checkpoint_left_contradicting:
            print(_CONTRADICTING_CHECKPOINT_REMEDY, file=sys.stderr)
        if notice_failure_remedy is not None:
            print(notice_failure_remedy, file=sys.stderr)
        if not isinstance(exc, Exception):
            raise SystemExit(3) from None
        return 3

    # El límite dice que la frescura no se puede probar; con frescura atestiguada se contradiría.
    freshness_line = (
        _freshness_sentence(freshness_proven)
        if freshness_proven
        else f"LÍMITE: {result.freshness_limit} {_freshness_sentence(freshness_proven)}"
    )
    print(
        f"Hecho: {result.lines_imported} línea(s) importada(s), hasta la generación {result.last_generation}.\n"
        f"{_describe_journal_import(result)}\n"
        f"{freshness_line}"
    )
    if result.checkpoint_left_contradicting:
        print(_CONTRADICTING_CHECKPOINT_REMEDY, file=sys.stderr)
    if notice_failure_remedy is not None:
        print(notice_failure_remedy, file=sys.stderr)
    if result.checkpoint_left_contradicting or notice_failure_remedy is not None:
        return 3
    if not result.checkpoint_reseeded:
        print(
            "AVISO: el diario está bien y el arranque NO se negará, pero el punto de control quedó AUSENTE (no se "
            "pudo reponer); lo repondrá el vaciado siguiente."
        )
    print("Arranca ahora los servicios (docker compose up -d api worker).")
    return 0


async def _validate_journal_import(
    settings: Settings, keyring: Keyring, export_file: Path, export_block: Mapping[str, Any]
) -> JournalImportValidation:
    """Solo valida, sin efectos. Con `accept_journal_loss=True` y sin reconocimiento: con `False` un punto de control
    por delante rechazaria y no se podria ensenar N."""
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.platform.config import security_journal_directory
    from melora.platform.security_journal.journal_import import validate_journal_export
    from melora.platform.security_journal.startup import default_checkpoint_file
    from melora.platform.security_journal.writer import journal_path

    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
    try:
        return await validate_journal_export(
            engine,
            export_file,
            export_block,
            keyring,
            journal_path(security_journal_directory()),
            default_checkpoint_file(),
            accept_journal_loss=True,
        )
    finally:
        await engine.dispose()


async def _run_journal_import(
    settings: Settings,
    keyring: Keyring,
    export_file: Path,
    export_block: Mapping[str, Any],
    acknowledged_records_lost: int,
) -> JournalImportResult:
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.platform.config import security_journal_directory
    from melora.platform.security_journal.journal_import import import_journal_export
    from melora.platform.security_journal.startup import default_checkpoint_file
    from melora.platform.security_journal.writer import journal_path

    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
    try:
        return await import_journal_export(
            engine,
            export_file,
            export_block,
            keyring,
            journal_path(security_journal_directory()),
            default_checkpoint_file(),
            # La bandera ya se exigio y N se ensenio antes de la declaracion: el motor rechaza si ahora mide otro N.
            accept_journal_loss=True,
            acknowledged_records_lost=acknowledged_records_lost,
        )
    finally:
        await engine.dispose()


async def _record_journal_import_audit(settings: Settings, result: JournalImportResult) -> None:
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.audit.entry import (
        AuditAction,
        AuditActor,
        AuditEntry,
        AuditOutcome,
        ChangeSummary,
        ImportedCheckpointState,
    )
    from melora.audit.store import record

    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
    try:
        async with engine.begin() as connection:
            await record(
                connection,
                AuditEntry(
                    action=AuditAction.JOURNAL_IMPORTED_FROM_BACKUP,
                    outcome=AuditOutcome.SUCCEEDED,
                    actor=AuditActor.system(),
                    change_summary=ChangeSummary.journal_imported(
                        result.lines_imported,
                        result.last_generation,
                        result.mirror_cross_checked_through,
                        result.lines_beyond_mirror,
                        result.checkpoint_generation,
                        checkpoint_set_aside=result.checkpoint_set_aside,
                        records_lost=result.records_lost,
                        checkpoint_reseeded=result.checkpoint_reseeded,
                        checkpoint_left_contradicting=result.checkpoint_left_contradicting,
                        checkpoint_state=ImportedCheckpointState(result.checkpoint_state.value),
                    ),
                ),
            )
    finally:
        await engine.dispose()


@dataclass
class _ResurrectionProgress:
    """Si el diario ya se escribio: separa un fallo repetible (1) de uno con efectos a medias (3)."""

    journal_written: bool = False


async def _apply_resurrection(
    settings: Settings, keyring: Keyring, chosen: list[_ResurrectionCandidate], progress: _ResurrectionProgress
) -> int:
    """Revoca sesiones, deja `disabled`, anexa `tombstones_overridden` y audita. Devuelve las lineas anexadas.

    El anexo al diario va ANTES del commit: un fallo antes de anexar deshace la desactivacion y no queda nada (exit 1);
    solo un fallo de la auditoria o del commit deja la anulacion escrita con la cuenta sin desactivar (exit 3).
    Las sesiones se revocan antes y por separado (`revoke_sessions_for_user` abre su propia transaccion): es
    idempotente y los servicios estan parados, asi que adelantarlo no deja nada raro si luego falla.
    """
    from datetime import datetime, timezone

    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.audit.entry import AuditAction, AuditActor, AuditEntry, AuditOutcome, ChangeSummary
    from melora.audit.store import record
    from melora.identity.account_state_write import write_account_status
    from melora.identity.sessions import revoke_sessions_for_user
    from melora.platform.config import security_journal_directory
    from melora.platform.security_journal.reconcile import REVOKE_REASON_RESTORE_CONTAINMENT, append_overridden_to_journal
    from melora.platform.security_journal.startup import read_mirror_state
    from melora.platform.security_journal.writer import journal_path

    user_ids = sorted({candidate.user_id for candidate in chosen})
    generations = sorted({generation for candidate in chosen for generation in candidate.generations})
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
    try:
        # La instancia esperada es la de la base; el fichero solo se anexa si su cola es de esa misma instancia.
        instance_id = (await read_mirror_state(engine)).instance_id
        for user_id in user_ids:
            await revoke_sessions_for_user(engine, user_id, REVOKE_REASON_RESTORE_CONTAINMENT)
        async with engine.begin() as connection:
            now = datetime.now(timezone.utc)
            for user_id in user_ids:
                await write_account_status(connection, user_id, "disabled", now)
            def mark_journal_written() -> None:
                # Lo llama la primitiva en el hilo que escribe, justo despues del `fsync`: un fallo al soltar el
                # cerrojo o cerrar el descriptor, o un Ctrl-C que cancela el `await` mientras el hilo termina de
                # escribir, ya encuentran la marca puesta (salida 3) y nunca el mensaje de «repite la orden».
                progress.journal_written = True

            written = await asyncio.to_thread(
                append_overridden_to_journal,
                journal_path(security_journal_directory()),
                keyring,
                generations,
                instance_id=instance_id,
                disable_subjects=True,
                on_written=mark_journal_written,
            )
            await record(
                connection,
                AuditEntry(
                    action=AuditAction.RESTORE_TOMBSTONES_OVERRIDDEN,
                    outcome=AuditOutcome.SUCCEEDED,
                    actor=AuditActor.system(),
                    change_summary=ChangeSummary.tombstones_overridden(len(user_ids), len(written)),
                ),
            )
    finally:
        await engine.dispose()
    return len(written)


def _artists_backfill(settings: Settings, args: argparse.Namespace) -> int:
    """`melora artists backfill-provider-ids` (M10 S24). Sólo imprime contadores."""
    if args.limit is not None and args.limit < 1:
        print("--limit debe ser al menos 1.", file=sys.stderr)
        return 2

    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.catalog.artist_backfill import backfill_provider_ids
    from melora.providers.factory import build_catalog_provider

    async def run() -> int:
        engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
        try:
            summary = await backfill_provider_ids(
                engine, build_catalog_provider(), limit=args.limit, dry_run=args.dry_run
            )
        finally:
            await engine.dispose()
        prefix = "Simulacro (no se ha escrito nada)" if args.dry_run else "Relleno"
        print(
            f"{prefix}: examinados {summary.examined}, rellenados {summary.filled}, "
            f"rellenaría {summary.would_fill}, sin audio oficial {summary.not_official_audio}, "
            f"conflictos {summary.conflicts}, nombre distinto {summary.name_mismatch}, "
            f"carreras perdidas {summary.lost_race}, errores del proveedor {summary.provider_errors}, "
            f"artistas sin grabación {summary.without_recording}."
        )
        return 0

    return asyncio.run(run())


def _lastfm_purge_data(settings: Settings, args: argparse.Namespace) -> int:
    """`melora lastfm purge-data --yes` (M23b S16c, D-64). Rol propietario; sin `--yes` sólo explica."""
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.backup.restore_plan import RESTORE_MARKER_NAME
    from melora.lastfm.instance_purge import (
        PURGE_EXPLANATION,
        PurgeLockTimeout,
        PurgeWatermarkWriteError,
        purge_instance_lastfm_data,
    )
    from melora.platform.config import security_journal_directory
    from melora.platform.safe_read import path_presence
    from melora.platform.security_journal.format import JournalFormatError

    if not args.yes:
        print(PURGE_EXPLANATION)
        return 0

    # `path_presence`: cuenta un enlace colgante como presente y devuelve `None` si no se pudo determinar. Es una
    # compuerta y falla CERRADA: no saber = no borrar. `os.path.lexists` devolvia `False` ante cualquier `OSError`.
    marker_presence = path_presence(security_journal_directory() / RESTORE_MARKER_NAME)
    if marker_presence is None:
        print(
            "No se ha borrado nada: no se pudo comprobar si hay una restauración sin cerrar (`restore-pending` en el "
            "directorio de instancia). Revisa los permisos del directorio y vuelve a lanzar el comando.",
            file=sys.stderr,
        )
        return 1
    if marker_presence:
        print(
            "No se ha borrado nada: hay una restauración sin cerrar (existe `restore-pending` en el directorio de "
            "instancia). Deja que `api` arranque y reconcilie primero, y vuelve a lanzar el comando.",
            file=sys.stderr,
        )
        return 1

    def journal_warning() -> str:
        return (
            "AVISO: el purgado se hizo, pero no se pudo confirmar que las líneas del diario de seguridad llegaran al "
            "fichero. No restaures una copia anterior hasta que `api` las vacíe."
        )

    def print_counts(counts) -> None:  # noqa: ANN001
        print(
            f"Borrado: señales {counts.signals}, sincronías {counts.signal_syncs}, readiness {counts.readiness}, "
            f"filas de caché {counts.cache_rows}, mixes {counts.mixes}, estados de generación "
            f"{counts.generation_states}, conjuntos de recomendaciones {counts.recommendation_sets}, "
            f"vínculos {counts.links}, vínculos pendientes {counts.link_pendings}, "
            f"outbox de scrobbles {counts.scrobble_outbox}, cola de loved {counts.love_queue}, "
            f"loved enviados {counts.love_sent}, loved importados {counts.loved_items}, "
            f"sincronías de loved {counts.loved_syncs}, expedientes de loved caducados {counts.loved_cases}; usuarios afectados {counts.affected_users}."
        )

    async def run() -> int:
        engine = create_async_engine(settings.owner_database_url, poolclass=NullPool, hide_parameters=True)
        try:
            counts = await purge_instance_lastfm_data(engine)
        except PurgeWatermarkWriteError as error:
            print_counts(error.counts)
            print(
                "El purgado SE HIZO, pero no se pudo escribir la marca de agua en el directorio de instancia "
                "(¿volumen de solo lectura? `worker` lo monta `:ro`: ejecútalo en `api`). Volver a ejecutar el "
                "comando es idempotente.",
                file=sys.stderr,
            )
            if not error.counts.journal_flushed:
                print(journal_warning(), file=sys.stderr)
            return 1
        except PurgeLockTimeout:
            print(
                "No se ha borrado nada: otro proceso mantiene bloqueados los vínculos de Last.fm. "
                "Vuelve a intentarlo en unos segundos.",
                file=sys.stderr,
            )
            return 1
        except JournalFormatError:
            print(
                "No se ha borrado nada: algun usuario con vínculo de Last.fm no tiene `subject_digest` (el relleno "
                "de digests no ha corrido) y el diario no puede registrar su desvinculación. Arranca `api` para que "
                "el relleno se ejecute, o ejecuta la migración pendiente, y vuelve a lanzar el comando.",
                file=sys.stderr,
            )
            return 1
        finally:
            await engine.dispose()
        print_counts(counts)
        print(
            "Se han borrado los vínculos con Last.fm y su sesión: todos los usuarios tendrán que volver a vincular. "
            "Se conservan los ajustes y las credenciales del entorno (no se tocan)."
        )
        if not counts.journal_flushed:
            print(journal_warning(), file=sys.stderr)
            return 1
        return 0

    return asyncio.run(run())


_DISMISSAL_AUDIT_TIMEOUT_SECONDS = 10.0


def _record_dismissal_audit_row() -> bool:
    """Escribe la fila `lastfm.purge_notice.dismissed` (D-399). Devuelve si quedó escrita; **nunca lanza**: la
    retirada del aviso ya ocurrió y no se deshace ni se niega por un fallo de la base. Carga la configuración aquí y
    no en `main`, a propósito: tras restaurar la instancia puede estar a medio configurar y retirar el aviso no puede
    depender de ello. Con tope de tiempo: una base caída no debe colgar la consola. Sólo la clase del error al log."""
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.audit.lastfm_audit import purge_notice_dismissed_entry
    from melora.audit.store import record

    async def write(engine) -> None:  # noqa: ANN001
        async with engine.begin() as connection:
            await record(connection, purge_notice_dismissed_entry())

    async def run(url: str) -> None:
        engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
        try:
            await asyncio.wait_for(write(engine), timeout=_DISMISSAL_AUDIT_TIMEOUT_SECONDS)
        finally:
            await engine.dispose()

    try:
        asyncio.run(run(load_settings().app_database_url))
    except Exception as error:  # noqa: BLE001 - la retirada no depende de la base; se registra y se dice en la salida
        logger.error("lastfm.purge_notice.audit_write_failed error=%s", type(error).__name__)
        return False
    return True


def _lastfm_dismiss_purge_notice(args: argparse.Namespace) -> int:
    """`melora lastfm dismiss-purge-notice --yes` (D-398, D-399). Retira el aviso y no toca ningún dato del proveedor.
    El fichero de retiradas funciona sin base; la fila de auditoría se escribe además, si la base está disponible.
    Sin `--yes` sólo explica, como `purge-data`: la explicación es lo que dice que retirarlo no cumple la obligación."""
    from melora.lastfm.purge_pending_marker import (
        DISMISS_EXPLANATION,
        DismissOutcome,
        NoticeNotRemovableError,
        dismiss_purge_pending_marker,
    )
    from melora.platform.config import security_journal_directory

    if not args.yes:
        print(DISMISS_EXPLANATION)
        return 0
    try:
        outcome = dismiss_purge_pending_marker(security_journal_directory())
    except NoticeNotRemovableError as error:
        print(f"El aviso NO se ha retirado: {error}. Revisa los permisos del directorio de instancia.", file=sys.stderr)
        return 1
    if outcome is DismissOutcome.NO_NOTICE:
        print("No hay ningún aviso de purgado de Last.fm: no se ha retirado nada.")
        return 0
    # D-399: ademas del fichero, una fila de auditoria cuando la base este disponible. Nunca se niega la retirada por no
    # poder auditarla: el aviso ya esta retirado aqui, y el fallo se dice en voz alta en vez de callarse.
    audit_written = _record_dismissal_audit_row()
    # El mensaje se decide una sola vez con los dos datos a la vista (fichero, fila): un aviso por lector acababa
    # diciendo "el rastro queda en el directorio" y "SIN RASTRO" a la vez.
    if outcome is DismissOutcome.DISMISSED_WITHOUT_TRACE:
        if audit_written:
            print(
                "AVISO: el historial de retiradas del directorio de instancia NO se ha podido escribir; la retirada "
                "sólo consta en la tabla de auditoría. Revisa el espacio y los permisos del directorio de instancia.",
                file=sys.stderr,
            )
            return 0
        # Estado 3 y no 0: se retiró sin dejar constancia en ningún sitio persistente (este comando es una orden de
        # una sola vez, su registro no llega al del contenedor), y un script no debe darlo por bueno.
        print(
            "AVISO RETIRADO SIN RASTRO: el aviso se ha borrado pero la retirada NO ha quedado anotada en ningún sitio "
            "persistente (ni en el directorio de instancia ni en la tabla de auditoría). Apunta por tu cuenta cuándo "
            "lo has retirado y por qué, y revisa el espacio y los permisos del directorio de instancia. No se ha "
            "borrado ningún dato de Last.fm y la obligación de purgado (ToS 9.3) NO se ha cumplido.",
            file=sys.stderr,
        )
        return 3
    if not audit_written:
        print(
            "AVISO: la retirada NO ha quedado en la tabla de auditoría (base de datos no disponible o sin "
            "configuración válida). El aviso SÍ se ha retirado; el rastro queda sólo en el directorio de instancia, "
            "que quien pueda escribir en él puede editar.",
            file=sys.stderr,
        )
    if outcome is DismissOutcome.DISMISSED_TRACE_NOT_DURABLE:
        print(
            "AVISO: la retirada SÍ consta en el historial de retiradas, pero no se pudo sincronizar el directorio de "
            "instancia con el disco: la línea podría perderse si la máquina se corta ahora. Revisa el disco.",
            file=sys.stderr,
        )
    print(
        "Aviso retirado. No se ha borrado ningún dato de Last.fm y la obligación de purgado (ToS 9.3) NO se ha "
        "cumplido: sólo queda registrado que la has evaluado. El rastro (instante y tipo de aviso, no quién) queda "
        "en el historial de retiradas del directorio de instancia" + (" y en la tabla de auditoría." if audit_written else ".")
    )
    return 0


def _lastfm_clear_stop(settings: Settings) -> int:
    """`melora lastfm clear-stop` (M22 §4, DM-16): sólo levanta `suspended`; escribe lo que levanta."""
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.lastfm.gate_store import build_gate

    async def run() -> int:
        engine = create_async_engine(settings.app_database_url, poolclass=NullPool)
        try:
            gate = build_gate(engine)
            if await gate.clear_suspended():
                print("Parada `suspended` levantada. Last.fm vuelve a recibir llamadas.")
                return 0
            reason = (await gate.state()).stop_reason
        finally:
            await engine.dispose()
        if reason is None:
            print("No hay ninguna parada de Last.fm: no se ha cambiado nada.")
        else:
            print(
                f"La parada actual es `{reason.value}`, que se limpia sola al reiniciar `api` y "
                "`worker`: no se ha cambiado nada."
            )
        return 0

    return asyncio.run(run())


def _keyring_infrastructure_failure(exc: Exception) -> str:
    """Mensaje de un fallo de base o de disco al cargar el llavero: solo el tipo (I-1).

    El texto de una `OperationalError` puede traer la URL de la base con su contraseña.
    """
    kind = "base de datos" if isinstance(exc, SQLAlchemyError) else "disco"
    return f"Error de {kind} ({type(exc).__name__}) al cargar el llavero; no se ha hecho nada."


def _load_verified_keyring(settings: Settings) -> Keyring:
    """Carga el llavero y comprueba que es la misma clave, no solo una (SEC-F4).

    Lo usan las órdenes que escriben un digest derivado de `k_tombstone` (`delete-user`
    crea un tombstone; `create-user` el digest del sujeto): con la clave equivocada el
    digest queda irrecalculable. Los imports son perezosos por el mismo motivo que los de
    cada orden.
    """
    from melora.data.keyring_check import read_key_versions_in_use, verify_or_record_check_value
    from melora.platform.config import load_keyring_settings
    from melora.platform.keyring import load_keyring

    # `asyncio.run` dentro de la función que `load_keyring` espera síncrona: se llama
    # antes del `asyncio.run` principal, así que no hay bucle activo.
    keyring = load_keyring(
        load_keyring_settings(),
        read_versions_in_use=lambda: asyncio.run(
            read_key_versions_in_use(settings.owner_database_url)
        ),
    )
    asyncio.run(verify_or_record_check_value(settings.owner_database_url, keyring))
    return keyring


def _create_user(settings: Settings, args: argparse.Namespace) -> int:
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
        keyring = _load_verified_keyring(settings)
    except (SQLAlchemyError, OSError) as exc:
        print(_keyring_infrastructure_failure(exc), file=sys.stderr)
        return 2
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    try:
        user_id = asyncio.run(create_user(settings, new_user, keyring))
    except (UserProvisioningError, ConfigurationError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(f"Cuenta creada: {new_user.username} ({new_user.role.value}) · {user_id}")
    return 0


def _delete_user(settings: Settings, args: argparse.Namespace) -> int:
    """`melora delete-user`, la eliminación de consola (ADR-0006 §13.3).

    Import perezoso por el mismo motivo que `create-user`.

    Nunca imprime el identificador de la cuenta: solo el seudónimo, que es lo
    único que queda de ella en el rastro.
    """
    from melora.identity.user_deletion import UserDeletionError, delete_user

    username = args.username.strip()
    if not _require_interactive_terminal():
        return 2
    print(
        f"Se va a ELIMINAR la cuenta `{username}`: sus sesiones y permisos se borran y su "
        "rastro de auditoría queda seudonimizado. No se puede deshacer.",
        file=sys.stderr,
    )
    try:
        confirmation = input("Escriba el nombre de la cuenta para confirmar: ").strip()
    except EOFError:
        confirmation = ""
    if confirmation != username:
        print("Confirmación distinta del nombre de la cuenta; no se ha hecho nada.", file=sys.stderr)
        return 2

    try:
        keyring = _load_verified_keyring(settings)
    except (SQLAlchemyError, OSError) as exc:
        print(_keyring_infrastructure_failure(exc), file=sys.stderr)
        return 2
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    try:
        deleted = asyncio.run(delete_user(settings, keyring, username))
    except (UserDeletionError, ConfigurationError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(
        f"Cuenta eliminada. Su rastro de auditoría figura ahora como {deleted.pseudonym} "
        f"({deleted.audit_rows_as_actor} entradas como actor, "
        f"{deleted.audit_rows_as_target} como objetivo)."
    )
    return 0


def _break_glass(settings: Settings) -> int:
    """`melora break-glass`, el reset de emergencia del Owner (D-101).

    Import perezoso por el mismo motivo que `create-user`. La semántica de "un
    solo uso" y la política de auditoría están en `owner_break_glass`.

    No imprime la contraseña ni el hash, y la confirmación es teclear el nombre
    de la cuenta, como en `delete-user`.

    **Dónde se ejecuta:** en el servicio `api`
    (`docker compose exec api melora break-glass`). Es el único que monta el llavero
    (`/keyring`) y `/data/instance` en escritura, ambos del usuario `melora` (el `USER` de la
    imagen, que `exec` hereda); en `worker` los dos son de solo lectura y no recibe la
    contraseña de `melora_owner`. Con `exec -u root` el fichero del diario se crearía con otro
    dueño y `api` no podría volver a escribirlo.
    """
    from melora.identity.owner_break_glass import (
        BREAK_GLASS_COOLDOWN,
        BreakGlassError,
        NewOwnerPassword,
        find_resettable_owner,
        reset_owner_password,
    )

    try:
        owner = asyncio.run(find_resettable_owner(settings))
    except BreakGlassError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    # Antes de pedir nada al operador: sin llavero verificado el diario no puede registrar el
    # cambio (ADR-0039 B1) y la orden se niega. `api` tampoco arrancaria sin el.
    try:
        keyring = _load_verified_keyring(settings)
    except ConfigurationError as exc:
        print(
            "No se puede cargar el llavero verificado; sin él no se puede registrar el cambio "
            f"en el diario de seguridad. No se ha hecho nada. ({exc})",
            file=sys.stderr,
        )
        return 2
    except (SQLAlchemyError, OSError) as exc:
        print(_keyring_infrastructure_failure(exc), file=sys.stderr)
        return 2

    if not _require_interactive_terminal():
        return 2

    print(
        f"Se va a RESTABLECER la contraseña del Owner `{owner.username}` y a cerrar todas "
        "sus sesiones. Queda registrado como `owner.break_glass`. Puede repetirse mientras "
        "el Owner no haya iniciado sesión con la contraseña nueva; en cuanto lo haga, no "
        f"podrá hacerse otro hasta pasadas {int(BREAK_GLASS_COOLDOWN.total_seconds() // 3600)} horas.",
        file=sys.stderr,
    )
    try:
        confirmation = input("Escriba el nombre de la cuenta para confirmar: ").strip()
    except EOFError:
        confirmation = ""
    if confirmation != owner.username:
        print("Confirmación distinta del nombre de la cuenta; no se ha hecho nada.", file=sys.stderr)
        return 2

    password = getpass.getpass("Contraseña nueva del Owner: ")
    if password != getpass.getpass("Repítela: "):
        print("Las contraseñas no coinciden; no se ha hecho nada.", file=sys.stderr)
        return 2

    try:
        result = asyncio.run(
            reset_owner_password(settings, owner, NewOwnerPassword(password), keyring)
        )
    except BreakGlassError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(f"Contraseña del Owner restablecida. Sesiones cerradas: {result.revoked_sessions}.")
    print(
        "Cambie esta contraseña en cuanto el Owner haya vuelto a entrar: se fijó desde la "
        "consola y debe tratarse como comprometida. Hoy es un consejo; el servidor no "
        "obliga a cambiarla."
    )
    return 0


def _seed(settings: Settings, args: argparse.Namespace) -> int:
    """`melora seed --demo-catalog` / `--reset-demo-catalog` (M6 §7 paso 6).

    **Esta es la guarda de entorno real (M6 §5.1 guarda 1), no la de
    `_build_parser`.** Aquella es una medida de usabilidad -- evita que
    alguien vea o escriba `seed` en producción -- pero no es lo que impide
    escribir: un `Settings` construido en otro momento, o una prueba que
    llame a esta función directamente sin pasar por el parser, tienen que
    seguir sin poder sembrar nada. Se comprueba aquí, contra
    `settings.is_development`, **antes** de importar el módulo de la semilla
    y antes de abrir ninguna conexión a la base de datos.
    """
    if not settings.is_development:
        print(
            "melora seed: el entorno declarado no es development; no se escribe nada.",
            file=sys.stderr,
        )
        return 2

    # Import perezoso, mismo motivo que `create-user`: este módulo lo carga
    # también `melora api`/`melora worker` a través de este mismo fichero, y
    # arrastrarle el motor async de la semilla (y los ~45 registros de datos
    # de ejemplo) en cada arranque sería pagar por algo que ninguno de los
    # dos usa.
    from melora.catalog.demo_seed import (
        NonDemoCatalogRowsExistError,
        ResetWouldTouchForeignRowsError,
        reset_demo_catalog,
        seed_demo_catalog,
    )

    if args.demo_catalog:
        try:
            summary = asyncio.run(seed_demo_catalog(settings))
        except NonDemoCatalogRowsExistError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        # Dos frases distintas a propósito. La versión anterior imprimía
        # "sembrado: 45 pistas" también cuando el lote ya estaba y la
        # ejecución no había escrito ni una fila, así que quien lo ejecutaba no
        # podía distinguir las dos cosas -- ni notaría el día que un conflicto
        # inesperado se tragase el lote entero.
        estado = (
            "Catálogo de demostración sembrado"
            if summary.wrote_rows
            else "El catálogo de demostración ya estaba; no se ha escrito nada"
        )
        print(
            f"{estado}: "
            f"{summary.artists} artistas, {summary.albums} álbumes, "
            f"{summary.tracks} pistas, {summary.album_tracks} posiciones "
            f"álbum-pista, {summary.track_artists} asociaciones pista-artista."
        )
        return 0

    try:
        reset_summary = asyncio.run(reset_demo_catalog(settings))
    except ResetWouldTouchForeignRowsError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(
        "Catálogo de demostración retirado: "
        f"{reset_summary.artists} artistas, {reset_summary.albums} álbumes, "
        f"{reset_summary.tracks} pistas eliminados."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
