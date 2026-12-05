"""Manifiesto de una copia de seguridad: modelo, lectura validada y escritura atomica (M25 P2b-1).

Esquema fijado en `docs/specifications/m25-backup.md` («El manifiesto se fija aqui»). Reglas que son codigo:

- `manifest_version` se comprueba ANTES que cualquier otro campo; una version desconocida se rechaza.
- Nunca una clave ni un secreto: el llavero solo declara QUE VERSIONES hacen falta, como conjuntos ordenados.
- Las rutas son relativas al directorio de la copia.
- `files` y `journal_export` (que rellenan trozos posteriores) van siempre presentes y a `null`, nunca ausentes:
  un parser que elige el tipo por la presencia de una clave ya rompio un cliente instalado.
- El manifiesto se escribe el ultimo: su existencia es la prueba de que la copia esta completa.
"""

from __future__ import annotations

import json
import os
import secrets
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from melora.platform.safe_read import NotARegularFileError, read_regular_file_capped

MANIFEST_FILE_NAME = "manifest.json"
MANIFEST_VERSION = 1
# Un manifiesto real ocupa ~1 KB (la seccion `files` guarda recuentos y la lista de desaparecidos, no un fichero por
# entrada). 1 MiB es ~1000 veces eso: holgura de sobra para una lista de desaparecidos larga y aun asi acotado.
MANIFEST_READ_LIMIT = 1024 * 1024
# Los campos de texto se imprimen en pantalla (aviso de `restore`): longitud acotada y sin controles.
MAX_STRING_LENGTH = 256
_MAX_ERROR_VALUE_LENGTH = 80
_FORBIDDEN_CATEGORIES =frozenset({"Cc", "Cf", "Zl", "Zp"})
_FILE_MODE = 0o600
_O_BINARY = getattr(os, "O_BINARY", 0)

_TOP_LEVEL_KEYS = frozenset(
    {
        "manifest_version",
        "instance_id",
        "started_at",
        "finished_at",
        "database",
        "keyring",
        "files",
        "journal_export",
    }
)
_DATABASE_KEYS = frozenset(
    {
        "file",
        "format",
        "sha256",
        "bytes",
        "alembic_revision",
        "journal_generation",
        "pg_dump_version",
        "server_version",
    }
)
_KEYRING_KEYS = frozenset({"key_versions_required", "digest_key_versions_required"})


class ManifestError(ValueError):
    """El manifiesto no se puede leer o no se puede escribir tal cual."""


@dataclass(frozen=True, slots=True)
class DatabaseSection:
    file: str
    format: str
    sha256: str
    bytes: int
    alembic_revision: str
    journal_generation: int
    pg_dump_version: str
    server_version: str


