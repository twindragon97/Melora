"""Escritor unico del diario de seguridad (M24a-1a S4, ADR-0039 §6, spec m24a-users §1.3).

Este es el UNICO modulo que inserta en `security_journal_entry`, actualiza `security_journal_state` o abre
`journal.jsonl`; una prueba de arquitectura lo vigila. Tres operaciones:

- `preflight`: antes de abrir la transaccion de la operacion (B1).
- `stage`: dentro de la transaccion del llamante, y es **el ultimo bloqueo** (N5).
- `flush`: despues del commit; vacia todas las pendientes en orden de `generation` (B2).

`stage` es la fuente de verdad (espejo transaccional); `flush` es idempotente: si un vaciado se interrumpe
entre el anexado y el marcado de `journaled_at`, el siguiente lee la ultima linea del fichero y solo marca
(no vuelve a anexar) las filas que ya estan dentro.

### Bloqueo de fichero

`flock` exclusivo sobre el propio `journal.jsonl`. En POSIX (donde corre `api`, en el contenedor Linux) es
`fcntl.flock`. En Windows de desarrollo no existe, asi que se usa `msvcrt.locking` sobre un byte lejano
(offset 2**40, mas alla del final del fichero) para no bloquear la lectura ni la escritura de los datos. Solo la
rama POSIX es la que se despliega; la de Windows existe para poder ejecutar las pruebas unitarias.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.platform.keyring import KeyPurpose, Keyring
from melora.platform.safe_read import NotARegularFileError, open_regular_file_descriptor
from melora.platform.security_journal.format import (
    GENESIS_PREV,
    JOURNAL_KINDS,
    SUBJECTLESS_KIND,
    JournalFormatError,
    build_line,
    parse_line,
)

logger = logging.getLogger(__name__)

JOURNAL_FILE_NAME = "journal.jsonl"
_TAIL_WINDOW_BYTES = 64 * 1024
_WINDOWS_LOCK_OFFSET = 1 << 40
_LOCK_POLL_SECONDS = 0.05
#: L5: espera maxima del `flock` del diario.
LOCK_TIMEOUT_SECONDS = 10.0


class JournalUnavailable(Exception):
    """El diario no se puede escribir o falta `k_tombstone`. La capa HTTP lo traduce a 503."""


class JournalLockTimeout(JournalUnavailable):
    """L5: otro proceso retiene el bloqueo del diario mas de `LOCK_TIMEOUT_SECONDS`."""


class JournalCorrupt(Exception):
    """El fichero existente no cumple el formato; el escritor no lo toca."""


def open_journal_for_read(journal_file: Path) -> int:
    """Descriptor de solo lectura del diario, sin seguir enlaces y comprobado como fichero corriente. El diario crece
    sin limite, asi que se abre el descriptor y se recorre; no se carga con tope. Lanza `FileNotFoundError`/`OSError`
    tal cual y `JournalCorrupt` si el nombre no es un fichero corriente (enlace, FIFO...)."""
    try:
        return open_regular_file_descriptor(journal_file)
    except NotARegularFileError as error:
        raise JournalCorrupt("el diario de seguridad no es un fichero corriente") from error


class KindClass(StrEnum):
    RESTRICTIVE = "restrictive"
    EXPANSIVE = "expansive"
    DELETION = "deletion"


# Clases fijas por tipo (ADR-0039 §6, B1).
_FIXED_CLASSES: Mapping[str, KindClass] = {
    "credential_changed": KindClass.RESTRICTIVE,
    "user_disabled": KindClass.RESTRICTIVE,
    "owner_transferred": KindClass.EXPANSIVE,
    "user_deleted": KindClass.DELETION,
    # Conservadores: el arranque del diario y la anulacion de tombstones no son contencion.
    "journal_initialized": KindClass.EXPANSIVE,
    "tombstones_overridden": KindClass.EXPANSIVE,
}
# Dependen de la direccion: subir (reactivar, ascender, conceder) es expansivo; bajar, restrictivo.
_DIRECTIONAL_KINDS = frozenset({"user_enabled", "role_changed", "permissions_changed"})


def kind_class(kind: str, *, expands: bool | None = None) -> KindClass:
    """Clase B1 de un tipo. `expands` es obligatorio para los tipos que dependen de la direccion."""
    if kind not in JOURNAL_KINDS:
        raise ValueError(f"kind desconocido: {kind!r}")
    fixed = _FIXED_CLASSES.get(kind)
    if fixed is not None:
        return fixed
    if expands is None:
        raise ValueError(f"{kind} depende de la direccion: indicar expands=True|False")
    return KindClass.EXPANSIVE if expands else KindClass.RESTRICTIVE


def journal_path(directory: Path) -> Path:
    return directory / JOURNAL_FILE_NAME


def preflight(
    klass: KindClass, *, journal_file: Path, keyring: Keyring
) -> JournalUnavailable | None:
    """B1: el diario es escribible y `k_tombstone` esta disponible.

    Restrictiva: si falla, DEVUELVE el fallo (el llamante sigue y lo anota). Expansiva o borrado: lo LANZA.
    """
    failure = _preflight_failure(journal_file, keyring)
    if failure is None:
        return None
    if klass is KindClass.RESTRICTIVE:
        return failure
    raise failure


def _preflight_failure(journal_file: Path, keyring: Keyring) -> JournalUnavailable | None:
    try:
        keyring.derive(KeyPurpose.TOMBSTONE)
    except Exception as error:  # noqa: BLE001 - se informa el tipo, nunca el mensaje (puede rozar claves)
        return JournalUnavailable(f"k_tombstone no disponible ({type(error).__name__})")
    # L4: la sonda de salud tambien pasa por aqui, asi que no se crea el fichero. Si existe, se abre para
    # anexar; si no, basta con que el directorio sea escribible (el primer `flush` lo creara).
    try:
        if journal_file.exists():
            os.close(os.open(journal_file, os.O_WRONLY | os.O_APPEND | _O_BINARY))
        elif not os.access(journal_file.parent, os.W_OK | os.X_OK):
            return JournalUnavailable("diario no escribible (directorio sin permiso)")
    except OSError as error:
        return JournalUnavailable(f"diario no escribible ({type(error).__name__})")
    return None


_O_BINARY = getattr(os, "O_BINARY", 0)

_LOCK_STATE_SQL = text(
    "SELECT instance_id, journal_generation FROM security_journal_state FOR UPDATE"
)
#: Fragmento para `data/keyring_check.py`: las versiones de clave de las que ya dependen las lineas del espejo
#: (L-B). Vive aqui porque solo este paquete puede nombrar la tabla (arquitectura S4).
JOURNAL_KEY_VERSIONS_IN_USE_SQL = (
    "SELECT digest_key_version FROM security_journal_entry WHERE digest_key_version IS NOT NULL"
)
_BUMP_GENERATION_SQL =text("UPDATE security_journal_state SET journal_generation = :generation")
_READ_USER_DIGEST_SQL = text(
    "SELECT subject_digest, digest_key_version FROM public.app_user WHERE id = :user_id"
)
_READ_TOMBSTONE_DIGEST_SQL = text(
    "SELECT subject_digest, digest_key_version FROM public.user_tombstone WHERE id = :tombstone_id"
)
# `tombstones_overridden` NO entra aqui, y esta medido (M25 P9, 2026-11-25): su linea NACE EN EL FICHERO, no en el
# espejo. Con una base restaurada el contador va por DETRAS de la cola del fichero (medido 195 contra 197), asi que
# `stage` le daria la generacion H+1, que el fichero YA TIENE con otra linea, y `flush` falla con las dos politicas.
# Al espejo llega por la reproduccion del paso 8, que para cualquier tipo distinto de `user_deleted` inserta
# `tombstone_id` NULL (`reconcile._replayed_tombstone_id`), asi que la clave ajena no estorba por ese camino.
_OVERRIDDEN_KIND = "tombstones_overridden"
_INSERT_ENTRY_SQL = text(
    "INSERT INTO security_journal_entry "
    "(generation, kind, subject_digest, digest_key_version, tombstone_id, payload, at) "
    "VALUES (:generation, :kind, :subject_digest, :digest_key_version, :tombstone_id, "
    "CAST(:payload AS jsonb), :at)"
)


async def stage(
    connection: AsyncConnection,
    kind: str,
    payload: Mapping[str, Any],
    user_id: UUID | None = None,
    tombstone_id: UUID | None = None,
    *,
    now: datetime | None = None,
) -> int:
    """Inserta la fila espejo en la transaccion del llamante y devuelve su `generation`.

    Debe ser lo ULTIMO que bloquea la transaccion (N5): el `FOR UPDATE` del contador serializa todas las
    operaciones de seguridad de la instancia. El digest se LEE de la base, nunca llega por parametro.
    """
    if kind not in JOURNAL_KINDS:
        raise ValueError(f"kind desconocido: {kind!r}")
    if kind == _OVERRIDDEN_KIND:
        # La anulacion de un borrado nace en el fichero, bajo cerrojo y desde la consola (ADR-0044 decision 9),
        # nunca en el espejo: por aqui cualquier codigo del proceso podria anularlo sin bandera ni servicios parados.
        raise ValueError(f"{kind!r} no se puede preparar en el espejo: nace en el fichero")
    subject_digest, digest_key_version = await _read_subject(connection, kind, user_id, tombstone_id)
    # Valida forma y claves prohibidas antes de bloquear nada.
    at = now or datetime.now(UTC)
    build_line(
        kind=kind,
        instance_id=UUID(int=0),
        generation=1,
        at=at,
        subject_digest=subject_digest,
        digest_key_version=digest_key_version,
        payload=payload,
        prev=GENESIS_PREV,
    )
    state = (await connection.execute(_LOCK_STATE_SQL)).one()
    generation = int(state.journal_generation)
    if generation == 0 and kind != SUBJECTLESS_KIND:
        # H4: un escritor que llega antes que `api` (break-glass con 0056 recien aplicada) no puede
        # quedarse con la generacion 1; `initialize_journal` veria `!= 0` y el diario no tendria arranque.
        generation = await _insert_entry(
            connection, generation, SUBJECTLESS_KIND, None, None, None, {}, at
        )
    return await _insert_entry(
        connection, generation, kind, subject_digest, digest_key_version, tombstone_id, payload, at
    )


async def _insert_entry(
    connection: AsyncConnection,
    previous_generation: int,
    kind: str,
    subject_digest: bytes | None,
    digest_key_version: int | None,
    tombstone_id: UUID | None,
    payload: Mapping[str, Any],
    at: datetime,
) -> int:
    generation = previous_generation + 1
    await connection.execute(_BUMP_GENERATION_SQL, {"generation": generation})
    await connection.execute(
        _INSERT_ENTRY_SQL,
        {
            "generation": generation,
            "kind": kind,
            "subject_digest": subject_digest,
            "digest_key_version": digest_key_version,
            "tombstone_id": tombstone_id,
            "payload": json.dumps(dict(payload), sort_keys=True, ensure_ascii=False),
            "at": at,
        },
    )
    return generation


async def _read_subject(
    connection: AsyncConnection, kind: str, user_id: UUID | None, tombstone_id: UUID | None
) -> tuple[bytes | None, int | None]:
    if kind == SUBJECTLESS_KIND:
        if user_id is not None or tombstone_id is not None:
            raise ValueError(f"{kind} no lleva sujeto")
        return None, None
    if kind == "user_deleted":
        if tombstone_id is None:
            raise ValueError("user_deleted exige tombstone_id")
        row = (await connection.execute(_READ_TOMBSTONE_DIGEST_SQL, {"tombstone_id": tombstone_id})).first()
    else:
        if user_id is None:
            raise ValueError(f"{kind} exige user_id")
        row = (await connection.execute(_READ_USER_DIGEST_SQL, {"user_id": user_id})).first()
    if row is None or row.subject_digest is None:
        raise JournalFormatError("el sujeto no tiene subject_digest")
    return bytes(row.subject_digest), int(row.digest_key_version)


class _ExclusiveFileLock:
    """Bloqueo exclusivo de un fichero abierto. `acquire` espera: llamarlo con `asyncio.to_thread`.

    L5: la espera tiene limite (sondeo con `LOCK_NB`), asi que el hilo de `to_thread` termina solo, como mucho
    al agotar el limite. N3: `to_thread` no se puede interrumpir, asi que si la peticion se cancela el hilo
    sigue vivo; `cancel` lo avisa y el sondeo lo comprueba antes de cada intento, para que no toque un
    descriptor ya cerrado (que en Windows podria haberse reutilizado).
    """

    def __init__(self, descriptor: int) -> None:
        self._descriptor = descriptor
        self._cancelled = threading.Event()

    def cancel(self) -> None:
        """Pide al sondeo que pare. Llamarlo ANTES de cerrar el descriptor."""
        self._cancelled.set()

    def acquire(self, timeout_seconds: float | None = None) -> None:
        """Toma el bloqueo o lanza `JournalLockTimeout` al agotar `timeout_seconds` (por defecto la constante)."""
        limit = LOCK_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
        deadline = time.monotonic() + limit
        while True:
            if self._cancelled.is_set():
                raise JournalLockTimeout("espera del bloqueo del diario de seguridad cancelada")
            if self._try_acquire():
                return
            if time.monotonic() >= deadline:
                raise JournalLockTimeout("no se obtuvo el bloqueo del diario de seguridad a tiempo")
            time.sleep(_LOCK_POLL_SECONDS)

    def _try_acquire(self) -> bool:
        if sys.platform == "win32":
            import msvcrt

            os.lseek(self._descriptor, _WINDOWS_LOCK_OFFSET, os.SEEK_SET)
            try:
                msvcrt.locking(self._descriptor, msvcrt.LK_NBLCK, 1)
            except OSError:
                return False
            finally:
                os.lseek(self._descriptor, 0, os.SEEK_SET)
            return True
        import fcntl

        try:
            fcntl.flock(self._descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def release(self) -> None:
        if sys.platform == "win32":
            import msvcrt

            os.lseek(self._descriptor, _WINDOWS_LOCK_OFFSET, os.SEEK_SET)
            msvcrt.locking(self._descriptor, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(self._descriptor, fcntl.LOCK_UN)


@dataclass(frozen=True, slots=True)
class _FileTail:
    last_generation: int
    last_sha256: str
    instance_id: str | None = None
    prev: str = GENESIS_PREV


def read_journal_tail(journal_file: Path) -> _FileTail:
    """Ultima linea del fichero (S4 del arranque). Lanza `OSError`, `JournalCorrupt` o `JournalLockTimeout`.

    H2: se lee bajo el mismo bloqueo exclusivo que usa `flush`, para no ver una linea a medias de otro proceso.
    Bloquea hasta `LOCK_TIMEOUT_SECONDS`: desde asyncio, llamarlo con `asyncio.to_thread`.
    """
    descriptor = open_journal_for_read(journal_file)
    try:
        lock = _ExclusiveFileLock(descriptor)
        lock.acquire()
        try:
            return _read_tail(descriptor)
        finally:
            lock.release()
    finally:
        os.close(descriptor)


def _read_tail(descriptor: int) -> _FileTail:
    """Generacion y sha256 de la ultima linea del fichero; `(0, GENESIS_PREV)` si esta vacio."""
    size = os.lseek(descriptor, 0, os.SEEK_END)
    if size == 0:
        return _FileTail(0, GENESIS_PREV)
    window = min(size, _TAIL_WINDOW_BYTES)
    os.lseek(descriptor, size - window, os.SEEK_SET)
    data = os.read(descriptor, window)
    if not data.endswith(b"\n"):
        raise JournalCorrupt("el diario no termina en salto de linea (escritura truncada)")
    body = data[:-1]
    start = body.rfind(b"\n")
    if start == -1 and window < size:
        raise JournalCorrupt("la ultima linea del diario excede la ventana de lectura")
    last_line = body[start + 1 :].decode("utf-8")
    try:
        fields = parse_line(last_line)
    except JournalFormatError as error:
        raise JournalCorrupt(f"ultima linea del diario invalida: {error}") from error
    return _FileTail(
        int(fields["generation"]), str(fields["sha256"]), str(fields["instance_id"]), str(fields["prev"])
    )


_READ_CHUNK_BYTES = 64 * 1024


def _iter_capped_lines(descriptor: int) -> Iterator[bytes]:
    """Lineas completas (sin el salto) del fichero, en UNA pasada desde el byte 0 por `descriptor`.

    Termina sin mas en la primera linea que excede `_TAIL_WINDOW_BYTES` (el mismo tope que `_read_tail`; una
    linea legitima mide unos 300 bytes, asi que una mayor ya es forjada): quien lo usa trata lo que falte como
    ausente y niega, que es el lado seguro. Con el tope en todas las lineas, la memoria y el tiempo con el
    bloqueo tomado quedan acotados. Un resto final sin salto de linea no se entrega.
    """
    os.lseek(descriptor, 0, os.SEEK_SET)
    pending = bytearray()
    while True:
        chunk = os.read(descriptor, _READ_CHUNK_BYTES)
        if not chunk:
            return
        position = 0
        while True:
            end = chunk.find(b"\n", position)
            if end == -1:
                pending += chunk[position:]
                if len(pending) > _TAIL_WINDOW_BYTES:
                    return
                break
            pending += chunk[position:end]
            if len(pending) > _TAIL_WINDOW_BYTES:
                return
            yield bytes(pending)
            pending.clear()
            position = end + 1


def _read_line_hashes(descriptor: int, tail: _FileTail, first: int, last: int) -> dict[int, str | None]:
    """`sha256` de las lineas `first..last` en UNA sola pasada por el descriptor; `None` si falta o no es valida.

    La generacion N es la linea N (el diario empieza en 1 sin huecos). Una linea ilegible o con otra generacion
    cuenta como ausente: quien lo usa niega, que es lo conservador. El coste es O(lineas hasta `last`), no
    O(k * lineas): un tramo largo (el diario entero, `after=0`) no se vuelve cuadratico con el bloqueo puesto.
    """
    hashes: dict[int, str | None] = {generation: None for generation in range(first, last + 1)}
    if first <= tail.last_generation <= last:
        hashes[tail.last_generation] = tail.last_sha256
    start = max(first, 1)
    stop = min(last, tail.last_generation - 1)
    if start > stop:
        return hashes
    for line_number, raw in enumerate(_iter_capped_lines(descriptor), start=1):
        if line_number > stop:
            break
        if line_number < start:
            continue
        try:
            fields = parse_line(raw.decode("utf-8"))
        except (JournalFormatError, UnicodeDecodeError):
            continue
        if int(fields["generation"]) == line_number:
            hashes[line_number] = str(fields["sha256"])
    return hashes


class LockedLineReader:
    """Lector de lineas sobre el descriptor que `flush` tiene bloqueado; es el 2o argumento del callback.

    Se llama como funcion (`reader(generacion)`) y ademas da `hashes(first, last)`, el tramo en una pasada.
    `close` lo invalida y ESPERA a que acabe cualquier lectura o escritura en curso (`run_in_use`): es lo que
    permite a `flush` cerrar el descriptor sin esperar a la base de datos del callback, solo a los hilos que lo
    usan de verdad.
    """

    def __init__(self, descriptor: int, tail: _FileTail) -> None:
        self._descriptor = descriptor
        self._tail = tail
        # Reentrante: `run_in_use` envuelve una escritura que a su vez lee por este mismo lector, en el mismo hilo.
        self._in_use = threading.RLock()
        self._closed = False

    def __call__(self, generation: int) -> str | None:
        return self.hashes(generation, generation)[generation]

    def hashes(self, first: int, last: int) -> dict[int, str | None]:
        with self._in_use:
            if self._closed:
                raise JournalUnavailable("lectura del diario sobre un descriptor ya cerrado")
            return _read_line_hashes(self._descriptor, self._tail, first, last)

    def run_in_use(self, work: Callable[[], None]) -> None:
        """Ejecuta `work` (en el hilo que llama) ocupando el testigo de uso: `close` espera a que termine.

        Es lo que impide que `flush` suelte el cerrojo mientras un hilo que sobrevivio a una cancelacion escribe
        el checkpoint: si el lector ya esta cerrado, `work` no llega a ejecutarse.
        """
        with self._in_use:
            if self._closed:
                raise JournalUnavailable("escritura del checkpoint sobre un diario ya soltado")
            work()

    def close(self) -> None:
        with self._in_use:
            self._closed = True


_READ_MIRROR_SQL = text("SELECT instance_id, journal_generation FROM security_journal_state")
_READ_MAX_APPENDED_SQL = text(
    "SELECT MAX(generation) FROM security_journal_entry WHERE journaled_at IS NOT NULL"
)
_READ_PENDING_SQL = text(
    "SELECT generation, kind, subject_digest, digest_key_version, payload, at "
    "FROM security_journal_entry WHERE journaled_at IS NULL ORDER BY generation ASC"
)
_MARK_JOURNALED_SQL = text(
    "UPDATE security_journal_entry SET journaled_at = now() "
    "WHERE generation = :generation AND journaled_at IS NULL"
)
_SELECT_UNJOURNALED_SQL = text(
    "SELECT generation FROM security_journal_entry WHERE generation IN :generations AND journaled_at IS NULL"
).bindparams(bindparam("generations", expanding=True))


async def unjournaled_generations(engine: AsyncEngine, generations: Sequence[int]) -> list[int]:
    """Las `generations` dadas cuya fila del espejo sigue con `journaled_at IS NULL` (aun no volcadas al fichero).

    Es una identidad, no un recuento: `flush` devuelve cuantas lineas anexo EN TOTAL, y las filas que otro vaciador
    ya anexo no cuentan. Vacia si no queda ninguna (o si no se pregunta por ninguna)."""
    if not generations:
        return []
    async with engine.connect() as connection:
        rows = await connection.execute(_SELECT_UNJOURNALED_SQL, {"generations": list(generations)})
        return sorted(int(row.generation) for row in rows.all())


_SELECT_OLDEST_UNJOURNALED_SQL = text(
    "SELECT generation FROM security_journal_entry WHERE journaled_at IS NULL ORDER BY generation ASC LIMIT 1"
)


async def any_unjournaled_generation(engine: AsyncEngine) -> list[int]:
    """La generacion mas antigua del espejo que sigue sin volcar al fichero, de CUALQUIER escritor; vacia si no hay.

    Es la pregunta de quien no tiene generaciones propias que verificar (`unjournaled_generations` con la lista
    vacia no mira nada). Cubre CUALQUIER fila sin volcar, de cualquier escritor, incluidas las que otro proceso
    (`api`) confirme despues del vaciado y antes de esta consulta; no depende de que exista un hueco de generaciones
    (la asignacion esta serializada). Esa carrera puede dar una falsa alarma, que se acepta: el texto del comando solo
    afirma que no se pudo confirmar el volcado. Devuelve una lista, como la hermana, para que quien la llama decida
    con la misma comprobacion."""
    async with engine.connect() as connection:
        rows = await connection.execute(_SELECT_OLDEST_UNJOURNALED_SQL)
        return [int(row.generation) for row in rows.all()]


@dataclass(frozen=True, slots=True)
class ServiceFlush:
    """Politica del vaciado de SERVICIO (arranque y vaciado periodico): la estricta.

    Fuera de una restauracion el fichero NUNCA va por delante del espejo, asi que verlo asi es `JournalCorrupt`,
    y una pendiente que ya esta en el fichero solo puede ser la ULTIMA linea (`_require_row_is_file_tail`).
    """


@dataclass(frozen=True, slots=True)
class ReconciliationFlush:
    """Politica del paso 2 de la reconciliacion (ADR-0004 §8.4): admite el fichero por delante del espejo.

    Es la condicion que DEFINE una base restaurada de una copia anterior (`J_max > H_db`), asi que aqui no es
    corrupcion. No es una validacion mas debil, es otra y mas especifica: una pendiente que ya esta en el fichero
    se compara con la linea de SU PROPIA generacion (`file_fields[generacion - 1]`, ya leidas y validadas por el
    paso 1), no con la cola. Lo que no coincida sigue siendo fallo cerrado. La instancia sigue verificandose.
    Si el fichero va por detras (disparada por S1/S3, ventana de ADR-0004 §8.2) las filas que faltan se anexan
    igual que en el servicio.
    """

    file_fields: Sequence[Mapping[str, Any]]


FlushPolicy = ServiceFlush | ReconciliationFlush
SERVICE_FLUSH = ServiceFlush()


#: El segundo argumento es SIEMPRE el `LockedLineReader` de `flush`: quien firma bajo el cerrojo necesita su
#: testigo de uso (`run_in_use`), asi que un callable cualquiera no sirve.
OnAppended = Callable[[_FileTail, LockedLineReader], Awaitable[None]]

#: Tras cancelar el callback, tiempo maximo que se espera a que termine de deshacerse (su espera de la base).
_CANCEL_UNWIND_SECONDS = 5.0


def read_journal_line_hashes(journal_file: Path, first: int, last: int) -> dict[int, str | None]:
    """`sha256` de las lineas `first..last` leidas bajo el bloqueo del diario; `None` si falta o no es valida.

    Es el lector del arranque (que no tiene ya el cerrojo); `flush` da al callback el equivalente por el
    descriptor que ya lo tiene. Bloquea hasta `LOCK_TIMEOUT_SECONDS`: desde asyncio, con `asyncio.to_thread`.
    """
    descriptor = open_journal_for_read(journal_file)
    try:
        lock = _ExclusiveFileLock(descriptor)
        lock.acquire()
        try:
            tail = _read_tail(descriptor)
            return _read_line_hashes(descriptor, tail, first, last)
        finally:
            lock.release()
    finally:
        os.close(descriptor)


async def _cancel_and_unwind(task: asyncio.Future[None]) -> None:
    """Cancela `task` y espera, con limite, a que se deshaga; el llamante relanza UNA cancelacion al final.

    Solo se absorben cancelaciones mientras la tarea se deshace (acotado por `_CANCEL_UNWIND_SECONDS`). Que un
    hilo siga usando el descriptor no se espera aqui: lo cubre `LockedLineReader.close`. Antes se esperaba el
    callback ENTERO, base de datos incluida, y una base colgada hacia el apagado incancelable.
    """
    task.cancel()
    deadline = time.monotonic() + _CANCEL_UNWIND_SECONDS
    while not task.done():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            await asyncio.wait([task], timeout=remaining)
        except asyncio.CancelledError:
            continue
    if task.done() and not task.cancelled():
        task.exception()  # consumida: el llamante ya esta propagando una cancelacion


async def _wait_until_reader_idle(reader: LockedLineReader) -> None:
    """Cierra `reader` esperando a la lectura en curso, y SOLO a ella: es la unica absorcion de cancelaciones.

    Espera a lo que ocupa el testigo (`hashes` y `run_in_use`): una pasada de lectura con tope por linea, o la
    escritura entera del checkpoint (`write_checkpoint`, que lee por este lector), nunca la base de datos. El
    cierre va a un hilo para no detener el bucle de eventos mientras otro hilo lee o escribe.
    """
    closing = asyncio.ensure_future(asyncio.to_thread(reader.close))
    while not closing.done():
        try:
            await asyncio.wait([closing])
        except asyncio.CancelledError:
            continue
    closing.result()


async def flush(
    engine: AsyncEngine,
    journal_file: Path,
    on_appended: OnAppended | None = None,
    policy: FlushPolicy = SERVICE_FLUSH,
) -> int:
    """B2: con el `flock` puesto, anexa TODAS las pendientes en orden y devuelve cuantas anexo.

    Se detiene en el primer hueco (una transaccion aun sin confirmar tiene su `generation` por debajo).
    H2: llama a `on_appended` con la cola leida SIN soltar el bloqueo, para que el checkpoint se escriba en el
    mismo orden que el fichero. N2: se llama tambien si no anexo nada, porque un checkpoint puede ir atrasado
    respecto a la cola (fallo anterior al escribirlo); el callback decide si le toca hacer algo (una cola
    vacia trae `instance_id None`). Lo que lance `on_appended` se propaga: lo gestiona el llamante.

    El segundo argumento del callback devuelve el `sha256` de la linea de una generacion (o `None` si no esta)
    leyendo por ESTE MISMO descriptor, el que ya tiene el bloqueo. Abrir el fichero otra vez desde el callback
    pediria un segundo bloqueo que choca con el del propio proceso y espera hasta el limite de tiempo.
    `test_flush_llama_a_on_appended_con_el_bloqueo_puesto` fija solo eso: que ese segundo `acquire` lanza
    `JournalLockTimeout`. Las clases de error de fondo (`BlockingIOError` en Linux, `PermissionError` en
    Windows) son una medicion hecha a mano en las dos plataformas, no algo que esa prueba afirme. Lo que SI se salta el bloqueo en Windows es el lector
    de `_read_journal_bytes` (`reconcile.py`), a proposito y con su rama documentada: reutilizarlo desde el
    callback saldria verde en Windows y se colgaria en Linux.

    El callback es una corrutina que `flush` ESPERA con el bloqueo puesto: puede hacer trabajo de base de datos
    bajo el cerrojo (leer filas que otro proceso no puede marcar mientras tanto) y debe mandar a
    `asyncio.to_thread` las lecturas de fichero. Es valido porque el bloqueo pertenece al descriptor, no al hilo.
    El bucle de eventos NO se detiene mientras el hilo usa el descriptor: lo que espera es esta corrutina. La
    seguridad depende de que el descriptor sea LOCAL a `flush`: nadie mas lo ve, y `flush` no lo cierra hasta
    que el lector queda libre (`_wait_until_reader_idle`). Eso NO exige que el callback haya terminado: con una
    cancelacion, `_cancel_and_unwind` lo espera como mucho `_CANCEL_UNWIND_SECONDS` y puede seguir vivo despues.
    Si `flush` se cancela, se cancela el callback y se espera (con limite) a que se deshaga; el descriptor no se
    cierra mientras un hilo lo lea (`LockedLineReader.close`). Se relanza una cancelacion.
    """
    descriptor = os.open(journal_file, os.O_RDWR | os.O_APPEND | os.O_CREAT | _O_BINARY, 0o600)
    lock = _ExclusiveFileLock(descriptor)
    try:
        await asyncio.to_thread(lock.acquire)
        try:
            appended = await _append_pending(engine, descriptor, policy)
            if on_appended is not None:
                tail = _read_tail(descriptor)
                reader = LockedLineReader(descriptor, tail)
                callback = asyncio.ensure_future(on_appended(tail, reader))
                try:
                    await asyncio.shield(callback)
                except asyncio.CancelledError:
                    await _cancel_and_unwind(callback)
                    raise
                finally:
                    # Espera a los hilos que lean por el descriptor y veta los que lleguen despues: es lo que
                    # hace seguro soltar el bloqueo y cerrar el descriptor.
                    await _wait_until_reader_idle(reader)
            return appended
        finally:
            lock.release()
    finally:
        lock.cancel()  # N3: antes de cerrar, para que un sondeo vivo no toque un descriptor reutilizado
        os.close(descriptor)


def append_lines_to_journal(
    journal_file: Path,
    build_lines: Callable[[_FileTail], Sequence[str]],
    on_written: Callable[[], None] | None = None,
) -> None:
    """Anexa al fichero las lineas que `build_lines(cola)` devuelve: cerrojo exclusivo, cola, escritura y `fsync`.

    Es la UNICA via publica de escribir el fichero fuera de `flush` (ADR-0044 decision 9). No sabe nada de tipos ni
    digests: quien llama decide QUE se escribe y construye las lineas (ya sin salto final) a partir de la cola leida
    BAJO el cerrojo, de modo que `generation` y `prev` continuan la cola real. El fichero tiene que existir.

    `on_written` se llama INMEDIATAMENTE despues del `fsync`, con el cerrojo aun puesto y en el hilo que escribe: es la
    unica forma honesta de saber que los bytes estan en disco. Marcarlo al RETORNAR miente cuando falla el
    `lock.release()` o el `os.close()` (lanzan `OSError` con la linea ya escrita). Es el patron de `flush` con
    `on_appended`. Debe ser trivial y no lanzar; si lanza, la linea sigue escrita y se propaga lo que lance.
    No se llama si `build_lines` devuelve una lista vacia ni si la escritura falla (se deshace).

    Sincrona y bloqueante (hasta `LOCK_TIMEOUT_SECONDS`). Lanza `OSError`, `JournalLockTimeout` o `JournalCorrupt`.
    Si `build_lines` lanza o devuelve una lista vacia, no se escribe nada.
    """
    descriptor = os.open(journal_file, os.O_RDWR | os.O_APPEND | _O_BINARY)
    lock = _ExclusiveFileLock(descriptor)
    try:
        lock.acquire()
        try:
            lines = build_lines(_read_tail(descriptor))
            if lines:
                size_before = os.lseek(descriptor, 0, os.SEEK_END)
                try:
                    _write_fully(descriptor, ("\n".join(lines) + "\n").encode("utf-8"))
                    os.fsync(descriptor)
                except BaseException:
                    # Una escritura a medias deja bytes sin salto final y `api` no arranca (`JournalCorrupt`):
                    # devolver el fichero a su tamano convierte un diario corrupto en un fallo repetible.
                    os.ftruncate(descriptor, size_before)
                    raise
                if on_written is not None:
                    on_written()
        finally:
            lock.release()
    finally:
        lock.cancel()
        os.close(descriptor)


class JournalAlreadyHasContent(Exception):
    """`write_new_journal` encontro el fichero con contenido bajo el cerrojo; no se ha tocado."""


class JournalWrittenButNotClosed(OSError):
    """El `fsync` de `write_new_journal` fue bien (el diario ESTA entero en disco) pero fallo despues, al soltar el
    cerrojo o cerrar el descriptor. El fichero no se toca: quien captura debe decir que esta escrito, no que se repita."""


def write_new_journal(journal_file: Path, lines: Sequence[str]) -> None:
    """Crea el fichero bajo el cerrojo exclusivo, lo escribe entero y lo sincroniza; si falla lo deja como estaba.

    Existe ademas de `append_lines_to_journal` porque esta CREA el fichero y la otra exige que exista: no se unifican.
    Se vuelve a comprobar que esta vacio ya con el cerrojo puesto (otro proceso pudo crearlo entre la primera
    comprobacion del llamante y esta); si tiene contenido lanza `JournalAlreadyHasContent` sin tocarlo ni borrarlo.
    Si la escritura (hasta el `fsync`) falla se trunca a 0 y se borra el fichero solo si lo creo esta llamada.

    Un `OSError` DESPUES del `fsync` (soltar el cerrojo, cerrar) se relanza como `JournalWrittenButNotClosed`, que es
    un `OSError`: el fichero esta completo y no se deshace. Aqui es una excepcion y no un callback porque el llamante
    (`rebuild.py`) no pasa nada a la primitiva; la marca vive en la propia primitiva igualmente.
    """
    written = False

    def mark_written() -> None:
        nonlocal written
        written = True

    try:
        _write_new_journal(journal_file, lines, mark_written)
    except JournalWrittenButNotClosed:
        raise
    except OSError as error:
        if written:
            raise JournalWrittenButNotClosed(
                f"el diario se escribio y sincronizo pero fallo despues ({type(error).__name__})"
            ) from error
        raise


def _write_new_journal(journal_file: Path, lines: Sequence[str], on_written: Callable[[], None]) -> None:
    existed = journal_file.exists()
    journal_file.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(journal_file, os.O_RDWR | os.O_CREAT | _O_BINARY, 0o600)
    lock = _ExclusiveFileLock(descriptor)
    failed = False
    try:
        try:
            lock.acquire()
        except BaseException:
            failed = True
            raise
        try:
            if os.fstat(descriptor).st_size > 0:
                # Es de otro: ni se toca ni se borra.
                raise JournalAlreadyHasContent(f"El diario de seguridad {journal_file} ya tiene contenido.")
            try:
                _write_fully(descriptor, ("\n".join(lines) + "\n").encode("utf-8"))
                os.fsync(descriptor)
            except BaseException:
                failed = True
                os.ftruncate(descriptor, 0)
                raise
            on_written()
        finally:
            lock.release()
    finally:
        lock.cancel()
        os.close(descriptor)
        if failed and not existed:
            try:
                journal_file.unlink()
            except OSError:
                logger.error("security_journal.write_new_cleanup_failed path=%s", journal_file)


def _require_same_instance(tail: _FileTail, instance_id: object) -> None:
    """H1/B2: el fichero solo vale si es el de esta base. Sin datos en el mensaje."""
    if tail.instance_id is not None and tail.instance_id != str(instance_id):
        raise JournalCorrupt("el diario pertenece a otra instancia que el espejo; no se marca nada")


def _require_tail_matches_mirror(tail: _FileTail, instance_id: object, mirror_generation: int) -> None:
    _require_same_instance(tail, instance_id)
    # El contador y la fila se confirman juntos, asi que el fichero nunca puede ir por delante del espejo
    # salvo base restaurada de una copia anterior.
    if tail.last_generation > mirror_generation:
        raise JournalCorrupt("el diario va por delante del espejo (base restaurada?); no se marca nada")


def _require_row_is_in_file(row: Any, file_fields: Sequence[Mapping[str, Any]], instance_id: object) -> None:
    """Reconciliacion: la pendiente tiene que ser, byte a byte, la linea de su generacion; si no, no se marca."""
    generation = int(row.generation)
    if generation > len(file_fields):
        raise JournalCorrupt("una pendiente no figura en el diario leido; no se marca nada")
    previous_hash = GENESIS_PREV if generation == 1 else str(file_fields[generation - 2]["sha256"])
    _, expected_hash = build_line_from_mirror_row(row, instance_id, previous_hash)
    if expected_hash != str(file_fields[generation - 1]["sha256"]):
        raise JournalCorrupt("la linea del diario de una pendiente no coincide con la fila; no se marca nada")


def build_line_from_mirror_row(row: Any, instance_id: object, previous_hash: str) -> tuple[str, str]:
    """Linea del diario de una fila del espejo, y su sha256. Es la UNICA construccion: vaciado, reconciliacion,
    comprobacion de arranque y reconstruccion la comparten, y de ahi sale que la reconstruccion sea byte a byte."""
    payload = json.loads(row.payload) if isinstance(row.payload, str) else row.payload
    return build_line(
        kind=row.kind,
        instance_id=instance_id,
        generation=row.generation,
        at=row.at,
        subject_digest=None if row.subject_digest is None else bytes(row.subject_digest),
        digest_key_version=row.digest_key_version,
        payload=payload,
        prev=previous_hash,
    )


def _require_row_is_file_tail(row: Any, tail: _FileTail, instance_id: object) -> None:
    """Vaciado interrumpido: la pendiente solo puede ser la ULTIMA linea del fichero, con el mismo contenido.

    Se marca despues de cada escritura, asi que una pendiente por debajo de la cola no es un vaciado
    interrumpido. Se recalcula el sha256 con el `prev` de la cola; no hace falta leer el resto del fichero.
    """
    if row.generation != tail.last_generation:
        raise JournalCorrupt("una pendiente anterior a la cola ya esta en el fichero; no se marca nada")
    _, expected_hash = build_line_from_mirror_row(row, instance_id, tail.prev)
    if expected_hash != tail.last_sha256:
        raise JournalCorrupt("la ultima linea del diario no coincide con la fila pendiente; no se marca nada")


def _write_fully(descriptor: int, data: bytes) -> None:
    """L1: `os.write` puede escribir menos de lo pedido; se repite hasta completar la linea.

    Si una escritura no avanza (0 bytes) se lanza `OSError` ANTES de que el llamante marque `journaled_at`.
    """
    view = memoryview(data)
    while view:
        written = os.write(descriptor, view)
        if written <= 0:
            raise OSError("escritura del diario sin progreso")
        view = view[written:]


async def _append_pending(engine: AsyncEngine, descriptor: int, policy: FlushPolicy = SERVICE_FLUSH) -> int:
    tail = _read_tail(descriptor)
    appended = 0
    async with engine.connect() as connection:
        mirror = (await connection.execute(_READ_MIRROR_SQL)).one()
        instance_id = mirror.instance_id
        if isinstance(policy, ReconciliationFlush):
            _require_same_instance(tail, instance_id)
        else:
            _require_tail_matches_mirror(tail, instance_id, int(mirror.journal_generation))
        max_appended = (await connection.execute(_READ_MAX_APPENDED_SQL)).scalar_one()
        if max_appended is not None and int(max_appended) > tail.last_generation:
            # Al fichero le faltan lineas que el espejo dio por anexadas (truncado). Sin esto la pendiente
            # siguiente no es contigua a la cola y el bucle de abajo pararia en silencio, sin anexar nada mas.
            raise JournalCorrupt("el diario va por detras de lo que el espejo dio por anexado; no se marca nada")
        pending = (await connection.execute(_READ_PENDING_SQL)).all()
        await connection.rollback()  # cierra la lectura; el marcado va en transacciones cortas
        last_generation, previous_hash = tail.last_generation, tail.last_sha256
        for row in pending:
            if row.generation <= last_generation:
                # Ya esta en el fichero (vaciado interrumpido antes de marcar): solo se marca, si es la misma.
                if isinstance(policy, ReconciliationFlush):
                    _require_row_is_in_file(row, policy.file_fields, instance_id)
                else:
                    _require_row_is_file_tail(row, tail, instance_id)
                await connection.execute(_MARK_JOURNALED_SQL, {"generation": row.generation})
                await connection.commit()
                continue
            if row.generation != last_generation + 1:
                break
            if row.kind == _OVERRIDDEN_KIND:
                # Una fila legitima de esta clase ya esta en el fichero (nacio alli y el paso 8 de la reconciliacion
                # la copio), asi que cae por debajo de la cola y se MARCA arriba. Una que se anexaria solo puede
                # haberse forjado en el espejo por SQL, saltandose `stage`; anexarla anularia el borrado.
                raise JournalCorrupt(
                    f"la generacion {row.generation} es de clase {_OVERRIDDEN_KIND} y esta clase no puede nacer en "
                    "el espejo, solo en el fichero desde la consola; no se anexa"
                )
            line, line_hash = build_line_from_mirror_row(row, instance_id, previous_hash)
            _write_fully(descriptor, (line + "\n").encode("utf-8"))
            os.fsync(descriptor)
            await connection.execute(_MARK_JOURNALED_SQL, {"generation": row.generation})
            await connection.commit()
            last_generation, previous_hash = row.generation, line_hash
            appended += 1
    return appended
