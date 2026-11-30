"""Formato de linea `v:1` del diario de seguridad, con encadenado (M24a-1a, ADR-0039 §6).

Funciones puras, sin entrada/salida: el escritor (S4) decide cuando y donde escribir.

### Serializacion canonica (fijada aqui, inmutable una vez publicada)

JSON con claves ordenadas (`sort_keys`, tambien dentro de `payload`), sin espacios (`,` y `:`), UTF-8 sin escapar
(`ensure_ascii=False`). Una linea = un objeto, sin salto de linea dentro; el salto final lo anade el escritor.

- `subject_digest`: **hex minusculo** de los 32 bytes (o `null` en `journal_initialized`), no base64: se puede
  comparar a ojo con el de un tombstone.
- `at`: la fecha del contrato HTTP (UTC, microsegundos, `Z`).
- `sha256`: hex del SHA-256 de la serializacion canonica del objeto **sin** el campo `sha256`.
- `prev`: el `sha256` de la linea anterior; 64 ceros en la primera.

La canonicalizacion de referencia es el `json` de Python (`sort_keys`, separadores compactos,
`ensure_ascii=False`). Para que el paso del payload por `jsonb` de Postgres no la altere (la linea se construye con
lo que devuelve la base), el payload solo admite, a cualquier profundidad: `str` (sin `\u0000`, que `jsonb` no
acepta), `int` en el rango seguro +-(2**53 - 1), `bool`, `None`, `dict` con claves `str` y `list`. `float` y
cualquier otro tipo se rechazan: un exponente o un entero grande se representan distinto en Python y en `jsonb`.

### Lo que nunca entra

El diario es legible por quien tenga el volumen y sobrevive al borrado de la cuenta (RGPD), asi que el sujeto
solo se nombra por su digest. `build_line` **rechaza** (no filtra: un filtro callado oculta el fallo del llamante)
un `payload` que lleve en cualquier nivel una clave de `FORBIDDEN_PAYLOAD_KEYS`. Los valores no se inspeccionan.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

from melora.platform.timestamps import format_contract_timestamp

FORMAT_VERSION = 1
GENESIS_PREV = "0" * 64
SUBJECTLESS_KIND = "journal_initialized"
DIGEST_BYTES = 32
MAX_SAFE_INTEGER = 2**53 - 1

# Debe coincidir con `_JOURNAL_KINDS` de la migracion 0087 (lo vigila una prueba de arquitectura).
JOURNAL_KINDS = (
    "journal_initialized",
    "user_deleted",
    "user_disabled",
    "user_enabled",
    "role_changed",
    "permissions_changed",
    "owner_transferred",
    "credential_changed",
    "tombstones_overridden",
    "external_account_unlinked",
)

FORBIDDEN_PAYLOAD_KEYS = frozenset(
    {
        "user_id",
        "username",
        "email",
        "password",
        "password_hash",
        "hash",
        "new_password",
        "current_password",
        "refresh_token",
        "token",
    }
)

_LINE_FIELDS = frozenset(
    {
        "v",
        "kind",
        "instance_id",
        "generation",
        "at",
        "subject_digest",
        "digest_key_version",
        "payload",
        "prev",
        "sha256",
    }
)


class JournalFormatError(ValueError):
    """Una linea no cumple el formato `v:1` o la cadena esta rota."""


def canonical_json(value: Mapping[str, Any]) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _line_hash(fields_without_hash: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(fields_without_hash).encode("utf-8")).hexdigest()


def _member_path(path: str, position: int) -> str:
    """Ruta de un miembro de objeto por POSICION (`{n}`), nunca por nombre: la clave viene de la linea."""
    return f"{path}{{{position}}}"


def _reject_forbidden_keys(value: Any, path: str = "payload") -> None:
    if isinstance(value, Mapping):
        for position, (key, inner) in enumerate(value.items()):
            normalized = str(key).lower()
            if normalized in FORBIDDEN_PAYLOAD_KEYS:
                # Se nombra la forma normalizada, que es un elemento del conjunto cerrado del codigo y no el
                # texto original de la clave (`User_ID` sale como `user_id`).
                raise JournalFormatError(f"{_member_path(path, position)}: clave prohibida en el diario ({normalized})")
            _reject_forbidden_keys(inner, _member_path(path, position))
    elif isinstance(value, (list, tuple)):
        for index, inner in enumerate(value):
            _reject_forbidden_keys(inner, f"{path}[{index}]")


def _reject_unsupported_types(value: Any, path: str = "payload") -> None:
    # `bool` antes que `int`: es subclase de `int`, pero esta admitido y no tiene rango que vigilar.
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, str):
        if "\x00" in value:
            raise JournalFormatError(f"{path}: el texto lleva \\u0000, que jsonb no admite")
    elif isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            raise JournalFormatError(f"{path}: entero fuera del rango seguro")
    elif isinstance(value, dict):
        for position, (key, inner) in enumerate(value.items()):
            if not isinstance(key, str) or "\x00" in key:
                raise JournalFormatError(f"{_member_path(path, position)}: clave que no es texto valido")
            _reject_unsupported_types(inner, _member_path(path, position))
    elif isinstance(value, list):
        for index, inner in enumerate(value):
            _reject_unsupported_types(inner, f"{path}[{index}]")
    else:
        raise JournalFormatError(f"{path}: tipo no admitido en el diario ({type(value).__name__})")


def _describe_untrusted(value: Any) -> str:
    """Tipo y longitud, nunca el valor.

    `JournalReconciliationError` relanza estos mensajes tal cual (`_SANITIZED_ERRORS`) prometiendo que no llevan
    datos controlados por el atacante, y la cadena es SHA-256 sin clave: una linea forjada pasa `parse_line` con el
    texto que quiera. Un valor de la linea se describe; solo se nombra lo que sale de un conjunto cerrado del
    codigo (`JOURNAL_KINDS`, y la forma normalizada de una clave de `FORBIDDEN_PAYLOAD_KEYS`). Las rutas del
    payload van por posicion (`_member_path`), no por nombre de clave.
    """
    if isinstance(value, str):
        return f"texto de {len(value)} caracteres"
    return f"tipo {type(value).__name__}"


def _check_subject(kind: str, subject_digest: bytes | None, digest_key_version: int | None) -> None:
    if kind not in JOURNAL_KINDS:
        # Aqui `kind` nunca pertenece al catalogo (acaba de fallar), asi que no se copia: se da su tipo/longitud y
        # el catalogo, que basta para detectar un error de programacion (un kind mal escrito) sin eco de la linea.
        raise JournalFormatError(
            f"kind desconocido ({_describe_untrusted(kind)}); catalogo: {', '.join(JOURNAL_KINDS)}"
        )
    if (subject_digest is None) != (digest_key_version is None):
        raise JournalFormatError("subject_digest y digest_key_version van juntos o ninguno")
    if (subject_digest is None) != (kind == SUBJECTLESS_KIND):
        raise JournalFormatError(f"solo {SUBJECTLESS_KIND} puede (y debe) ir sin sujeto")
    if subject_digest is not None and len(subject_digest) != DIGEST_BYTES:
        raise JournalFormatError(f"subject_digest debe medir {DIGEST_BYTES} bytes")


def build_line(
    *,
    kind: str,
    instance_id: UUID,
    generation: int,
    at: datetime,
    subject_digest: bytes | None,
    digest_key_version: int | None,
    payload: Mapping[str, Any],
    prev: str,
) -> tuple[str, str]:
    """Devuelve `(linea, sha256)`: la linea sin salto final y el hash que el siguiente usara como `prev`."""
    _check_subject(kind, subject_digest, digest_key_version)
    if generation < 1:
        raise JournalFormatError("generation empieza en 1")
    _reject_unsupported_types(dict(payload))
    _reject_forbidden_keys(payload)
    fields: dict[str, Any] = {
        "v": FORMAT_VERSION,
        "kind": kind,
        "instance_id": str(instance_id),
        "generation": generation,
        "at": format_contract_timestamp(at),
        "subject_digest": None if subject_digest is None else subject_digest.hex(),
        "digest_key_version": digest_key_version,
        "payload": dict(payload),
        "prev": prev,
    }
    digest = _line_hash(fields)
    return canonical_json({**fields, "sha256": digest}), digest


def parse_line(line: str) -> dict[str, Any]:
    """Lee una linea y comprueba forma y hash propio; no mira la cadena.

    Contrato de salida: lo unico que sale de aqui es el resultado o `JournalFormatError`.
    """
    try:
        return _parse_line_unguarded(line)
    except JournalFormatError:
        # Primero los rechazos propios: `JournalFormatError` ES un `ValueError`, y sin esta rama el `except` de
        # abajo los reenvolveria y cambiaria sus textos.
        raise
    except (ValueError, RecursionError, UnicodeEncodeError) as error:
        # Tres disparadores forjados que `json.loads` y `_line_hash` dejan escapar ANTES de comprobar el sha, asi
        # que no necesitan un hash valido: un entero de mas de 4300 digitos (`ValueError`), un anidamiento
        # enorme (`RecursionError`) y un sustituto solitario como `\ud800` (`UnicodeEncodeError`). Sin esto el
        # llamador los ve como error inesperado y el CLI sale con 1 («reintentar puede ayudar») en vez de 2.
        #
        # Compromiso asumido: esto reetiqueta como error de formato cualquier `ValueError` de programacion que
        # surja aqui dentro. Se acepta porque la alternativa es dejar roto el contrato de salida y porque el
        # cuerpo es pequeno y conocido. Capturar `RecursionError` es deliberado aunque sea poco habitual: al
        # desenrollarse hasta este marco la pila ya tiene holgura para lanzar la excepcion nueva.
        #
        # Solo se nombra el tipo (conjunto cerrado): `str(error)` puede llevar el caracter del atacante.
        raise JournalFormatError(f"linea ilegible ({type(error).__name__})") from error


def _parse_line_unguarded(line: str) -> dict[str, Any]:
    try:
        fields = json.loads(line)
    except json.JSONDecodeError as error:
        raise JournalFormatError(f"no es JSON: {error}") from error
    if not isinstance(fields, dict) or set(fields) != _LINE_FIELDS:
        raise JournalFormatError("campos distintos de los de v:1")
    if fields["v"] != FORMAT_VERSION:
        raise JournalFormatError(
            f"version no soportada ({_describe_untrusted(fields['v'])}); se soporta {FORMAT_VERSION}"
        )
    stored = fields["sha256"]
    body = {name: value for name, value in fields.items() if name != "sha256"}
    if stored != _line_hash(body):
        raise JournalFormatError("sha256 no coincide con el contenido")
    if canonical_json(fields) != line:
        raise JournalFormatError("la linea no esta en forma canonica")
    # Al final, para no cambiar el texto de ningun rechazo anterior (p. ej. `"v": 2` sigue dando «version no
    # soportada»). El sha se calcula sobre el contenido tal cual, asi que una linea forjada y autocoherente puede
    # traer cada campo con cualquier tipo, y `build_line` emite uno fijo. `bool` es subclase de `int`: `True` se
    # colaria como 1, y `True != 1` es False, asi que la comparacion de version de arriba no lo ve.
    _reject_mistyped_fields(fields)
    if fields["generation"] < 1:
        raise JournalFormatError("generation empieza en 1")
    return fields


def _reject_mistyped_fields(fields: dict[str, Any]) -> None:
    """Exige los tipos que emite `build_line`; un solo sitio valida y el resto del codigo confia."""
    for name in ("v", "generation"):
        value = fields[name]
        if isinstance(value, bool) or not isinstance(value, int):
            raise JournalFormatError(f"{name} debe ser un entero ({_describe_untrusted(value)})")
    for name in ("kind", "instance_id", "at", "prev"):
        if not isinstance(fields[name], str):
            raise JournalFormatError(f"{name} debe ser texto ({_describe_untrusted(fields[name])})")
    subject_digest = fields["subject_digest"]
    if subject_digest is not None and not isinstance(subject_digest, str):
        raise JournalFormatError(f"subject_digest debe ser texto o nulo ({_describe_untrusted(subject_digest)})")
    key_version = fields["digest_key_version"]
    if key_version is not None and (isinstance(key_version, bool) or not isinstance(key_version, int)):
        raise JournalFormatError(
            f"digest_key_version debe ser un entero o nulo ({_describe_untrusted(key_version)})"
        )
    if not isinstance(fields["payload"], dict):
        raise JournalFormatError(f"payload debe ser un diccionario ({_describe_untrusted(fields['payload'])})")


def validate_chain(
    lines: Iterable[str],
    *,
    expected_prev: str = GENESIS_PREV,
    first_generation: int = 1,
) -> tuple[int, str]:
    """Valida una cadena y devuelve `(ultima generation, ultimo sha256)`.

    Comprueba hash de cada linea, `prev` encadenado, generaciones consecutivas, `instance_id` constante y la
    regla del sujeto. Una cadena vacia devuelve `(first_generation - 1, expected_prev)`.
    """
    last_generation = first_generation - 1
    last_hash = expected_prev
    instance_id: str | None = None
    for number, line in enumerate(lines, start=1):
        try:
            fields = parse_line(line)
            if fields["prev"] != last_hash:
                raise JournalFormatError("prev no es el sha256 de la linea anterior")
            if fields["generation"] != last_generation + 1:
                raise JournalFormatError("generation no es consecutiva")
            if instance_id is not None and fields["instance_id"] != instance_id:
                raise JournalFormatError("instance_id cambia dentro del diario")
            digest = fields["subject_digest"]
            _check_subject(
                fields["kind"],
                None if digest is None else bytes.fromhex(digest),
                fields["digest_key_version"],
            )
        except (JournalFormatError, ValueError) as error:
            raise JournalFormatError(f"linea {number}: {error}") from error
        instance_id = fields["instance_id"]
        last_generation = fields["generation"]
        last_hash = fields["sha256"]
    return last_generation, last_hash