@dataclass(frozen=True, slots=True)
class KeyringSection:
    """Versiones del llavero que la copia necesita conservar (ADR-0004 §6.1 reglas 5 y 6)."""

    key_versions_required: tuple[int, ...]
    digest_key_versions_required: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class BackupManifest:
    instance_id: str
    started_at: str
    finished_at: str
    database: DatabaseSection
    keyring: KeyringSection
    #: Los rellenan P2c y P2d; `None` hasta entonces.
    files: Mapping[str, Any] | None = None
    journal_export: Mapping[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_version": MANIFEST_VERSION,
            "instance_id": self.instance_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "database": {
                "file": self.database.file,
                "format": self.database.format,
                "sha256": self.database.sha256,
                "bytes": self.database.bytes,
                "alembic_revision": self.database.alembic_revision,
                "journal_generation": self.database.journal_generation,
                "pg_dump_version": self.database.pg_dump_version,
                "server_version": self.database.server_version,
            },
            "keyring": {
                "key_versions_required": sorted(set(self.keyring.key_versions_required)),
                "digest_key_versions_required": sorted(set(self.keyring.digest_key_versions_required)),
            },
            "files": None if self.files is None else dict(self.files),
            "journal_export": None if self.journal_export is None else dict(self.journal_export),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n"


def parse_manifest(text: str) -> BackupManifest:
    """Lee y valida un manifiesto. Comprueba `manifest_version` antes que nada y se niega si no lo entiende."""
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError) as error:
        # `JSONDecodeError` es un `ValueError`, pero un manifiesto plantado tambien da `RecursionError` (anidamiento
        # profundo) o un `ValueError` pelado (entero de mas de 4300 digitos). Ninguno debe escapar como excepcion
        # ajena: la retencion solo atrapa `ManifestError` y un fallo distinto abortaria la purga.
        raise ManifestError(f"el manifiesto no es JSON valido: {type(error).__name__}") from error
    if not isinstance(raw, dict):
        raise ManifestError("el manifiesto debe ser un objeto JSON")

    version = raw.get("manifest_version")
    if type(version) is not int or version != MANIFEST_VERSION:
        raise ManifestError(f"manifest_version {_clip(version)} no soportada (se entiende {MANIFEST_VERSION})")

    _require_exact_keys(raw, _TOP_LEVEL_KEYS, "manifiesto")
    database = _require_object(raw["database"], "database")
    keyring = _require_object(raw["keyring"], "keyring")
    _require_exact_keys(database, _DATABASE_KEYS, "database")
    _require_exact_keys(keyring, _KEYRING_KEYS, "keyring")

    database_file = _require_str(database["file"], "database.file")
    _require_relative_path(database_file)
    return BackupManifest(
        instance_id=_require_str(raw["instance_id"], "instance_id"),
        started_at=_require_str(raw["started_at"], "started_at"),
        finished_at=_require_str(raw["finished_at"], "finished_at"),
        database=DatabaseSection(
            file=database_file,
            format=_require_str(database["format"], "database.format"),
            sha256=_require_str(database["sha256"], "database.sha256"),
            bytes=_require_non_negative_int(database["bytes"], "database.bytes"),
            alembic_revision=_require_str(database["alembic_revision"], "database.alembic_revision"),
            journal_generation=_require_non_negative_int(
                database["journal_generation"], "database.journal_generation"
            ),
            pg_dump_version=_require_str(database["pg_dump_version"], "database.pg_dump_version"),
            server_version=_require_str(database["server_version"], "database.server_version"),
        ),
        keyring=KeyringSection(
            key_versions_required=_require_version_set(
                keyring["key_versions_required"], "keyring.key_versions_required"
            ),
            digest_key_versions_required=_require_version_set(
                keyring["digest_key_versions_required"], "keyring.digest_key_versions_required"
            ),
        ),
        files=_require_optional_object(raw["files"], "files"),
        journal_export=_require_journal_export(raw["journal_export"]),
    )


def read_manifest(path: Path) -> BackupManifest:
    """Lee un manifiesto del volumen de copias, que comparte sitio con copias ajenas y discos externos: el nombre
    puede estar plantado. Por eso va por el lector endurecido (`melora.platform.safe_read`): una FIFO llamada
    `manifest.json` bloquearia en el `open` y dejaria tomada para siempre la clave de la nocturna, y un fichero
    enorme daria `MemoryError`, que no es `OSError`. Un manifiesto que no sea un fichero corriente o supere el tope es
    invalido (`ManifestError`); un fallo de E/S sale como `OSError`; un fichero ausente, `FileNotFoundError`."""
    try:
        raw = read_regular_file_capped(path, MANIFEST_READ_LIMIT)
    except NotARegularFileError:
        raise ManifestError("el manifiesto no es un fichero corriente") from None
    if raw is None:
        raise FileNotFoundError(f"no existe {path.name}")
    if len(raw) > MANIFEST_READ_LIMIT:
        raise ManifestError(f"el manifiesto supera el tope de {MANIFEST_READ_LIMIT} bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ManifestError("el manifiesto no es UTF-8 valido") from error
    return parse_manifest(text)


def write_manifest_atomically(directory: Path, manifest: BackupManifest) -> Path:
    """Escribe `manifest.json` en `directory`: temporal en el mismo directorio, fsync, `os.replace`, fsync del dir.

    Mismo patron que `security_journal/checkpoint.py`, mas el fsync del directorio que el ADR-0044 §4 exige y
    que alli no existe. Modo 0600.
    """
    content = manifest.to_json()
    if len(content.encode("utf-8")) > MANIFEST_READ_LIMIT:
        # Red de seguridad: quien construye `files` debe acotar sus listas, pero una copia que su propio lector
        # rechazaria es irrestaurable y nadie lo veria hasta necesitarla.
        raise ManifestError(f"el manifiesto supera el tope de lectura de {MANIFEST_READ_LIMIT} bytes")
    # Se valida lo que se va a escribir con el mismo lector: un manifiesto que no se pudiera leer no debe existir.
    parse_manifest(content)
    path = directory / MANIFEST_FILE_NAME
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, _FILE_MODE)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        _fsync_directory(directory)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def _fsync_directory(directory: Path) -> None:
    """Hace durable el renombrado. Decision: se omite SOLO en Windows, por plataforma y no por excepcion.

    En Windows no se puede abrir un directorio como descriptor (`PermissionError` medido) y NTFS no ofrece
    equivalente; alli solo corren las pruebas. En Linux, donde corre `api`, cualquier fallo se propaga: capturar
    la excepcion tambien silenciaria un error real de disco.
    """
    if os.name == "nt":
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _require_exact_keys(mapping: Mapping[str, Any], expected: frozenset[str], where: str) -> None:
    keys = frozenset(mapping)
    if keys != expected:
        missing = sorted(expected - keys)
        unexpected = sorted(keys - expected)
        raise ManifestError(
            f"{where}: claves incorrectas (faltan {_clip(missing)}, sobran {_clip(unexpected)})"
        )


