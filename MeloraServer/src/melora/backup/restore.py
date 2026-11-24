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
    `NOT_WRITTEN`: NO se pudo determinar si hubo un purgado posterior y el aviso de «no se pudo determinar» no
    quedo en disco (o lo suprimio un fichero ajeno). Es un hecho incierto: el texto es condicional.
    `OWED_NOT_WRITTEN`: se COMPROBO que el purgado se debe (marca de agua posterior a la copia) y el aviso
    confirmado NO quedo en disco. Es un hecho cierto: el texto no lleva condicional.
    `NO_WATERMARK`: no hay marca de agua; el marcador se deja como esta. Sale 0, pero no en silencio.
    `ASSUMED_AFTER_PURGE`: la copia se dio por posterior al ultimo purgado SEGUN SU PROPIA fecha declarada. No es un
    hecho comprobado (ver `_compare_purge_and_settle_marker`): el texto es condicional. Sale 0 y no en silencio.
    `NOTICE_WRITTEN`: se COMPROBO que el purgado se debe y el aviso confirmado quedo (o ya estaba) en disco. Es una
    tarea pendiente anotada, no una duda: el texto afirma el hecho con su fecha y dice que esta anotado. Sale 0 (la
    restauracion fue bien y no hay nada que reintentar; NO subirlo): pero nadie lee el fichero del aviso, asi que
    la terminal lo dice. `SETTLED` queda para «no hay nada que decir» y la rama de produccion ya no lo devuelve.
    `UNDETERMINED_NOTICE_LEFT`: no se pudo determinar, pero el aviso de «no se pudo determinar» quedo (o ya habia
    un confirmado). El aviso en disco no lo lee nadie, asi que la terminal lo dice. Sale 0: el aviso esta dejado.

    Criterio: una rama que afecta a una obligacion de los ToS no puede terminar sin que el operador vea algo.
    """

    SETTLED = "settled"
    NOTICE_WRITTEN = "notice-written"
    ASSUMED_AFTER_PURGE = "assumed-after-purge"
    UNDETERMINED_NOTICE_LEFT = "undetermined-notice-left"
    FAILED = "failed"
    NOT_WRITTEN = "not-written"
    OWED_NOT_WRITTEN = "owed-not-written"
    NO_WATERMARK = "no-watermark"


@dataclass(frozen=True, slots=True)
class PurgeNoticeOutcome:
    """Estado del aviso y, para `OWED_NOT_WRITTEN`, las dos fechas que lo justifican."""

    status: PurgeNoticeStatus
    backup_taken_at: datetime | None = None
    last_purge_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class RestoreResult:
    plan: RestorePlan
    files: RestoredFiles
    purge_notice: PurgeNoticeStatus = PurgeNoticeStatus.SETTLED
    purge_backup_taken_at: datetime | None = None
    purge_last_purge_at: datetime | None = None


# Estados que obligan a salir con codigo 3: el operador tiene algo que hacer o que comprobar.
UNSETTLED_NOTICE_STATUSES = frozenset(
    {PurgeNoticeStatus.FAILED, PurgeNoticeStatus.NOT_WRITTEN, PurgeNoticeStatus.OWED_NOT_WRITTEN}
)


class RestoreFilesFailedWithNoticeError(BackupError):
    """Los ficheros fallaron con la base ya restaurada Y la obligacion de purgado sin dejar en disco.

    Es el peor estado posible. El CLI lo distingue de un `BackupError` corriente para salir 3 y no 1: con 1 («fallo
    repetible») un envoltorio que reintente ante ≠0 repetiria una restauracion destructiva, y aqui lo urgente es
    ejecutar `purge-data`, no repetir.
    """


def purge_notice_message(
    status: PurgeNoticeStatus, backup_taken_at: datetime | None, last_purge_at: datetime | None
) -> str | None:
    """Texto para el operador, o `None` si no hay nada que decir. Lo usan el CLI y el error de ficheros.

    Solo `OWED_NOT_WRITTEN` habla sin condicional, porque es el unico estado en que el hecho esta comprobado.
    Solo `SETTLED` devuelve `None`: es el unico en que el aviso confirmado quedo en disco o ya estaba.
    """
    if status is PurgeNoticeStatus.NOTICE_WRITTEN:
        return (
            f"Pendiente anotado: la copia (tomada el {_format_moment(backup_taken_at)}) es anterior a un purgado de "
            f"Last.fm del {_format_moment(last_purge_at)}, así que sus cachés de Last.fm pueden contener datos ya "
            f"purgados. El aviso quedó registrado en disco; ejecuta `{PURGE_COMMAND}` para cerrarlo."
        )
    if status is PurgeNoticeStatus.ASSUMED_AFTER_PURGE:
        return (
            f"Aviso: la copia se dio por posterior al último purgado de Last.fm ({_format_moment(last_purge_at)}) "
            f"según la fecha que declara la propia copia ({_format_moment(backup_taken_at)}), así que no se dejó "
            "aviso de purgado. Esa fecha la escribió el servidor al tomarla: si su reloj iba adelantado, la copia "
            "pudo ser anterior al purgado y las cachés de Last.fm restauradas pueden contener datos ya purgados. "
            f"Si lo dudas, valora ejecutar `{PURGE_COMMAND}`."
        )
    if status is PurgeNoticeStatus.UNDETERMINED_NOTICE_LEFT:
        return (
            "Aviso: no se pudo comprobar si la copia es anterior al último purgado de Last.fm. Se dejó en disco un "
            "aviso de purgado «no determinado», pero ningún proceso se lo muestra a nadie: si hubo un purgado "
            "posterior a la copia, las cachés de Last.fm restauradas pueden contener datos ya purgados. Revisa el "
            f"registro y valora ejecutar `{PURGE_COMMAND}`."
        )
    if status is PurgeNoticeStatus.OWED_NOT_WRITTEN:
        return (
            f"ATENCIÓN: la copia (tomada el {_format_moment(backup_taken_at)}) es anterior a un purgado de Last.fm "
            f"del {_format_moment(last_purge_at)}: el purgado ESTÁ PENDIENTE y el aviso NO quedó en disco. "
            f"Ejecuta `{PURGE_COMMAND}`."
        )
    if status in (PurgeNoticeStatus.FAILED, PurgeNoticeStatus.NOT_WRITTEN):
        return (
            "ATENCIÓN: no se pudo comprobar ni dejar con seguridad el aviso de purgado de Last.fm. Si hubo un "
            "purgado posterior a la copia, las cachés de Last.fm restauradas pueden contener datos ya purgados: "
            f"revisa el registro y, si es el caso, ejecuta `{PURGE_COMMAND}`."
        )
    if status is PurgeNoticeStatus.NO_WATERMARK:
        return (
            "Aviso: esta instancia no tiene marca de agua del último purgado de Last.fm, así que no se pudo "
            "comparar con la copia y el aviso de purgado se dejó como estaba. Si alguna vez purgaste datos de "
            f"Last.fm en esta instancia, valora ejecutar `{PURGE_COMMAND}`."
        )
    return None


def _format_moment(moment: datetime | None) -> str:
    return moment.isoformat() if moment is not None else "fecha desconocida"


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
    # Las raices se resuelven ANTES de S1 y de `pg_restore`: `load_artwork_root` lanza `ConfigurationError`, que no
    # es `BackupError` ni `OSError`, y resuelto despues del aviso se llevaria por delante el `ATENCION` con la base
    # ya restaurada. Fallar aqui no toca nada y el CLI ya atrapa `ConfigurationError`.
    resolved_media_root = media_root or DEFAULT_MEDIA_ROOT
    resolved_artwork_root = artwork_root or load_artwork_root()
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
    outcome = await asyncio.to_thread(_settle_purge_pending_marker, state_directory, plan.manifest.started_at)

    try:
        files = await asyncio.to_thread(
            restore_files, plan, media_root=resolved_media_root, artwork_root=resolved_artwork_root
        )
    except (BackupError, OSError) as error:
        # Si el aviso no quedo bien y los ficheros fallan, no hay `RestoreResult` que lo lleve: viaja en el error
        # para que la terminal lo diga. Un `OSError` suelto (p. ej. de `make_directories`) tambien se convierte,
        # porque el CLI solo atrapa `BackupError`.
        detail = str(error) if isinstance(error, BackupError) else f"no se pudieron restaurar los ficheros ({type(error).__name__})"
        notice_message = purge_notice_message(outcome.status, outcome.backup_taken_at, outcome.last_purge_at)
        if notice_message is not None:
            detail += f"; {notice_message}"
        if outcome.status in UNSETTLED_NOTICE_STATUSES:
            raise RestoreFilesFailedWithNoticeError(detail) from error
        raise BackupError(detail) from error
    return RestoreResult(
        plan=plan,
        files=files,
        purge_notice=outcome.status,
        purge_backup_taken_at=outcome.backup_taken_at,
        purge_last_purge_at=outcome.last_purge_at,
    )


def _settle_purge_pending_marker(instance_directory: Path, backup_started_at: str) -> PurgeNoticeOutcome:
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
        return PurgeNoticeOutcome(PurgeNoticeStatus.FAILED)


def _compare_purge_and_settle_marker(instance_directory: Path, backup_started_at: str) -> PurgeNoticeOutcome:
    """Deja el marcador de «purgado de Last.fm pendiente» cierto para la copia que acaba de restaurarse.

    UNA RESTAURACION NUNCA BORRA EL MARCADOR, en ninguna rama. Borrar es la accion destructiva y exige SABER, y la
    restauracion no puede saber: toda su evidencia sobre las fechas sale de la copia, que es un limite de confianza
    (una copia tomada con el reloj adelantado es coherente consigo misma y la validacion no la caza; una guarda de
    plausibilidad solo protege mientras esa fecha siga siendo futura). Quien SI sabe es `melora lastfm purge-data`,
    que borra el marcador al terminar (`lastfm/instance_purge.py`). Coste aceptado y uniforme: un aviso de una
    restauracion anterior sobrevive hasta que se ejecute `purge-data`, tambien cuando la copia nueva es posterior
    al ultimo purgado y tambien cuando no hay marca de agua.

    Se compara con `started_at` y NO con `finished_at`: el volcado toma su instantanea al empezar, y `finished_at`
    se toma despues de copiar los ficheros, asi que un purgado confirmado durante la copia parecería anterior a ella
    aunque el volcado si lleve las cachés.

    La guarda de plausibilidad (fecha de la copia posterior a ahora + `FUTURE_CLOCK_SLACK`) ya no protege ningun
    borrado: sirve para que una fecha absurda de un «no se pudo determinar» escrito en vez de no decir nada. Una
    copia con fecha futura es coherente consigo misma, asi que `validate_backup` no la caza; endurecer esa
    validacion dejaria irrestaurable una copia real.

    Marca de agua ausente (`None`): no escribe, el marcador queda como esta, pero NO en silencio: devuelve
    `NO_WATERMARK`, se registra con `warning` y el CLI imprime una linea informativa. Un fichero perdido no se
    distingue de «nunca se purgo», y escribir el aviso en toda restauracion lo daria en toda instancia nueva.

    Marca de agua anterior o igual a la copia: no hay purgado posterior comprobado; el marcador queda como esta.

    Devuelve `OWED_NOT_WRITTEN` (con las dos fechas) si el purgado se comprobo como debido y el aviso confirmado no
    queda en disco (`MarkerOnDisk.NOT_PERSISTED`: disco lleno, ilegible, tipo desconocido, no es fichero), y
    `NOT_WRITTEN` solo cuando no se pudo determinar nada. Un confirmado valido ya existente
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
        # no se distinguen. No se escribe nada (una instancia nueva restaurada daria un aviso en TODA restauracion),
        # pero `warning` y no `info`: con `MELORA_LOG_LEVEL=WARNING` un `info` no se emitiria y nadie se enteraria.
        logger.warning(
            "restauracion: no hay marca de agua del ultimo purgado de Last.fm; el aviso de purgado se deja como "
            "esta. Si esta instancia purgo alguna vez datos de Last.fm, valora ejecutar `%s`",
            PURGE_COMMAND,
        )
        return PurgeNoticeOutcome(PurgeNoticeStatus.NO_WATERMARK)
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
            return PurgeNoticeOutcome(PurgeNoticeStatus.NOTICE_WRITTEN, backup_started, last_purge)
        logger.error(
            "restauracion: la copia es anterior al ultimo purgado de Last.fm: el purgado esta PENDIENTE y el aviso "
            "NO quedo en disco (el motivo esta en el registro lastfm.purge_pending_marker); ejecuta `%s`",
            PURGE_COMMAND,
        )
        return PurgeNoticeOutcome(PurgeNoticeStatus.OWED_NOT_WRITTEN, backup_started, last_purge)
    # Rama final: «posterior o igual» SOLO segun la fecha que declara la copia, que no es verificable (reloj del
    # servidor adelantado al tomarla: nombre y manifiesto coherentes, y un purgado real posterior al volcado parece
    # anterior). No se escribe marcador ni se borra nada, pero tampoco se calla: una rama que afecta a una obligacion
    # de los ToS no termina sin que el operador vea algo. MEDIDA PROVISIONAL: la definitiva es que `purge-data`
    # grabe un recibo en la base ademas de la marca de agua; «la marca dice purgado en P» + «la base restaurada no
    # trae el recibo de P» probaria que la copia es anterior sin depender de ningun reloj.
    logger.warning(
        "restauracion: la copia se dio por posterior al ultimo purgado de Last.fm segun su propia fecha declarada; "
        "no es un hecho comprobado (si el reloj del servidor iba adelantado al tomarla, puede ser anterior). "
        "Valora ejecutar `%s`",
        PURGE_COMMAND,
    )
    return PurgeNoticeOutcome(PurgeNoticeStatus.ASSUMED_AFTER_PURGE, backup_started, last_purge)


def _write_undetermined(
    instance_directory: Path, reason: str, backup_taken_at: datetime | None, error: Exception | None
) -> PurgeNoticeOutcome:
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
    if written is MarkerOnDisk.NOT_PERSISTED:
        return PurgeNoticeOutcome(PurgeNoticeStatus.NOT_WRITTEN)
    # El aviso quedo (o ya habia un confirmado), pero el del disco no lo lee nadie: la terminal lo tiene que decir.
    return PurgeNoticeOutcome(PurgeNoticeStatus.UNDETERMINED_NOTICE_LEFT)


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
    "UNSETTLED_NOTICE_STATUSES",
    "PurgeNoticeOutcome",
    "PurgeNoticeStatus",
    "RestoreFilesFailedWithNoticeError",
    "RestoreResult",
    "RestoredFiles",
    "build_pg_restore_argv",
    "build_pg_restore_env",
    "purge_notice_message",
    "restore_backup",
    "restore_files",
]
