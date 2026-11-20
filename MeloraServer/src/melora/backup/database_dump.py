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
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.tombstone import read_tombstone_key_versions_on
from melora.backup.manifest import (
    BackupManifest,
    DatabaseSection,
    KeyringSection,
    _fsync_directory,
    write_manifest_atomically,
)
from melora.data.keyring_check import read_key_versions_in_use_on
from melora.data.schema_version import read_schema_version_on
from melora.platform.config import Settings
from melora.platform.security_journal.startup import read_mirror_state_on

DUMP_FILE_NAME = "database.dump"
DUMP_FORMAT = "custom"
PARTIAL_SUFFIX = ".partial"
TIMESTAMP_FORMAT = "%Y%m%dT%H%M%SZ"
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
_DUMP_MAGIC = b"PGDMP"
_DIRECTORY_MODE = 0o700
_FILE_MODE = 0o600
_O_BINARY = getattr(os, "O_BINARY", 0)


class BackupError(RuntimeError):
    """La copia no se pudo completar; si llego a crearse, su directorio se queda en `.partial`."""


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


async def create_database_backup(
    settings: Settings,
    *,
    engine: AsyncEngine | None = None,
    pg_dump_executable: str = "pg_dump",
    pg_dump_timeout_seconds: float = DEFAULT_PG_DUMP_TIMEOUT_SECONDS,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DatabaseBackupResult:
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
                server_version = await connection.scalar(text("SHOW server_version"))
                if alembic_revision is None:
                    raise BackupError("la base no tiene alembic_version: no hay nada que copiar")
                if not _SAFE_COMPONENT.fullmatch(mirror.instance_id):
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
    manifest = BackupManifest(
        instance_id=mirror.instance_id,
        started_at=_iso(started),
        finished_at=_iso(clock()),
        database=DatabaseSection(
            file=DUMP_FILE_NAME,
            format=DUMP_FORMAT,
            sha256=sha256,
            bytes=size,
            alembic_revision=alembic_revision,
            journal_generation=mirror.generation,
            pg_dump_version=pg_dump_version,
            server_version=str(server_version),
        ),
        keyring=KeyringSection(
            key_versions_required=tuple(sorted(key_versions)),
            digest_key_versions_required=tuple(sorted(digest_versions)),
        ),
    )
    write_manifest_atomically(partial_dir, manifest)

    final_dir = partial_dir.with_name(partial_dir.name.removesuffix(PARTIAL_SUFFIX))
    if final_dir.exists():
        raise BackupError(f"ya existe {final_dir.name}; la copia se queda en {partial_dir.name}")
    os.rename(partial_dir, final_dir)
    _fsync_directory(instance_dir)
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
            found = handle.read(len(_DUMP_MAGIC))
    except OSError as error:
        raise BackupError(
            f"pg_dump salio con 0 pero no se pudo leer {DUMP_FILE_NAME} en {partial_dir.name}: {error}"
        ) from error
    if found != _DUMP_MAGIC:
        raise BackupError(
            f"pg_dump salio con 0 pero {DUMP_FILE_NAME} no empieza por {_DUMP_MAGIC!r} (hallado: {found!r}); "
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
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clip(stderr: bytes) -> str:
    return stderr.decode("utf-8", "replace").strip()[:_STDERR_LIMIT]
