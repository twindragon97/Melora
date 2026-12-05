"""Volcado de la base de datos dentro de una instantanea coherente (M25 P2b-3, ADR-0044 §4).

Una sola transaccion `REPEATABLE READ` del rol de solo lectura exporta la instantanea, los cuatro lectores
(espejo, version de esquema, versiones de claves) leen en ELLA, y `pg_dump --snapshot` corre mientras sigue
abierta: una instantanea exportada solo vale mientras viva la transaccion que la exporto.

Reglas que son codigo:

- La contrasena viaja solo en `PGPASSWORD` de un entorno minimo, nunca en `argv`.
- Un `pg_dump` con codigo de salida distinto de 0 deja el directorio en `.partial` y NO lo renombra.
- Una copia es buena si y solo si su directorio no acaba en `.partial` y su `manifest.json` valida; el manifiesto
  se escribe el ultimo y el renombrado, tras el.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import threading
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.tombstone import read_tombstone_key_versions_on
# Reexportado a proposito: `BackupError` se importaba de aqui antes de mudarse a `errors.py`.
from melora.backup.errors import BackupError
from melora.backup.file_copy import CopiedFiles, copy_backup_files
from melora.backup.manifest import (
    BackupManifest,
    DatabaseSection,
    KeyringSection,
    _fsync_directory,
    write_manifest_atomically,
)
from melora.data.keyring_check import read_key_versions_in_use_on
from melora.data.schema_version import read_schema_version_on
from melora.media.playable_assets import read_available_storage_refs_on
from melora.media.servable_audio import resolve_storage_path
from melora.data.engine import create_app_engine
from melora.platform.config import Settings, security_journal_directory
from melora.platform.keyring import Keyring
from melora.platform.security_journal.export import JournalExport, export_journal
from melora.platform.security_journal.startup import (
    FlushOutcome,
    JournalWindowMismatch,
    default_checkpoint_file,
    flush_and_checkpoint_outcome,
    read_appended_ceiling_bounded,
    read_mirror_state_on,
    verify_window_against_mirror,
)
from melora.platform.security_journal.writer import (
    JournalCorrupt,
    JournalUnavailable,
    journal_path,
    read_journal_line_hashes,
)

logger = logging.getLogger(__name__)

DUMP_FILE_NAME = "database.dump"
DUMP_FORMAT = "custom"
PARTIAL_SUFFIX = ".partial"
#: Subdirectorio de la copia donde `file_copy` deja los medios, con la misma estructura que `storage_ref`.
MEDIA_SET_NAME = "media"
# Cuatro listas crecen con la biblioteca (desaparecidos de los tres conjuntos y activos que faltan). 128 KiB cada una
# son 512 KiB como mucho: la mitad del tope de lectura del manifiesto (`MANIFEST_READ_LIMIT`), con holgura para el resto.
_LISTING_BUDGET_BYTES = 128 * 1024
# Sangria (indent=2, hasta 8 espacios), coma y salto de linea que anade cada entrada al serializar; se cuenta por exceso.
_LISTING_ENTRY_OVERHEAD_BYTES = 16
TIMESTAMP_FORMAT = "%Y%m%dT%H%M%SZ"


def parse_backup_mark(name: str) -> datetime | None:
    """El instante (UTC) de una marca canonica de copia, o `None` si `name` no lo es.

    `strptime` acepta campos sin ceros a la izquierda (`2026101T030000Z` se lee como 2026-10-01), asi que ademas
    de parsear se exige que la marca se vuelva a escribir identica: solo existe una forma de nombrar cada instante.
    """
    try:
        parsed = datetime.strptime(name, TIMESTAMP_FORMAT)
    except ValueError:
        return None
    if parsed.strftime(TIMESTAMP_FORMAT) != name:
        return None
    return parsed.replace(tzinfo=UTC)


#: Formato de `started_at`/`finished_at` del manifiesto. Su único dueño es este módulo: la retención lo importa, y
#: si divergieran ninguna copia contaría como buena (sin rotación, sin origen de enlaces y sin aviso).
MANIFEST_INSTANT_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
DEFAULT_PG_DUMP_TIMEOUT_SECONDS = 3600.0
VERSION_PROBE_TIMEOUT_SECONDS = 30.0

#: D-389 y D-390: la estructura se conserva, las filas no (`m25-backup.md`, «Que NO lleva el volcado»).
EXCLUDED_TABLE_DATA = (
    "public.session",
    "public.refresh_token",
    "public.credential_reset",
    "public.invitation",
    "public.lastfm_link_pending",
)

_DATA_ROOT = PurePosixPath("/data")
_STDERR_LIMIT = 2000
_HASH_CHUNK = 1024 * 1024
_SAFE_COMPONENT = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9._-]+$")


def is_safe_instance_id(instance_id: str) -> bool:
    """Si `instance_id` puede componerse como UN componente de ruta bajo la raiz de copias.

    El identificador sale de la base y se concatena a una ruta: esta es la unica comprobacion, y todo sitio que
    componga una ruta con un `instance_id` leido de la base debe llamarla (se localizan buscando sus llamadas, no
    enumerandolas aqui: una lista escrita en un docstring queda obsoleta en cuanto se anade un lector). Rechaza `.`, `..`, vacio, separadores, nulo y no ASCII.
    """
    return _SAFE_COMPONENT.fullmatch(instance_id) is not None


#: Cabecera del formato *custom* de `pg_dump`, verificada con el binario real. Publica: la usan el volcado y la
#: validacion previa a una restauracion, que son dos modulos.
DUMP_MAGIC = b"PGDMP"
_DIRECTORY_MODE = 0o700
_FILE_MODE = 0o600
_O_BINARY = getattr(os, "O_BINARY", 0)




@dataclass(frozen=True, slots=True)
class DatabaseBackupResult:
    directory: Path
    manifest: BackupManifest


def validate_backup_root(root: str | Path) -> Path:
    """Ruta absoluta, fuera de `/data` y escribible. Falla antes de escribir nada."""
    raw = str(root)
    if not (PurePosixPath(raw).is_absolute() or PureWindowsPath(raw).is_absolute()):
        raise BackupError(f"el destino de las copias debe ser una ruta absoluta: {raw!r}")
    path = Path(raw)
    for candidate in (PurePosixPath(path.as_posix()), PurePosixPath(path.resolve().as_posix())):
        if candidate == _DATA_ROOT or _DATA_ROOT in candidate.parents:
            raise BackupError(f"el destino {raw!r} esta dentro de /data: una restauracion lo barreria")
    try:
        # `parents=True` aplica `mode` solo al ultimo componente: los intermedios que falten nacen con el umask.
        path.mkdir(mode=_DIRECTORY_MODE, parents=True, exist_ok=True)
    except OSError as error:
        raise BackupError(f"no se puede crear el destino {raw!r}: {error}") from error
    if not os.access(path, os.W_OK | os.X_OK):
        raise BackupError(f"el destino {raw!r} no es escribible")
    return path


def build_pg_dump_argv(executable: str, settings: Settings, snapshot_id: str, dump_file: Path) -> list[str]:
    """Argumentos de `pg_dump`. La contrasena NO esta aqui: va en `PGPASSWORD` (ver `build_pg_dump_env`)."""
    return [
        executable,
        "-Fc",
        f"--snapshot={snapshot_id}",
        "--no-password",
        "-h",
        settings.db_host,
        "-p",
        str(settings.db_port),
        "-U",
        settings.db_backup.user,
        "-d",
        settings.db_name,
        "-f",
        str(dump_file),
        *(f"--exclude-table-data={table}" for table in EXCLUDED_TABLE_DATA),
    ]


def build_pg_dump_env(settings: Settings | None) -> dict[str, str]:
    """Entorno minimo del subproceso: nada del entorno del proceso salvo lo imprescindible para ejecutar."""
    environment = {name: os.environ[name] for name in ("PATH", "SYSTEMROOT") if name in os.environ}
    if settings is not None:
        password = settings.db_backup.password
        if password is None:
            raise BackupError("falta la contrasena del rol de copia")
        environment["PGPASSWORD"] = password
    return environment


async def read_pg_dump_version(executable: str) -> str:
    code, stdout, stderr = await _run([executable, "--version"], build_pg_dump_env(None), VERSION_PROBE_TIMEOUT_SECONDS)
    if code != 0:
        raise BackupError(f"`pg_dump --version` salio con {code}: {_clip(stderr)}")
    version = stdout.decode("utf-8", "replace").strip()
    if not version:
        raise BackupError("`pg_dump --version` no devolvio nada")
    return version


@dataclass(frozen=True, slots=True)
class DumpedDatabase:
    """Lo que la finalizacion necesita del volcado: el directorio sigue en `.partial` y sin manifiesto."""

    partial_dir: Path
    instance_dir: Path
    started: datetime
    instance_id: str
    alembic_revision: str
    journal_generation: int
    key_versions: tuple[int, ...]
    digest_key_versions: tuple[int, ...]
    server_version: str
    pg_dump_version: str
    dump_sha256: str
    dump_bytes: int
    #: `storage_ref` de los `audio_asset` `available` EN la instantanea, para compararlos con la copia de ficheros.
    available_storage_refs: tuple[str, ...] = ()


async def create_database_backup(
    settings: Settings,
    keyring: Keyring,
    *,
    engine: AsyncEngine | None = None,
    pg_dump_executable: str = "pg_dump",
    pg_dump_timeout_seconds: float = DEFAULT_PG_DUMP_TIMEOUT_SECONDS,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    media_root: Path | None = None,
    artwork_root: Path | None = None,
    copy_files: Callable[..., Any] | None = None,
    flush_journal: Callable[[Settings, Keyring], Awaitable[FlushOutcome]] | None = None,
    export_journal_file: Callable[..., JournalExport] | None = None,
) -> DatabaseBackupResult:
    """Vaciar diario -> volcado -> copia de ficheros -> exportar diario -> manifiesto (m25-backup.md).

    El manifiesto es lo ultimo que se escribe. El vaciado va ANTES del volcado para que este lleve el espejo ya
    marcado; si falla, la copia falla sin crear ningun `.partial` (fail closed: una copia que omite entradas del
    diario de seguridad es peor que no tenerla). Si la copia de ficheros o la exportacion fallan, el directorio
    se queda en `.partial`. No se finge atomicidad: entre vaciado y exportacion pueden anexarse lineas, asi que
    `database.journal_generation` y `journal_export.last_generation` pueden diferir (lo reconcilia P4).
    `media_root`, `artwork_root`, `copy_files`, `flush_journal` y `export_journal_file` existen para probar.
    """
    # Diferidos solo estos dos: traen configuracion y rutas del despliegue, no hay ciclo que romper.
    from melora.media.servable_audio import DEFAULT_MEDIA_ROOT
    from melora.platform.config import load_artwork_root

    outcome = await (flush_journal or flush_journal_with_write_engine)(settings, keyring)
    dumped = await dump_database(
        settings,
        engine=engine,
        pg_dump_executable=pg_dump_executable,
        pg_dump_timeout_seconds=pg_dump_timeout_seconds,
        clock=clock,
    )
    # Fuera de la transaccion de la instantanea: aqui ya no hay nada que mantener abierto mientras se lee disco.
    link_from = await _find_link_source(dumped.partial_dir.parent)
    copied = await copy_files_in_thread(
        copy_files or copy_backup_files,
        media_root=media_root or DEFAULT_MEDIA_ROOT,
        artwork_root=artwork_root or load_artwork_root(),
        destination=dumped.partial_dir,
        link_from=link_from,
    )
    missing = await asyncio.to_thread(
        find_missing_available_assets, dumped.available_storage_refs, dumped.partial_dir / MEDIA_SET_NAME
    )
    # Se lee ANTES de exportar: un anexo concurrente posterior a la exportacion no es una linea perdida.
    appended_before_export = await read_appended_ceiling(settings, engine)
    exported = await asyncio.to_thread(
        export_journal_file or export_journal, security_journal_directory(), dumped.partial_dir, keyring,
        dumped.instance_id,
    )
    # El veredicto del vaciado se obtuvo bajo un cerrojo ya soltado y `export_journal` firma con otro: en el hueco
    # (minutos de volcado y copia) el fichero pudo reescribirse con la cadena recalculada. Se vuelve a comprobar
    # sobre la COPIA, que es lo que el MAC avala, antes de dar la copia por buena.
    await verify_exported_journal(
        settings, engine, dumped.partial_dir / exported.file, exported, outcome.attested, dumped.instance_id,
        appended_before_export=appended_before_export,
    )
    return finalize_backup(
        with_journal_key_version(dumped, exported),
        files=build_files_block(copied, missing),
        journal_export=build_journal_export_block(exported),
        clock=clock,
    )


async def _find_link_source(instance_dir: Path) -> Path | None:
    """Ultima copia buena de la que enlazar. Enlazar solo ahorra espacio: si buscarla falla, se copia sin enlazar."""
    # Diferido: `retention` importa `TIMESTAMP_FORMAT` de este modulo, y un import al nivel del modulo seria circular.
    from melora.backup.retention import latest_good_backup

    try:
        return await asyncio.to_thread(latest_good_backup, instance_dir)
    except Exception as error:  # noqa: BLE001 - cualquier fallo aqui cuesta espacio, nunca la copia
        logger.warning("No se pudo buscar la copia anterior para enlazar (%s); se copia sin enlazar", type(error).__name__)
        return None


async def read_appended_ceiling(settings: Settings, engine: AsyncEngine | None) -> int | None:
    """Mayor `generation` que el espejo da por anexada ahora mismo (`None` si nunca se anexo nada)."""
    owned_engine = engine is None
    if engine is None:
        engine = create_async_engine(settings.backup_database_url, poolclass=NullPool, hide_parameters=True)
    try:
        return await read_appended_ceiling_bounded(engine)
    except (OSError, SQLAlchemyError) as error:
        raise BackupError(f"no se pudo leer el espejo del diario antes de exportar ({type(error).__name__})") from error
    finally:
        if owned_engine:
            await engine.dispose()


async def verify_exported_journal(
    settings: Settings,
    engine: AsyncEngine | None,
    exported_file: Path,
    exported: JournalExport,
    attested: tuple[int, str] | None,
    instance_id: str,
    appended_before_export: int | None,
) -> None:
    """Contrasta el diario YA copiado con lo que el vaciado avalo. `BackupError` si algo no cuadra.

    - Con pareja `(G, sha)`: la linea G de la copia conserva ese sha y el tramo `(G, ultima]` pasa
      `verify_window_against_mirror`, el mismo contraste por filas del arranque y del avance del checkpoint.
    - Sin pareja (checkpoint ausente: instancia nueva, o inverificable) no se exige lo que no existe, pero tampoco
      se firma sin contraste: se contrasta TODO el diario `(0, ultima]` contra las filas del espejo. Es mas caro
      y mas estricto, y evita que «no hay checkpoint» sea la puerta por la que se firma una cadena recalculada.

    `appended_before_export` es obligatorio a proposito: `None` significa «el espejo nunca anexo nada», no «sin
    comprobacion», y que no tenga valor por omision hace que un llamador que lo olvide rompa en la llamada.
    """
    after = 0 if attested is None else attested[0]
    if exported.last_generation < after:
        raise BackupError("el diario exportado llega por debajo de la generacion que el checkpoint avalo")
    if appended_before_export is not None and exported.last_generation < appended_before_export:
        # Mismo contraste que el arranque y el vaciado: al diario le faltan lineas que el espejo ya daba por
        # anexadas cuando empezo la exportacion. Cubre el truncado entre G y esa generacion, que la ventana no ve.
        raise BackupError(
            f"el diario exportado llega a la generacion {exported.last_generation} y el espejo ya daba por "
            f"anexada la {appended_before_export}; no se firma"
        )
    if attested is not None:
        try:
            hashes = await asyncio.to_thread(read_journal_line_hashes, exported_file, after, after)
        except (OSError, JournalCorrupt, JournalUnavailable) as error:
            raise BackupError(f"no se pudo leer el diario exportado ({type(error).__name__})") from error
        if hashes.get(after) != attested[1]:
            raise BackupError(
                f"la linea {after} del diario exportado ya no coincide con la que avalo el checkpoint; no se firma"
            )
    owned_engine = engine is None
    if engine is None:
        engine = create_async_engine(settings.backup_database_url, poolclass=NullPool, hide_parameters=True)
    try:
        await verify_window_against_mirror(
            engine, instance_id, after, exported.last_generation,
            lambda first, last: read_journal_line_hashes(exported_file, first, last),
        )
    except JournalWindowMismatch as error:
        raise BackupError(f"el diario exportado contradice el espejo: {error}; no se firma") from error
    except (OSError, SQLAlchemyError, JournalCorrupt, JournalUnavailable) as error:
        # `TimeoutError` es `OSError`; `DBAPIError` (vencimiento del servidor) es `SQLAlchemyError`.
        raise BackupError(f"no se pudo contrastar el diario exportado ({type(error).__name__})") from error
    finally:
        if owned_engine:
            await engine.dispose()


async def flush_journal_with_write_engine(settings: Settings, keyring: Keyring) -> FlushOutcome:
    """Vacia el diario con un motor que PUEDE escribir: `flush` marca `journaled_at` y el rol de copia es de lectura."""
    write_engine = create_app_engine(settings)
    try:
        outcome = await flush_and_checkpoint_outcome(
            write_engine, journal_path(security_journal_directory()), keyring, default_checkpoint_file()
        )
    except Exception as error:
        raise BackupError(f"no se pudo vaciar el diario de seguridad antes de la copia: {type(error).__name__}") from error
    finally:
        await write_engine.dispose()
    if not outcome.checkpoint_attests_tail:
        # El MAC de la exportacion hace de checkpoint en una maquina limpia (ADR-0044 §7.8): firmar una cola que el
        # checkpoint vigente acaba de rechazar envenenaria la propia copia. Se niega antes de exportar nada.
        raise BackupError(
            "el checkpoint del diario de seguridad no avala la cola actual del diario; no se exporta ni se firma"
        )
    return outcome


def build_journal_export_block(exported: JournalExport) -> dict[str, Any]:
    """Bloque `journal_export` del manifiesto: los siete campos de `JournalExport`, tal cual."""
    return {
        "file": exported.file,
        "sha256": exported.sha256,
        "lines": exported.lines,
        "last_generation": exported.last_generation,
        "last_sha256": exported.last_sha256,
        "key_version": exported.key_version,
        "mac": exported.mac,
    }


def with_journal_key_version(dumped: DumpedDatabase, exported: JournalExport) -> DumpedDatabase:
    """Anade la version con que se firmo el MAC a `key_versions_required` (ADR-0004 §6.1, regla 6).

    El conjunto es ordenado y sin repetidos: el lector del manifiesto rechaza lo contrario.
    """
    versions = tuple(sorted({*dumped.key_versions, exported.key_version}))
    return replace(dumped, key_versions=versions)


def find_missing_available_assets(storage_refs: Iterable[str], copied_media_dir: Path) -> list[str]:
    """Los `storage_ref` de la base cuyo fichero NO esta en la copia. Es informacion, no un fallo.

    Un `storage_ref` que no resuelve dentro de `copied_media_dir` (absoluto, con `..`, con `\\`, vacio) cuenta
    como que falta y no se mira: `resolve_storage_path` conserva las comprobaciones de las auditorias M17,
    incluida la final sobre la ruta resuelta, que es la que cubre Windows.
    """
    missing = []
    for storage_ref in storage_refs:
        path = resolve_storage_path(copied_media_dir, storage_ref)
        if path is None or not path.is_file():
            missing.append(storage_ref)
    return sorted(set(missing))


def build_files_block(copied: CopiedFiles, missing_available_assets: Iterable[str] = ()) -> dict[str, Any]:
    """Bloque `files` del manifiesto (`m25-backup.md`): los tres conjuntos siempre presentes, aunque vacios.

    `missing_available_assets` sale de comparar la base con la copia; no es `vanished` (ficheros que se vieron
    desaparecer al abrirlos): es mas fuerte y pilla tambien los que ya no estaban al empezar.
    """
    sets: dict[str, Any] = {}
    for name, counted in (("media", copied.media), ("artwork", copied.artwork), ("avatars", copied.avatars)):
        vanished, vanished_total = _bound_listing(counted.vanished)
        sets[name] = {
            "root": name,
            "files": counted.files,
            "bytes": counted.bytes,
            "vanished": vanished,
            "vanished_total": vanished_total,
            "vanished_truncated": len(vanished) < vanished_total,
        }
    missing, missing_total = _bound_listing(sorted(missing_available_assets))
    return {
        "sets": sets,
        "missing_available_assets": missing,
        "missing_available_assets_total": missing_total,
        "missing_available_assets_truncated": len(missing) < missing_total,
    }


def _bound_listing(entries: Iterable[str]) -> tuple[list[str], int]:
    """Los primeros `entries` que caben en `_LISTING_BUDGET_BYTES`, y el recuento TOTAL.

    El manifiesto tiene un tope de lectura y una copia que lo supere es irrestaurable. Estas listas son lo unico que
    crece con la biblioteca (con el volumen de medios desmontado la de desaparecidos lleva todos los refs), asi que
    se acotan por bytes y no por numero de entradas: un nombre largo no puede romper la cota. Lo que se pierde son
    los NOMBRES mas alla del presupuesto; el recuento total se conserva y el bloque declara el truncado.
    """
    kept: list[str] = []
    used = 0
    total = 0
    for entry in entries:
        total += 1
        used += len(json.dumps(entry)) + _LISTING_ENTRY_OVERHEAD_BYTES
        if used <= _LISTING_BUDGET_BYTES:
            kept.append(entry)
    return kept, total


async def copy_files_in_thread(copy: Callable[..., Any], **arguments: Any) -> Any:
    """Ejecuta la copia sincrona fuera del bucle de eventos y la detiene de verdad si la cancelan.

    Un hilo no se cancela: sin el evento seguiria escribiendo en el `.partial` cuando nadie espera el resultado.
    """
    stop = threading.Event()
    worker = asyncio.ensure_future(asyncio.to_thread(copy, should_stop=stop.is_set, **arguments))
    try:
        return await asyncio.shield(worker)
    except BaseException:
        # `CancelledError` no hereda de `Exception`. Se avisa al hilo, se espera a que acabe y se relanza intacta.
        stop.set()
        await _wait_for_thread(worker)
        raise


async def _wait_for_thread(worker: asyncio.Future[Any]) -> None:
    while not worker.done():
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError:
            if worker.done():
                break
            continue  # una segunda cancelacion no abandona la espera: el hilo sigue escribiendo
        except Exception:
            break  # el fallo del hilo no tapa la excepcion original, que se relanza fuera


async def dump_database(
    settings: Settings,
    *,
    engine: AsyncEngine | None = None,
    pg_dump_executable: str = "pg_dump",
    pg_dump_timeout_seconds: float = DEFAULT_PG_DUMP_TIMEOUT_SECONDS,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DumpedDatabase:
    """Primera fase: todo lo que necesita la instantanea, hasta validar la cabecera del volcado.

    La costura esta aqui y no mas tarde porque la copia de ficheros y la exportacion del diario van entre las
    dos fases, fuera de la transaccion y ANTES del manifiesto: este se escribe el ultimo y su existencia es la
    prueba de que la copia esta completa, asi que no puede haber un segundo manifiesto ni copias tras el renombrado.
    """
    backup_root = validate_backup_root(settings.backup_dir)
    environment = build_pg_dump_env(settings)  # falla antes de abrir nada si no hay contrasena
    pg_dump_version = await read_pg_dump_version(pg_dump_executable)

    owned_engine = engine is None
    if engine is None:
        engine = create_async_engine(settings.backup_database_url, poolclass=NullPool, hide_parameters=True)
    started = clock()
    try:
        async with engine.connect() as connection:
            await connection.execution_options(isolation_level="REPEATABLE READ")
            async with connection.begin():
                snapshot_id = await connection.scalar(text("SELECT pg_export_snapshot()"))
                if not snapshot_id:
                    raise BackupError("pg_export_snapshot() no devolvio un identificador")
                mirror = await read_mirror_state_on(connection)
                alembic_revision = await read_schema_version_on(connection)
                key_versions = await read_key_versions_in_use_on(connection)
                digest_versions = await read_tombstone_key_versions_on(connection)
                available_storage_refs = await read_available_storage_refs_on(connection)
                server_version = await connection.scalar(text("SHOW server_version"))
                if alembic_revision is None:
                    raise BackupError("la base no tiene alembic_version: no hay nada que copiar")
                if not is_safe_instance_id(mirror.instance_id):
                    raise BackupError("el instance_id del espejo no es un nombre de directorio seguro")

                instance_dir = backup_root / mirror.instance_id
                partial_dir = instance_dir / f"{started.astimezone(UTC).strftime(TIMESTAMP_FORMAT)}{PARTIAL_SUFFIX}"
                # `parents=True` aplica `mode` solo al ultimo componente: `<instance_id>` se crea aparte para
                # que no nazca 0755 (con un destino bind del anfitrion filtraria la existencia de las copias).
                try:
                    instance_dir.mkdir(mode=_DIRECTORY_MODE, exist_ok=True)
                except OSError as error:
                    raise BackupError(
                        f"no se pudo crear el directorio de la instancia {instance_dir}: {error}"
                    ) from error
                try:
                    partial_dir.mkdir(mode=_DIRECTORY_MODE)
                except FileExistsError as error:
                    raise BackupError(f"ya existe {partial_dir.name} en {instance_dir}; no se pisa") from error
                dump_file = partial_dir / DUMP_FILE_NAME
                _precreate_private_file(dump_file)

                # El volcado corre DENTRO de la transaccion: la instantanea sigue viva hasta salir de este bloque.
                argv = build_pg_dump_argv(pg_dump_executable, settings, snapshot_id, dump_file)
                code, _, stderr = await _run(argv, environment, pg_dump_timeout_seconds)
    finally:
        if owned_engine:
            await engine.dispose()

    if code != 0:
        raise BackupError(f"pg_dump salio con {code}; la copia se queda en {partial_dir.name}: {_clip(stderr)}")
    _require_dump_header(dump_file, partial_dir)

    sha256, size = _hash_file(dump_file)
    return DumpedDatabase(
        partial_dir=partial_dir,
        instance_dir=instance_dir,
        started=started,
        instance_id=mirror.instance_id,
        alembic_revision=alembic_revision,
        journal_generation=mirror.generation,
        key_versions=tuple(sorted(key_versions)),
        digest_key_versions=tuple(sorted(digest_versions)),
        server_version=str(server_version),
        pg_dump_version=pg_dump_version,
        dump_sha256=sha256,
        dump_bytes=size,
        available_storage_refs=available_storage_refs,
    )


def finalize_backup(
    dumped: DumpedDatabase,
    *,
    files: Mapping[str, Any] | None = None,
    journal_export: Mapping[str, Any] | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DatabaseBackupResult:
    """Segunda fase: manifiesto (el ultimo en escribirse), renombrado y `fsync`. `finished_at` se toma aqui."""
    manifest = BackupManifest(
        instance_id=dumped.instance_id,
        started_at=_iso(dumped.started),
        finished_at=_iso(clock()),
        database=DatabaseSection(
            file=DUMP_FILE_NAME,
            format=DUMP_FORMAT,
            sha256=dumped.dump_sha256,
            bytes=dumped.dump_bytes,
            alembic_revision=dumped.alembic_revision,
            journal_generation=dumped.journal_generation,
            pg_dump_version=dumped.pg_dump_version,
            server_version=dumped.server_version,
        ),
        keyring=KeyringSection(
            key_versions_required=dumped.key_versions,
            digest_key_versions_required=dumped.digest_key_versions,
        ),
        files=files,
        journal_export=journal_export,
    )
    write_manifest_atomically(dumped.partial_dir, manifest)

    final_dir = dumped.partial_dir.with_name(dumped.partial_dir.name.removesuffix(PARTIAL_SUFFIX))
    if final_dir.exists():
        raise BackupError(f"ya existe {final_dir.name}; la copia se queda en {dumped.partial_dir.name}")
    os.rename(dumped.partial_dir, final_dir)
    _fsync_directory(dumped.instance_dir)
    return DatabaseBackupResult(directory=final_dir, manifest=manifest)


async def _run(argv: list[str], environment: dict[str, str], timeout_seconds: float) -> tuple[int, bytes, bytes]:
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            env=environment,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as error:
        raise BackupError(f"no se pudo ejecutar {argv[0]!r}: {error}") from error
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout_seconds)
    except TimeoutError as error:
        await _kill_and_reap(process)
        raise BackupError(f"{argv[0]!r} no termino en {timeout_seconds} s y se mato") from error
    except BaseException:
        # Una cancelacion (Ctrl-C, apagado, `wait_for` exterior) no hereda de `Exception`: sin esto el hijo
        # seguiria escribiendo en el `.partial` y conservando `PGPASSWORD` en su entorno. Se relanza intacta.
        await _kill_and_reap(process)
        raise
    return process.returncode if process.returncode is not None else -1, stdout, stderr


#: Nombre publico de `_run` para la restauracion. Alias y no renombrado: las pruebas del volcado parchean `_run`.
run_subprocess = _run


async def _kill_and_reap(process: asyncio.subprocess.Process) -> None:
    try:
        process.kill()
    except ProcessLookupError:
        pass  # ya murio entre la cancelacion y el kill
    await asyncio.shield(process.wait())


def _precreate_private_file(path: Path) -> None:
    """Crea el fichero del volcado vacio y con modo 0600 ANTES de lanzar `pg_dump`.

    `pg_dump -f` sobre un fichero que ya existe conserva su modo; si lo creara el, nacería con el umask del
    proceso (0644). Se precrea, y no se usa `chmod` ni `umask`, porque:
    1. un `chmod` posterior deja una ventana con el fichero legible por otros;
    2. `os.umask` es global al proceso (fragil con hilos) y `subprocess(umask=...)` es solo POSIX;
    3. `O_EXCL` garantiza que nunca se sobrescribe un volcado viejo de un intento anterior en el `.partial`.
    """
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, _FILE_MODE)
    except OSError as error:
        raise BackupError(f"no se pudo precrear el fichero del volcado {path}: {error}") from error
    os.close(descriptor)


def _require_dump_header(dump_file: Path, partial_dir: Path) -> None:
    """El fichero precreado siempre existe, asi que `is_file()` no prueba nada: se exige la cabecera real.

    Un `pg_dump` que sale con 0 sin escribir dejaria un fichero vacio con sha256 y manifiesto validos.
    """
    try:
        with dump_file.open("rb") as handle:
            found = handle.read(len(DUMP_MAGIC))
    except OSError as error:
        raise BackupError(
            f"pg_dump salio con 0 pero no se pudo leer {DUMP_FILE_NAME} en {partial_dir.name}: {error}"
        ) from error
    if found != DUMP_MAGIC:
        raise BackupError(
            f"pg_dump salio con 0 pero {DUMP_FILE_NAME} no empieza por {DUMP_MAGIC!r} (hallado: {found!r}); "
            f"la copia se queda en {partial_dir.name}"
        )


def _hash_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime(MANIFEST_INSTANT_FORMAT)


def _clip(stderr: bytes) -> str:
    return stderr.decode("utf-8", "replace").strip()[:_STDERR_LIMIT]
