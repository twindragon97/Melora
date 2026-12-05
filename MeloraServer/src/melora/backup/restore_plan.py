"""Leer y validar una copia de seguridad antes de restaurarla, y el marcador S1 (M25 P3-1).

Orden de la restauracion (`docs/specifications/m25-backup.md`): S1 -> validar -> restaurar base -> restaurar
ficheros. Este modulo es S1 y validar; no ejecuta `pg_restore` ni copia ficheros.

Lo que NO se valida aqui: el MAC del diario (necesita el llavero) ni su cadena (es trabajo de la reconciliacion,
P4). Solo la integridad de bytes, que es barata y detecta una copia corrupta antes de empezar.
"""

from __future__ import annotations

import ast
import hashlib
import os
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import BinaryIO

import melora

from melora.backup.database_dump import (
    DUMP_MAGIC,
    MANIFEST_INSTANT_FORMAT,
    MEDIA_SET_NAME,
    PARTIAL_SUFFIX,
    TIMESTAMP_FORMAT,
    parse_backup_mark,
)
from melora.backup.errors import BackupError
from melora.backup.manifest import MANIFEST_FILE_NAME, BackupManifest, ManifestError, read_manifest
from melora.backup.retention import MANIFEST_NAME_TOLERANCE, PURGING_SUFFIX
from melora.platform.safe_read import NotARegularFileError, open_regular_file_descriptor, path_presence

ARTWORK_SET_NAME = "artwork"
AVATARS_SET_NAME = "avatars"
RESTORE_MARKER_NAME = "restore-pending"

_HASH_CHUNK = 1024 * 1024
# El diario crece con cada evento de seguridad y sus lineas pesan unos cientos de bytes; 256 MiB son millones de
# eventos, muy por encima de lo plausible. El tope solo evita agotar la memoria o colgarse con un fichero hostil.
JOURNAL_EXPORT_MAX_BYTES = 256 * 1024 * 1024
_SHOWN_NAME_LENGTH = 80
_FILE_MODE = 0o600
_O_BINARY = getattr(os, "O_BINARY", 0)
_MIGRATIONS_DIRECTORY = Path(melora.__file__).resolve().parent / "migrations" / "versions"


@dataclass(frozen=True, slots=True)
class RestorePlan:
    """Una copia ya validada: el manifiesto leido y la ruta de cada artefacto."""

    backup_directory: Path
    manifest: BackupManifest
    dump_file: Path
    media_directory: Path
    artwork_directory: Path
    avatars_directory: Path
    journal_file: Path


@dataclass(frozen=True, slots=True)
class RestoreMarkerResult:
    path: Path
    #: `False` si ya existia: hay una restauracion o reconciliacion pendiente de antes y se deja intacta.
    created: bool


def known_alembic_revisions() -> frozenset[str]:
    """Todas las revisiones que el codigo conoce, leidas con `ast` sin importar las migraciones."""
    revisions: set[str] = set()
    for path in _MIGRATIONS_DIRECTORY.glob("*.py"):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == "revision"
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                revisions.add(node.value.value)
    return frozenset(revisions)


def validate_backup(backup_directory: Path) -> RestorePlan:
    """Valida una copia sin tocar nada. Cada rechazo es un `BackupError` con su propio mensaje."""
    check_directory_name(backup_directory)
    manifest = read_backup_manifest(backup_directory)
    _check_started_at(backup_directory, manifest)
    dump_file = _check_dump(backup_directory, manifest)
    _check_alembic_revision(manifest)
    journal_file = check_journal_export(backup_directory, manifest)
    return RestorePlan(
        backup_directory=backup_directory,
        manifest=manifest,
        dump_file=dump_file,
        media_directory=backup_directory / MEDIA_SET_NAME,
        artwork_directory=backup_directory / ARTWORK_SET_NAME,
        avatars_directory=backup_directory / AVATARS_SET_NAME,
        journal_file=journal_file,
    )