def _clip(value: Any) -> str:
    """`repr` acotado de un valor plantado: el mensaje llega al CLI y un manifiesto puede pesar hasta 1 MiB."""
    text = repr(value)
    if len(text) > _MAX_ERROR_VALUE_LENGTH:
        return text[:_MAX_ERROR_VALUE_LENGTH] + "..."
    return text


def _require_object(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ManifestError(f"{where} debe ser un objeto")
    return value


def _require_optional_object(value: Any, where: str) -> dict[str, Any] | None:
    return None if value is None else _require_object(value, where)


_JOURNAL_EXPORT_TEXT_FIELDS = ("file", "sha256", "last_sha256", "mac")


def _require_journal_export(value: Any) -> dict[str, Any] | None:
    """Los textos del bloque llegan al terminal del operador y `file` a una llamada al disco: se validan aqui, con
    las mismas reglas que el resto de textos. Los contadores los valida `check_journal_export`, que es el unico
    sitio que los usa, para no tener la misma regla en dos lugares."""
    block = _require_optional_object(value, "journal_export")
    if block is not None:
        for field in _JOURNAL_EXPORT_TEXT_FIELDS:
            if field in block:
                _require_str(block[field], f"journal_export.{field}")
    return block


def _require_str(value: Any, where: str) -> str:
    """Cadena no vacia, acotada y sin caracteres de control: el CLI imprime estos campos en el aviso de `restore`.

    Un manifiesto ajeno (disco externo, copia recibida) con secuencias de escape o saltos de linea podria borrar la
    pantalla y reescribir el aviso de que la restauracion sobrescribe la base. Se rechaza aqui, en el unico sitio
    por donde pasa todo lo que luego se imprime. Los de categoria Cf cubren los controles bidireccionales.
    """
    if not isinstance(value, str) or not value:
        raise ManifestError(f"{where} debe ser una cadena no vacia")
    if len(value) > MAX_STRING_LENGTH:
        raise ManifestError(f"{where} supera los {MAX_STRING_LENGTH} caracteres")
    if any(unicodedata.category(character) in _FORBIDDEN_CATEGORIES for character in value):
        raise ManifestError(f"{where} contiene caracteres de control")
    # Los surrogates sueltos (categoria Cs, `"\ud800"`) pasan el filtro de categorias y hacen que `print` lance
    # `UnicodeEncodeError` DESPUES de una restauracion destructiva ya terminada. Se exige lo que el CLI necesita de
    # verdad, que el valor se pueda codificar, y no una categoria mas: asi se cubre la clase entera.
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ManifestError(f"{where} contiene caracteres que no se pueden codificar en UTF-8") from None
    return value


def _require_non_negative_int(value: Any, where: str) -> int:
    if type(value) is not int or value < 0:
        raise ManifestError(f"{where} debe ser un entero no negativo")
    return value


def _require_version_set(value: Any, where: str) -> tuple[int, ...]:
    if not isinstance(value, list):
        raise ManifestError(f"{where} debe ser una lista, no un escalar")
    versions = tuple(_require_non_negative_int(item, where) for item in value)
    if list(versions) != sorted(set(versions)):
        raise ManifestError(f"{where} debe ser un conjunto ordenado sin repetidos")
    return versions


def _require_relative_path(value: str) -> None:
    if PurePosixPath(value).is_absolute() or PureWindowsPath(value).is_absolute() or ".." in PurePosixPath(
        value.replace("\\", "/")
    ).parts:
        raise ManifestError(f"la ruta {value!r} debe ser relativa al directorio de la copia")
