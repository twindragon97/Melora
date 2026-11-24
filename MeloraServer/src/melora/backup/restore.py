"""Ejecutar una restauracion: `pg_restore` y la vuelta de los ficheros a sus volumenes (M25 P3-2).

Orden (`docs/specifications/m25-backup.md`): validar (solo lee) -> S1 -> restaurar la base -> restaurar ficheros.
`write_restore_marker` necesita el `RestorePlan` que devuelve `validate_backup`, asi que la validacion va
literalmente antes; no toca nada, y una copia rechazada no deja marcador. S1 va antes de la primera escritura:
si el proceso muere a mitad, el fallo seguro es «reconciliacion pendiente» y no «todo en orden».

Este modulo NO borra el marcador S1: lo borra la reconciliacion al terminar (ADR-0004 8.4, paso 8). Borrarlo
aqui abriria la compuerta sin reconciliar.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from melora.backup.database_dump import _clip, build_pg_dump_env, run_subprocess
from melora.backup.errors import BackupError
from melora.backup.file_copy import COPY_CHUNK_BYTES, FILE_MODE, make_directories
from melora.backup.restore_plan import (
    AVATARS_SET_NAME,
    RestorePlan,
    validate_backup,
    write_restore_marker,
)
from melora.backup.retention import FUTURE_CLOCK_SLACK
from melora.lastfm.purge_pending_marker import (
    PURGE_COMMAND,
    MarkerOnDisk,
    UnreadableWatermarkError,
    clear_purge_pending_marker,
    read_last_purge_watermark,
    write_purge_pending_marker,
    write_purge_undetermined_marker,
)
from melora.platform.config import Settings, security_journal_directory

logger = logging.getLogger(__name__)

DEFAULT_PG_RESTORE_TIMEOUT_SECONDS = 3600.0

Runner = Callable[[list[str], dict[str, str], float], Awaitable[tuple[int, bytes, bytes]]]


@dataclass(frozen=True, slots=True)
class RestoredFiles:
    media: int
    artwork: int
    avatars: int


class PurgeNoticeStatus(StrEnum):
    """Que paso con el aviso de «purgado de Last.fm pendiente» al restaurar.

    Es un estado con nombre y no un `bool` para que `cli.py` pueda decirlo en la terminal sin adivinar: un registro
    no basta, el operador no lo esta leyendo. `FAILED` significa que algo inesperado impidio decidir o dejar el
    aviso; entonces se intento dejar el de «no se pudo determinar», pero no se puede garantizar que quedara.
    `NOT_WRITTEN`: se decidio dejar un aviso y la escritura devolvio `False`. Puede ser benigno (ya habia un
    confirmado valido) o danino; el modulo del marcador no lo distingue y se avisa de mas (lado seguro).
    """

    SETTLED = "settled"
    FAILED = "failed"
    NOT_WRITTEN = "not-written"


@dataclass(frozen=True, slots=True)
class RestoreResult:
    plan: RestorePlan
    files: RestoredFiles
    purge_notice: PurgeNoticeStatus = PurgeNoticeStatus.SETTLED


def build_pg_restore_argv(executable: str, settings: Settings, dump_file: Path) -> list[str]:
    """Argumentos de `pg_restore`. La contrasena NO esta aqui: va en `PGPASSWORD` (ver `build_pg_restore_env`).

    - Completa, nunca `--data-only`: en un volcado custom los disparadores van despues de los datos, asi que
      una restauracion completa no dispara el del diario (R-2) y `--data-only` si.
    - `--clean --if-exists`: `melora_owner` no puede borrar la base ni se podria estando conectado a ella.
    - `--single-transaction`: un fallo a mitad deja la base como estaba. Incompatible con `--jobs`.
    - Rol propietario, no el de copia: hace falta DDL.
    """
    return [
        executable,
        "--clean",
        "--if-exists",
        "--single-transaction",
        "--no-password",
        "-h",
        settings.db_host,
        "-p",
        str(settings.db_port),
        "-U",
        settings.db_owner.user,
        "-d",
        settings.db_name,
        str(dump_file),
    ]


def build_pg_restore_env(settings: Settings) -> dict[str, str]:
    """Mismo entorno minimo que el volcado, con la contrasena del rol propietario."""
    environment = build_pg_dump_env(None)
    password = settings.db_owner.password
    if password is None:
        raise BackupError("falta la contrasena del rol propietario")
    environment["PGPASSWORD"] = password
    return environment


async def restore_backup(
    backup_directory: Path,
    settings: Settings,
    *,
    media_root: Path | None = None,
    artwork_root: Path | None = None,
    pg_restore_executable: str = "pg_restore",
    pg_restore_timeout_seconds: float = DEFAULT_PG_RESTORE_TIMEOUT_SECONDS,
    run: Runner | None = None,
    instance_directory: Path | None = None,
) -> RestoreResult:
    """Validar -> S1 -> `pg_restore` -> ficheros. Todo fallo sale como `BackupError`; el marcador S1 se queda.

    S1 va en el directorio de instancia (`/data/instance`, ADR-0004 8.3), que es donde lo consulta la compuerta
    al arrancar; NUNCA en el volumen de copias, donde la compuerta no lo veria.
    """
    # Diferidos como en `create_database_backup`: traen rutas del despliegue.
    from melora.media.servable_audio import DEFAULT_MEDIA_ROOT
    from melora.platform.config import load_artwork_root

    environment = build_pg_restore_env(settings)  # falla antes de escribir nada si no hay contrasena
    state_directory = instance_directory or security_journal_directory()
    try:
        plan = validate_backup(backup_directory)
        write_restore_marker(state_directory, plan)
    except OSError as error:
        raise BackupError(f"no se pudo preparar la restauracion desde {backup_directory}: {error}") from error

    argv = build_pg_restore_argv(pg_restore_executable, settings, plan.dump_file)
    code, _, stderr = await (run or run_subprocess)(argv, environment, pg_restore_timeout_seconds)
    if code != 0:
        raise BackupError(
            f"pg_restore salio con {code}; la base queda como estaba (--single-transaction) y el marcador "
            f"S1 sigue puesto: {_clip(stderr)}"
        )

    # Antes de los ficheros: las cachés compartidas de Last.fm viven en la base, y en cuanto esta esta restaurada el
    # aviso ya es cierto. Esperar al final convertiria un fallo de la copia de ficheros en un aviso que nunca se escribe.
    purge_notice = await asyncio.to_thread(_settle_purge_pending_marker, state_directory, plan.manifest.started_at)

    try:
        files = await asyncio.to_thread(
            restore_files,
            plan,
            media_root=media_root or DEFAULT_MEDIA_ROOT,
            artwork_root=artwork_root or load_artwork_root(),
        )
    except (BackupError, OSError) as error:
        # Si el aviso no quedo bien y los ficheros fallan, no hay `RestoreResult` que lo lleve: viaja en el error
        # para que la terminal lo diga. Un `OSError` suelto (p. ej. de `make_directories`) tambien se convierte,
        # porque el CLI solo atrapa `BackupError`.
        detail = str(error) if isinstance(error, BackupError) else f"no se pudieron restaurar los ficheros ({type(error).__name__})"
        if purge_notice is not PurgeNoticeStatus.SETTLED:
            detail += (
                f"; ATENCION: el aviso de purgado de Last.fm no se pudo dejar con seguridad ({purge_notice.value}); "
                f"si hubo un purgado posterior a la copia, ejecuta `{PURGE_COMMAND}`"
            )
        raise BackupError(detail) from error
    return RestoreResult(plan=plan, files=files, purge_notice=purge_notice)


def _settle_purge_pending_marker(instance_directory: Path, backup_started_at: str) -> PurgeNoticeStatus:
    """Guarda de la frontera: ninguna excepcion sale de aqui, y si una se traga, el operador se entera.

    La garantia «un aviso no puede tumbar una restauracion» es una propiedad de ESTE punto (la base ya esta
    restaurada y los ficheros aun no), y una lista de clases dentro del modulo del marcador no la puede sostener:
    cualquier clase nueva (`OverflowError`, `TypeError`...) se escaparia y dejaria la base restaurada y los ficheros
    sin restaurar. Por eso se atrapa `Exception` a secas, y NO `BaseException`: `KeyboardInterrupt` y
    `asyncio.CancelledError` siguen propagandose.

    No es silencio: se registra, se intenta dejar el aviso de «no se pudo determinar» (que NO ordena borrar) con
    `backup_taken_at=None` para que no dependa de ninguna fecha, y ese ultimo intento tambien esta envuelto. Se
    devuelve `FAILED` y `cli.py` lo dice en la terminal.
    """
    try:
        return _compare_purge_and_settle_marker(instance_directory, backup_started_at)
    except Exception as error:
        logger.error(
            "restauracion: fallo inesperado al dejar el aviso de purgado de Last.fm (%s); se intenta dejar el aviso "
            "de «no se pudo determinar»",
            type(error).__name__,
        )
        try:
            write_purge_undetermined_marker(
                instance_directory,
                reason=f"fallo inesperado al comparar el ultimo purgado con la copia ({type(error).__name__})",
                backup_taken_at=None,
            )
        except Exception as last_resort_error:
            logger.error(
                "restauracion: tampoco se pudo dejar el aviso de «no se pudo determinar» (%s)",
                type(last_resort_error).__name__,
            )
        return PurgeNoticeStatus.FAILED


def _compare_purge_and_settle_marker(instance_directory: Path, backup_started_at: str) -> PurgeNoticeStatus:
    """Deja el marcador de «purgado de Last.fm pendiente» cierto para la copia que acaba de restaurarse.

    Se compara con `started_at` y NO con `finished_at`: el volcado toma su instantanea al empezar, y `finished_at`
    se toma despues de copiar los ficheros, asi que un purgado confirmado durante la copia parecería anterior a ella
    aunque el volcado si lleve las cachés.

    Regla: SOLO se borra el aviso cuando se SABE que no hace falta, es decir, cuando la marca de agua se leyo, es
    `<= started_at` Y la fecha de la copia es plausible (no posterior a ahora + `FUTURE_CLOCK_SLACK`). Una copia
    tomada con el reloj adelantado es coherente consigo misma (nombre de directorio y manifiesto salen del mismo
    valor), asi que `validate_backup` no la puede cazar y ninguna marca de agua real seria posterior a ella: sin
    esta guarda borraria un aviso confirmado. Endurecer la validacion dejaria irrestaurable una copia real.
    Fecha implausible => aviso de «no se pudo determinar», que no ordena borrar.

    Marca de agua ausente (`None`): NO borra y NO escribe, el marcador queda como esta. Borrar exige saber, y un
    fichero perdido no se distingue de «nunca se purgo». Ver el comentario en el codigo.

    Devuelve `NOT_WRITTEN` si se decidio dejar un aviso y no queda ninguno en disco (`MarkerOnDisk.NOT_PERSISTED`:
    disco lleno, ilegible, tipo desconocido, no es fichero). Un confirmado valido ya existente
    (`MarkerOnDisk.ALREADY_PRESENT`) es benigno: el aviso esta, y no se avisa de mas en una segunda restauracion.

    Esta funcion NO garantiza por si sola que no propaga: solo atrapa las clases que conoce. La garantia la impone
    `_settle_purge_pending_marker`, que la envuelve. Si no se puede comparar (marca ilegible o con fecha futura,
    fecha de la copia ilegible o error de E/S) no se sabe si hubo un purgado posterior a la copia: se registra y se
    escribe el aviso de «no se pudo determinar», que NO ordena borrar. Callar incumpliria la obligacion de avisar;
    el texto prescriptivo empujaria a un borrado de toda la instancia a ciegas.

    Precedencia si ya hay un marcador (la decide el modulo del marcador): un «no determinado» existente se
    sustituye por CUALQUIER aviso nuevo; un confirmado existente y uno de tipo desconocido no se pisan. Esos casos
    y toda supresion los registra el propio modulo; aqui no se borra nada: no se sabe si el existente sigue vigente.
    """
    try:
        backup_started = datetime.fromisoformat(backup_started_at)
        if backup_started.tzinfo is None:
            raise ValueError("la fecha de la copia no lleva zona horaria")  # compararla con una aware lanzaria
    except ValueError as error:
        return _write_undetermined(
            instance_directory, "la fecha de la copia restaurada no se pudo leer", None, error
        )
    if backup_started > datetime.now(UTC) + FUTURE_CLOCK_SLACK:
        return _write_undetermined(
            instance_directory, "la fecha de la copia restaurada es futura (reloj adelantado al tomarla)", None, None
        )
    try:
        last_purge = read_last_purge_watermark(instance_directory)
    except UnreadableWatermarkError as error:
        return _write_undetermined(instance_directory, str(error), backup_started, error)
    except OSError as error:
        reason = f"no se pudo leer la marca de agua del ultimo purgado ({type(error).__name__})"
        return _write_undetermined(instance_directory, reason, backup_started, error)
    if last_purge is None:
        # Nunca se purgo, o el fichero de la marca de agua se perdio (volumen recreado, borrado a mano): desde aqui
        # no se distinguen. Borrar es la accion destructiva y exige SABER; no saber no puede borrar. Tampoco se
        # escribe nada (una instancia nueva restaurada daria un aviso en TODA restauracion): se deja el marcador
        # como esta. El coste es que un aviso rancio de una restauracion anterior sobrevive hasta `purge-data`.
        logger.info("restauracion: no hay marca de agua del ultimo purgado; el aviso de purgado se deja como esta")
        return PurgeNoticeStatus.SETTLED
    if last_purge > backup_started:
        written = write_purge_pending_marker(
            instance_directory, backup_taken_at=backup_started, last_purge_at=last_purge
        )
        if written is not MarkerOnDisk.NOT_PERSISTED:
            logger.warning(
                "restauracion: la copia es anterior al ultimo purgado de Last.fm; aviso %s, ejecuta `%s`",
                "escrito" if written is MarkerOnDisk.WRITTEN else "ya en disco",
                PURGE_COMMAND,
            )
            return PurgeNoticeStatus.SETTLED
        logger.warning(
            "restauracion: la copia es anterior al ultimo purgado de Last.fm; aviso NO escrito (el motivo esta "
            "en el registro lastfm.purge_pending_marker); ejecuta `%s`",
            PURGE_COMMAND,
        )
        return PurgeNoticeStatus.NOT_WRITTEN
    clear_purge_pending_marker(instance_directory)
    return PurgeNoticeStatus.SETTLED


def _write_undetermined(
    instance_directory: Path, reason: str, backup_taken_at: datetime | None, error: Exception | None
) -> PurgeNoticeStatus:
    # Se registra DESPUES de intentarlo y segun el resultado: el aviso puede suprimirse (ya habia un confirmado) o
    # fallar, y un registro que afirmara «se escribe» antes de saberlo mentiria. El detalle (escrito, sustituido,
    # suprimido, fallido) lo registra el modulo del marcador. Sólo la clase del error: un OSError puede llevar rutas.
    written = write_purge_undetermined_marker(instance_directory, reason=reason, backup_taken_at=backup_taken_at)
    logger.error(
        "restauracion: no se pudo comparar el ultimo purgado de Last.fm con la copia (%s); aviso de «no se pudo "
        "determinar» %s",
        type(error).__name__ if error is not None else "fecha de la copia implausible",
        "NO escrito (el motivo esta en el registro lastfm.purge_pending_marker)"
        if written is MarkerOnDisk.NOT_PERSISTED
        else "escrito" if written is MarkerOnDisk.WRITTEN else "ya en disco (benigno: el confirmado existente manda)",
    )
    return PurgeNoticeStatus.NOT_WRITTEN if written is MarkerOnDisk.NOT_PERSISTED else PurgeNoticeStatus.SETTLED


def restore_files(plan: RestorePlan, *, media_root: Path, artwork_root: Path) -> RestoredFiles:
    """Sobrescribe, sin borrar nada, los tres conjuntos de la copia en sus volumenes."""
    return RestoredFiles(
        media=_restore_tree(plan.media_directory, media_root),
        artwork=_restore_tree(plan.artwork_directory, artwork_root),
        avatars=_restore_tree(plan.avatars_directory, artwork_root / AVATARS_SET_NAME),
    )


def _restore_tree(source_root: Path, target_root: Path) -> int:
    """Un conjunto ausente en la copia son cero ficheros, no un error (hoy `avatars` esta vacio)."""
    if not source_root.is_dir():
        return 0

    def fail_walk(error: OSError) -> None:
        raise BackupError(f"no se pudo recorrer {error.filename}") from error

    restored = 0
    for directory_name, directory_names, file_names in os.walk(source_root, followlinks=False, onerror=fail_walk):
        directory = Path(directory_name)
        for name in directory_names + file_names:
            if (directory / name).is_symlink():
                raise BackupError(f"enlace simbolico en la copia: {directory / name}")
        relative_parts = directory.relative_to(source_root).parts
        # Los directorios intermedios se crean nivel a nivel, incluida la propia raiz: `parents=True` los dejaria 0755.
        make_directories(target_root.parent, (target_root.name,))
        target_directory = make_directories(target_root, relative_parts)
        for file_name in sorted(file_names):
            _overwrite_file(directory / file_name, target_directory / file_name)
            restored += 1
    return restored


def _overwrite_file(source: Path, target: Path) -> None:
    """Borra el destino y lo crea con `O_EXCL` y 0600, en vez de `O_TRUNC` + `chmod`.

    Con `O_TRUNC` un fichero preexistente conserva su modo (644 hoy) y hace falta un `fchmod` aparte, que no
    existe en Windows y deja una ventana legible. Con `unlink` + `O_EXCL` el modo es 0600 desde el primer byte
    y el fichero nuevo es siempre el que creamos nosotros. Una restauracion interrumpida se repite entera.
    """
    try:
        target.unlink(missing_ok=True)
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), FILE_MODE)
        with os.fdopen(descriptor, "wb") as target_file, source.open("rb") as source_file:
            shutil.copyfileobj(source_file, target_file, COPY_CHUNK_BYTES)
    except OSError as error:
        raise BackupError(f"no se pudo restaurar {target}") from error


__all__ = [
    "PurgeNoticeStatus",
    "RestoreResult",
    "RestoredFiles",
    "build_pg_restore_argv",
    "build_pg_restore_env",
    "restore_backup",
    "restore_files",
]