def write_restore_marker(
    instance_directory: Path,
    plan: RestorePlan,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> RestoreMarkerResult:
    """S1: escribe `restore-pending` de forma atomica, modo 0600, sin sobrescribir uno existente.

    Si ya existe NO se sobrescribe ni se falla: significa que hay una restauracion o reconciliacion pendiente de
    antes, y perder esa informacion seria peor que no registrar esta. El llamador lo ve en `created=False`.
    """
    marker = instance_directory / RESTORE_MARKER_NAME
    # `path_presence` y no `exists`/`lexists`: `exists` sigue el enlace y ve "no existe" ante uno colgante, y `lexists`
    # devuelve `False` ante cualquier `OSError`. Con `None` (no se pudo determinar) NO se puede dar por ausente, que
    # es lo que haria escribir encima de un marcador; y tampoco devolver `created=False`, porque `restore` ignora ese
    # valor y seguiria hacia `pg_restore`. Se lanza `OSError`: `restore` ya lo traduce a `BackupError` sin tocar la base.
    presence = path_presence(marker)
    if presence is None:
        raise OSError("no se pudo comprobar si ya existe `restore-pending`")
    if presence:
        return RestoreMarkerResult(path=marker, created=False)

    content = (
        f"Restauracion en curso desde la copia {plan.backup_directory.name}\n"
        f"instance_id de la copia: {plan.manifest.instance_id}\n"
        f"escrito: {clock().isoformat()}\n"
        "\n"
        "Mientras este fichero exista, la compuerta de restauracion esta cerrada. Lo borra la reconciliacion\n"
        "al terminar (ADR-0004 8.4, paso 8). No lo borres a mano.\n"
    )
    temporary = marker.with_name(f".{marker.name}.{secrets.token_hex(8)}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, _FILE_MODE)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        # `os.replace` sobrescribiria un marcador creado entre la comprobacion y aqui; `link` falla si existe.
        try:
            os.link(temporary, marker)
        except FileExistsError:
            return RestoreMarkerResult(path=marker, created=False)
        _fsync_directory(instance_directory)
    finally:
        temporary.unlink(missing_ok=True)
    return RestoreMarkerResult(path=marker, created=True)


def check_directory_name(backup_directory: Path) -> None:
    """Una copia buena se llama como su marca de tiempo; `.partial` y `.purging` son copias a medias.
    Publica porque `journal import-from-backup` la usa sin `validate_backup`: un directorio sin terminar es el que
    parece el mas reciente.

    Un `.purging` interrumpido puede conservar manifiesto y volcado integros con los ficheros de media a medio
    borrar, y la validacion solo verifica hash del volcado y del diario: pasaria por buena.
    """
    name = backup_directory.name
    if name.endswith(PURGING_SUFFIX):
        raise BackupError(
            f"{name} es una copia que la retencion estaba borrando y quedo a medias: sus ficheros pueden faltar. "
            "No se restaura de ahi"
        )
    if name.endswith(PARTIAL_SUFFIX):
        raise BackupError(f"{name} es una copia sin terminar (en curso o fallida). No se restaura de ahi")
    if parse_backup_mark(name) is None:
        raise BackupError(
            f"{name} no se llama como una marca de tiempo ({TIMESTAMP_FORMAT}): no es el directorio de una copia"
        )


def read_backup_manifest(backup_directory: Path) -> BackupManifest:
    """Publica porque `journal import-from-backup` lo usa sin `validate_backup`. No se llama `read_manifest` porque
    ese nombre ya es el lector del modulo `manifest`, que esta funcion llama."""
    path = backup_directory / MANIFEST_FILE_NAME
    if not path.is_file():
        raise BackupError(f"la copia no tiene {MANIFEST_FILE_NAME}: esta incompleta o no es una copia")
    try:
        return read_manifest(path)
    except (ManifestError, OSError, UnicodeDecodeError) as error:
        raise BackupError(f"no se puede leer {MANIFEST_FILE_NAME} de la copia: {error}") from error


def _check_started_at(backup_directory: Path, manifest: BackupManifest) -> None:
    """`started_at` viene del directorio de la copia (limite de confianza) y la restauracion lo compara con la
    marca de agua del purgado de Last.fm: uno lejano en UTC no desborda y haria borrar un aviso confirmado valido.
    Misma regla que `retention`: el nombre y `started_at` son el mismo instante, con su tolerancia de redondeo."""
    try:
        started = datetime.strptime(manifest.started_at, MANIFEST_INSTANT_FORMAT)
    except ValueError as error:
        raise BackupError(
            f"started_at del manifiesto no tiene el formato {MANIFEST_INSTANT_FORMAT}: no es una copia valida"
        ) from error
    stamped = parse_backup_mark(backup_directory.name)
    if stamped is None:
        raise BackupError(
            f"{backup_directory.name} no se llama como una marca de tiempo ({TIMESTAMP_FORMAT}): "
            "no es el directorio de una copia"
        )
    if abs(started.replace(tzinfo=UTC) - stamped) > MANIFEST_NAME_TOLERANCE:
        raise BackupError(
            f"started_at del manifiesto no coincide con el nombre {backup_directory.name}: el nombre "
            f"({TIMESTAMP_FORMAT}) y started_at ({MANIFEST_INSTANT_FORMAT}) tienen que ser el mismo instante"
        )


def _check_dump(backup_directory: Path, manifest: BackupManifest) -> Path:
    database = manifest.database
    dump_file = backup_directory / database.file
    if not dump_file.is_file():
        raise BackupError(f"falta el volcado {database.file} que el manifiesto declara")
    sha256, size = _hash_file(dump_file)
    if size != database.bytes:
        raise BackupError(f"el volcado {database.file} mide {size} bytes y el manifiesto dice {database.bytes}")
    if sha256 != database.sha256:
        raise BackupError(f"el sha256 del volcado {database.file} no coincide con el del manifiesto")
    with dump_file.open("rb") as handle:
        found = handle.read(len(DUMP_MAGIC))
    if found != DUMP_MAGIC:
        raise BackupError(
            f"el volcado {database.file} no empieza por {DUMP_MAGIC!r} (hallado: {found!r}): "
            "no es un volcado en formato custom"
        )
    return dump_file


def _check_alembic_revision(manifest: BackupManifest) -> None:
    """El arranque solo migra hacia delante (ADR-0044, decision 9): un volcado mas nuevo que el codigo no se
    recupera, y descubrirlo despues de sobrescribir los volumenes seria lo peor posible."""
    revision = manifest.database.alembic_revision
    if revision not in known_alembic_revisions():
        raise BackupError(
            f"la copia esta en la revision de Alembic {revision!r}, que este codigo no conoce: es mas nueva que "
            "la imagen. Hace falta una imagen igual o posterior"
        )


def check_journal_export(backup_directory: Path, manifest: BackupManifest) -> Path:
    """Publica porque `journal import-from-backup` la usa sin `validate_backup`: este comprueba ademas el sha256 del
    volcado, y la exportacion mas reciente puede vivir en una copia cuyo volcado no sirve."""
    block = manifest.journal_export
    if block is None:
        raise BackupError("el manifiesto no tiene el bloque journal_export: la copia no lleva el diario")
    file_name = block.get("file")
    expected_sha256 = block.get("sha256")
    if not isinstance(file_name, str) or not file_name or not isinstance(expected_sha256, str):
        raise BackupError("journal_export no declara 'file' y 'sha256' como cadenas")
    if (
        PurePosixPath(file_name).is_absolute()
        or PureWindowsPath(file_name).is_absolute()
        or ".." in PurePosixPath(file_name.replace("\\", "/")).parts
    ):
        raise BackupError(
            f"journal_export.file {file_name[:_SHOWN_NAME_LENGTH]!r} debe ser relativo al directorio de la copia"
        )
    # Estos dos valores acaban en el texto de un `JournalImportError` que el operador ve en su terminal: tienen que
    # ser enteros antes de llegar ahi, porque un manifiesto hostil podria meter secuencias de control.
    # `last_generation` empieza en 1: el exportador nunca produce 0.
    for counter_name, minimum in (("lines", 0), ("last_generation", 1)):
        counter = block.get(counter_name)
        if not isinstance(counter, int) or isinstance(counter, bool) or counter < minimum:
            raise BackupError(f"journal_export no declara '{counter_name}' como un entero >= {minimum}")
    journal_file = backup_directory / file_name
    shown_name = repr(file_name[:_SHOWN_NAME_LENGTH])
    try:
        descriptor = open_regular_file_descriptor(journal_file)
    except FileNotFoundError:
        raise BackupError(f"falta el fichero del diario {shown_name} que journal_export declara") from None
    except NotARegularFileError:
        raise BackupError(
            f"el diario {shown_name} no es un fichero corriente (enlace, directorio o dispositivo)"
        ) from None
    except OSError:
        raise BackupError(f"el diario {shown_name} no se puede abrir como fichero corriente") from None
    # Una sola apertura: el hash se calcula sobre el descriptor ya comprobado, sin volver a resolver el nombre.
    try:
        handle = os.fdopen(descriptor, "rb")
    except BaseException:
        os.close(descriptor)
        raise
    with handle:
        too_large = os.fstat(handle.fileno()).st_size > JOURNAL_EXPORT_MAX_BYTES
        if not too_large:
            # El tope tambien acota la lectura: el fichero puede crecer despues del `fstat`.
            sha256, size = _hash_stream(handle, JOURNAL_EXPORT_MAX_BYTES)
            too_large = size > JOURNAL_EXPORT_MAX_BYTES
    if too_large:
        raise BackupError(f"el diario {shown_name} supera el tope de {JOURNAL_EXPORT_MAX_BYTES} bytes")
    if sha256 != expected_sha256:
        raise BackupError(f"el sha256 del diario {shown_name} no coincide con el de journal_export")
    return journal_file


def _hash_file(path: Path) -> tuple[str, int]:
    with path.open("rb") as handle:
        return _hash_stream(handle, None)


def _hash_stream(handle: BinaryIO, limit: int | None) -> tuple[str, int]:
    """Con `limit`, deja de leer al pasarlo: el tamano devuelto es entonces `> limit`, no el real."""
    digest = hashlib.sha256()
    size = 0
    while chunk := handle.read(_HASH_CHUNK):
        digest.update(chunk)
        size += len(chunk)
        if limit is not None and size > limit:
            break
    return digest.hexdigest(), size


def _fsync_directory(directory: Path) -> None:
    """Solo se omite en Windows (no se puede abrir un directorio); en Linux un fallo real se propaga."""
    if os.name == "nt":
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
