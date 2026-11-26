"""Pasos 1 y 2 de la reconciliacion tras restaurar (M25 P4-3, ADR-0004 §8.4).

Vive en este paquete porque nombra `journal.jsonl` (la prueba de escritor unico lo prohibe fuera de el).

Orden: el paso 1 lee el fichero ANTES de que el paso 2 le anexe nada. No hace falta releerlo despues: lo que el
paso 2 anexa son tombstones que ya estan en la base, y el paso 3 los insertaria con `ON CONFLICT DO NOTHING`.

Paso 1 aqui NO incluye la fusion con una exportacion aportada por el operador (§8.4 paso 1, «Reparto del paso 1
entre P4 y P9» en docs/specifications/m25-backup.md): eso es de P9, porque solo existe en los caminos de perdida
y necesita la mecanica de importar. No es un olvido.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.audit.tombstone import compute_subject_digest
from melora.platform.keyring import Keyring
from melora.platform.security_journal.format import JournalFormatError, build_line, parse_line, validate_chain
from melora.platform.security_journal.writer import (
    LOCK_TIMEOUT_SECONDS,
    JournalCorrupt,
    JournalLockTimeout,
    ReconciliationFlush,
    _LOCK_POLL_SECONDS,
    _FileTail,
    _require_same_instance,
    append_lines_to_journal,
    flush,
    open_journal_for_read,
)

USER_DELETED_KIND = "user_deleted"
TOMBSTONES_OVERRIDDEN_KIND = "tombstones_overridden"
_USER_DISABLED_KIND = "user_disabled"
# El diario es el registro forense: esta linea la escribe la orden `restore-historical`, no un administrador.
# Ningun lector mira `via` (`reapply_plan`: «el payload no decide nada»).
_USER_DISABLED_PAYLOAD = {"via": "restore_historical"}


class JournalReconciliationError(RuntimeError):
    """Fallo cerrado de la reconciliacion: el diario no es fiable o el llavero no lo cubre. Sin datos de usuario."""


@dataclass(frozen=True, slots=True)
class EffectiveRecord:
    """Un `user_deleted` no superado por un `tombstones_overridden` posterior."""

    generation: int
    subject_digest: bytes
    digest_key_version: int
    at: str
    payload: dict[str, Any]


def _read_journal_bytes(journal_file: Path, timeout_seconds: float | None = None) -> bytes:
    """Lee el fichero entero bajo `flock` COMPARTIDO, para no ver la ultima linea a medias de un escritor.

    BAJA-4: el escritor (`writer.flush`) anexa bajo `flock` exclusivo; sin cerrojo aqui un lector concurrente
    podia ver una linea truncada y el arranque se negaba por «cadena no valida» (fallo cerrado espurio).
    Compartido y no exclusivo: dos lectores no se excluyen. Se abre `O_RDONLY` porque `flock` funciona sobre un
    descriptor de solo lectura, tambien en un montaje `:ro`.

    En Windows (solo desarrollo) no se toma cerrojo: `msvcrt.locking` no tiene modo compartido, y uno exclusivo
    haria que dos lectores se excluyeran. Alli el unico despliegue es monoproceso.

    `JournalLockTimeout` (L5) si el escritor retiene el cerrojo mas de `LOCK_TIMEOUT_SECONDS`.
    """
    descriptor = open_journal_for_read(journal_file)
    try:
        if sys.platform == "win32":
            return _read_all(descriptor)
        import fcntl

        limit = LOCK_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
        deadline = time.monotonic() + limit
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise JournalLockTimeout("no se obtuvo el bloqueo del diario de seguridad a tiempo") from None
                time.sleep(_LOCK_POLL_SECONDS)
        try:
            return _read_all(descriptor)
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def _read_all(descriptor: int) -> bytes:
    chunks: list[bytes] = []
    while chunk := os.read(descriptor, 1 << 20):
        chunks.append(chunk)
    return b"".join(chunks)


def read_journal_fields(journal_file: Path) -> list[dict[str, Any]]:
    """Lee y valida la cadena entera y devuelve las lineas parseadas, de la generacion 1 a la ultima.

    Fallo cerrado (`JournalReconciliationError`) si el fichero falta, esta vacio, la cadena esta rota o no se
    obtiene el cerrojo de lectura a tiempo.
    """
    try:
        lines = _read_journal_bytes(journal_file).decode("utf-8").splitlines()
    except JournalLockTimeout as error:
        raise JournalReconciliationError(f"no se puede leer el diario de seguridad: {error}") from error
    except (OSError, UnicodeDecodeError, JournalCorrupt) as error:
        raise JournalReconciliationError(
            f"no se puede leer el diario de seguridad ({type(error).__name__})"
        ) from error
    if not lines:
        raise JournalReconciliationError("el diario de seguridad esta vacio")
    try:
        validate_chain(lines)
        return [parse_line(line) for line in lines]
    except JournalFormatError as error:
        raise JournalReconciliationError(f"la cadena del diario de seguridad no es valida: {error}") from error


def read_effective_records(journal_file: Path, keyring: Keyring) -> list[EffectiveRecord]:
    """Paso 1: valida la cadena, comprueba el llavero y devuelve los registros vigentes por generacion.

    Fallo cerrado (`JournalReconciliationError`) si el fichero falta o esta vacio, la cadena esta rota, o algun
    registro vigente usa una `digest_key_version` que el llavero no tiene (S5).
    """
    records = [
        EffectiveRecord(
            generation=fields["generation"],
            subject_digest=bytes.fromhex(fields["subject_digest"]),
            digest_key_version=fields["digest_key_version"],
            at=fields["at"],
            payload=fields["payload"],
        )
        for fields in effective_user_deleted(read_journal_fields(journal_file))
    ]

    missing = sorted({record.digest_key_version for record in records} - keyring.versions)
    if missing:
        raise JournalReconciliationError(
            f"el llavero no tiene la(s) version(es) {missing} de clave de digest que usa el diario"
        )
    return records


def effective_user_deleted(parsed: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Los `user_deleted` vigentes de unas lineas YA parseadas (`parse_line`), en orden de generacion.

    Unico sitio que decide la vigencia: un `user_deleted` deja de serlo cuando un `tombstones_overridden` de una
    generacion POSTERIOR supera su digest. Lo usan `read_effective_records` y la comprobacion de fusion de la
    importacion del diario (`journal_import`), para que no puedan derivar.

    Pura, y trabaja con lo que devuelve `parse_line`: `subject_digest` en HEXADECIMAL. Devuelve los mismos dicts, sin
    convertir; quien necesite bytes (`read_effective_records`) convierte al construir su `EffectiveRecord`.
    Fallo cerrado (`JournalReconciliationError`) si un `tombstones_overridden` trae `subject_digests` mal formado.
    """
    lines = list(parsed)
    last_override_generation: dict[str, int] = {}
    for fields in lines:
        if fields["kind"] == TOMBSTONES_OVERRIDDEN_KIND:
            for digest in _overridden_digests(fields):
                last_override_generation[digest] = fields["generation"]
    return [
        fields
        for fields in lines
        if fields["kind"] == USER_DELETED_KIND
        and last_override_generation.get(fields["subject_digest"], 0) < fields["generation"]
    ]


def _overridden_digests(fields: dict[str, Any]) -> set[str]:
    """Los digests que supera un `tombstones_overridden`: el del sujeto de la linea y `payload.subject_digests`.

    El formato `v:1` obliga a que la linea lleve un sujeto, y la especificacion habla de una lista de digests;
    se admiten las dos formas y se unen.
    """
    digests = {fields["subject_digest"]}
    listed = fields["payload"].get("subject_digests", [])
    if not isinstance(listed, list) or not all(isinstance(item, str) for item in listed):
        raise JournalReconciliationError("tombstones_overridden con subject_digests mal formado")
    digests.update(item.lower() for item in listed)
    return digests


@dataclass(frozen=True, slots=True)
class OverrideRecord:
    """Un `tombstones_overridden` por construir: el sujeto de la linea, su version y todos los digests que supera."""

    subject_tombstone_id: uuid.UUID
    digest_key_version: int
    payload: dict[str, Any]


def plan_overridden_records(chosen: Iterable[tuple[uuid.UUID, bytes, int]]) -> list[OverrideRecord]:
    """Reparte los tombstones elegidos `(id, subject_digest, digest_key_version)` en un registro por version.

    Esta funcion es publica, es PURA y recibe los digests POR PARAMETRO: no comprueba de donde vienen. **Quien
    impone el origen es su unico llamador**, `append_overridden_to_journal`, que resuelve las generaciones contra
    `read_effective_records` antes de llamarla y cruza despues el resultado. Quien la llame desde otro sitio no tiene
    garantia alguna de esta funcion.

    (Esta frase decia «hoy no tiene ningun llamador», cierto durante la hora en que la mitad que escribia en el
    espejo estuvo retirada y falso en cuanto se escribio el productor del fichero. Lo encontro la revision, y es la
    clase de frase que invita a creer que la funcion es codigo muerto y que nadie impone el origen.)

    **Y el origen correcto es el DIARIO, no `user_tombstone`.** Medido: el borrado elimina la fila de `app_user`
    (`0064:219`), asi que un candidato a resucitar tiene su borrado posterior a la copia y su tombstone NO esta en
    la base restaurada — lo inserta el paso 3. El `payload["tombstone"]` de cada `user_deleted` del diario lleva
    `id`, `subject_digest`, `digest_key_version`, `pseudonym` y `deleted_at` (ver `_tombstone_values`), o sea las
    tripletas que esta funcion pide. El diario esta encadenado por hash y verificado con el punto de control.

    Una linea lleva UN sujeto con UNA `digest_key_version`. Una linea por version, de la menor a la mayor, porque
    asi el campo `digest_key_version` no miente sobre los digests que acompana. OJO con lo que eso NO es: el lector
    (`_overridden_digests`) une los digests SIN mirar la version, asi que una sola linea con versiones mezcladas
    daria el mismo resultado observable; ninguna prueba lo distingue. Es una decision de veracidad del campo, no un
    comportamiento que el lector exija.

    Sujeto de cada linea: el tombstone de menor digest de su version (orden de bytes, que es el del hex en
    minusculas; a igualdad, el menor id). TODOS los digests de la version van en `payload["subject_digests"]`,
    ordenados y con el del sujeto incluido (la union del lector lo hace idempotente). Determinista.

    Fallo cerrado (`JournalReconciliationError`) con seleccion vacia, id que no sea `UUID`, digest que no sea
    `bytes` de 32 o version que no sea un entero >= 1. Los mensajes no llevan digests.
    """
    by_version: dict[int, set[tuple[bytes, uuid.UUID]]] = {}
    for position, (tombstone_id, digest, version) in enumerate(chosen):
        if not isinstance(tombstone_id, uuid.UUID):
            raise JournalReconciliationError(f"tombstone elegido {position}: el id no es un UUID")
        if not isinstance(digest, bytes) or len(digest) != _SUBJECT_DIGEST_BYTES:
            raise JournalReconciliationError(f"tombstone elegido {position}: el digest no mide {_SUBJECT_DIGEST_BYTES} bytes")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise JournalReconciliationError(f"tombstone elegido {position}: digest_key_version no es un entero >= 1")
        by_version.setdefault(version, set()).add((digest, tombstone_id))
    if not by_version:
        raise JournalReconciliationError("no hay tombstones que anular")
    return [
        OverrideRecord(
            subject_tombstone_id=min(members)[1],
            digest_key_version=version,
            payload={"subject_digests": sorted({digest.hex() for digest, _ in members})},
        )
        for version, members in sorted(by_version.items())
    ]


def append_overridden_to_journal(
    journal_file: Path,
    keyring: Keyring,
    generations: Iterable[int],
    *,
    instance_id: uuid.UUID | str,
    at: datetime | None = None,
    disable_subjects: bool = False,
    on_written: Callable[[], None] | None = None,
) -> list[int]:
    """Anexa AL FICHERO uno o varios `tombstones_overridden` que superan los `user_deleted` de esas generaciones.

    **Por que `disable_subjects` tiene valor por omision si el unico llamador pasa `True`:** porque el camino
    `False` es la CONTRAPRUEBA. Sin la linea `user_disabled` el paso 4B de la reconciliacion vuelve a poner la
    cuenta `active` —medido: con un `user_enabled` del diario posterior al contador de la base restaurada, la
    ultima operacion del plan es `active`—, o sea que D-93 se deshacia en silencio. La prueba ejercita las dos
    ramas en el mismo sitio, y sin la rama `False` no habria forma de demostrar que la linea hace falta. **No es
    una bandera sin uso: es lo que hace que su prueba no sea vacua.**

    El llamador elige REGISTROS del diario por su generacion (la linea N es la generacion N), no digests sueltos.
    Los digests salen del `payload["tombstone"]` de cada `user_deleted` vigente (`read_effective_records`, que es la
    autoridad) y se pasan por `plan_overridden_records`. **Propiedad que se impone aqui, y solo aqui:** todo digest
    que supera una linea nueva (el del sujeto y los del payload) es el de un `user_deleted` vigente elegido; si
    alguno no casa, o una generacion elegida no es un `user_deleted` vigente, fallo cerrado antes de escribir nada.

    La generacion y el `prev` de las lineas nuevas salen de la COLA DEL FICHERO, no del contador de la base: con una
    base restaurada el contador va por detras del fichero y la generacion estaria ya ocupada (ficha P9 §0.3).

    NO toca el espejo (`security_journal_entry`): llega alli por la reproduccion del paso 8. NO toca el punto de
    control, igual que `append_missing_tombstones`.

    Los vigentes se leen ANTES de tomar el cerrojo exclusivo (`writer.append_lines_to_journal`, que es quien escribe
    el fichero): `read_effective_records` toma uno compartido sobre otro descriptor y, en Linux, se bloquearia contra
    el nuestro. Esa ventana entre la lectura y el cerrojo solo es inocua mientras no haya escritor concurrente, y
    esa premisa NO la sostiene esta funcion: la sostiene la comprobacion de «servicios parados» de la consola
    (§8.6), que se REPITE justo antes de los efectos. Con `api` en marcha la reconciliacion podria leer los
    vigentes antes de que el override exista y purgar la cuenta. Si hubiera escritor, la cadena se continua desde
    la cola real y a lo sumo la linea supera algo ya superado, que la union del lector hace idempotente. Limite
    conocido: NO se ha probado en Linux (solo en Windows, donde el lector no toma cerrojo).

    `instance_id` es el de la base: el fichero solo se escribe si su cola es de esa instancia (`_require_same_instance`,
    la misma guarda de `flush`). Lo exige el llamador porque la primitiva `append_lines_to_journal` no conoce la
    instancia esperada; sin esto, con el volumen de otra instancia se anexaria a su diario. Se comprueba BAJO el
    cerrojo, sobre la cola que se va a continuar.

    `on_written` se pasa tal cual a `append_lines_to_journal`: se llama justo tras el `fsync`, antes de soltar el
    cerrojo, para que el llamante sepa que la anulacion esta en disco aunque el cierre falle despues.

    Devuelve las generaciones de los OVERRIDES escritos (no las de los `user_disabled` opcionales). Sincrona y bloqueante (hasta `LOCK_TIMEOUT_SECONDS`): desde asyncio, usar
    `asyncio.to_thread`. Los mensajes llevan recuentos, nunca digests.
    """
    wanted = set(generations)
    effective = {record.generation: record for record in read_effective_records(journal_file, keyring)}
    if not effective:
        raise JournalReconciliationError("el diario no tiene ningun user_deleted vigente que anular")
    unknown = wanted - effective.keys()
    if unknown:
        raise JournalReconciliationError(
            f"{len(unknown)} generacion(es) elegida(s) no son un user_deleted vigente del diario"
        )

    chosen: list[tuple[uuid.UUID, bytes, int]] = []
    for generation in sorted(wanted):
        values = _tombstone_values(effective[generation])
        chosen.append((values.id, values.subject_digest, values.digest_key_version))
    plan = plan_overridden_records(chosen)

    allowed = {(digest, version) for _, digest, version in chosen}
    digest_by_id = {tombstone_id: digest for tombstone_id, digest, _ in chosen}
    for record in plan:
        superseded = {digest_by_id[record.subject_tombstone_id].hex(), *record.payload["subject_digests"]}
        stray = {digest for digest in superseded if (bytes.fromhex(digest), record.digest_key_version) not in allowed}
        if stray:
            raise JournalReconciliationError(
                f"{len(stray)} digest(s) a superar no son de un user_deleted vigente elegido"
            )

    moment = datetime.now(timezone.utc) if at is None else at
    written: list[int] = []
    # Con `disable_subjects`, tras los overrides va un `user_disabled` por (digest, version) elegido, con digests de
    # los mismos `user_deleted` vigentes ya validados. Razon: el 4B reaplica `user_enabled` posteriores a la copia
    # sobre una cuenta que el override ya no marca como resucitada; la ultima linea de estado gana (M25 P9 S2b, D-93).
    disabled_subjects = sorted({(digest, version) for _, digest, version in chosen}) if disable_subjects else []

    # El tipo de la cola, y no `Any`: es la frontera con `append_lines_to_journal`, y un `Any` ahi dejaria de
    # comprobar justo lo que se cruza. `_FileTail` es privado del MODULO pero convencion del PAQUETE —`startup.py`
    # lo anota igual en cinco sitios—, asi que anotarlo es lo consistente y renombrarlo seria ruido en tres ficheros.
    def build_lines(tail: _FileTail) -> list[str]:
        if tail.instance_id is None:
            raise JournalReconciliationError("el diario no tiene ninguna linea de la que continuar")
        _require_same_instance(tail, instance_id)
        lines: list[str] = []
        generation, previous_hash = tail.last_generation, tail.last_sha256
        for record in plan:
            generation += 1
            line, previous_hash = build_line(
                kind=TOMBSTONES_OVERRIDDEN_KIND,
                instance_id=uuid.UUID(tail.instance_id),
                generation=generation,
                at=moment,
                subject_digest=digest_by_id[record.subject_tombstone_id],
                digest_key_version=record.digest_key_version,
                payload=record.payload,
                prev=previous_hash,
            )
            lines.append(line)
            written.append(generation)
        for digest, version in disabled_subjects:
            generation += 1
            line, previous_hash = build_line(
                kind=_USER_DISABLED_KIND,
                instance_id=uuid.UUID(tail.instance_id),
                generation=generation,
                at=moment,
                subject_digest=digest,
                digest_key_version=version,
                payload=_USER_DISABLED_PAYLOAD,
                prev=previous_hash,
            )
            lines.append(line)
        return lines

    try:
        append_lines_to_journal(journal_file, build_lines, on_written)
    except (OSError, JournalLockTimeout, JournalCorrupt) as error:
        raise JournalReconciliationError(
            f"no se puede escribir el diario de seguridad ({type(error).__name__})"
        ) from error
    return written


async def append_missing_tombstones(engine: AsyncEngine, journal_file: Path) -> int:
    """Paso 2: anexa lo que el fichero no tiene y marca lo que ya tiene (filas del espejo con `journaled_at` nulo).

    Es el vaciado del escritor unico (cerrojo del diario incluido) con la politica `ReconciliationFlush`, que admite
    el fichero por delante del espejo (base restaurada) y valida cada pendiente contra la linea de su generacion.
    Las lineas salen de `read_journal_fields` (cadena ya validada); se leen aqui, antes de que este paso anexe nada.
    `engine` debe poder escribir (marca `journaled_at`). Fallo cerrado: `JournalReconciliationError`.

    Checkpoint: este camino NO lo toca. En una restauracion no se anexa nada, asi que no hay cola nueva que
    apuntar y el checkpoint vino con el volumen de instancia, igual que el fichero; reescribirlo aqui podria tapar
    justo la discrepancia que la validacion de arranque (P5) debe ver. Si el fichero iba por detras y se anexo,
    el siguiente vaciado de servicio lo pone al dia (N2: tambien sin anexar).
    """
    file_fields = await asyncio.to_thread(read_journal_fields, journal_file)
    try:
        return await flush(engine, journal_file, policy=ReconciliationFlush(file_fields))
    except JournalCorrupt as error:
        raise JournalReconciliationError(f"paso 2: {error}") from error


# Misma forma que `ck_user_tombstone_pseudonym_format` (0007).
_PSEUDONYM_FORMAT = re.compile(r"^deleted-user:[0-9A-HJKMNP-TV-Z]{26}$")
_SUBJECT_DIGEST_BYTES = 32

# El paso 3 inserta en `user_tombstone` por esta funcion `SECURITY DEFINER` (0078), que solo funciona con la
# reconciliacion reclamada (`restore_reconciliation.state = 'running'`).
#
# Ojo con el motivo, porque cambio: se eligio porque `melora_app` no puede insertar ahi (0009). Desde la enmienda de
# ADR-0004 §8.4 la reconciliacion corre como propietario, que SI podria insertar directamente, asi que la funcion ya
# no esta por el privilegio: esta por la GUARDA de estado y por concentrar en un sitio el `ON CONFLICT` y el formato
# del seudonimo. No es redundante; lo que seria un error es quitarla pensando que solo servia para el privilegio.
_INSERT_TOMBSTONE_SQL = text(
    "SELECT public.restore_journal_tombstone(:id, :subject_digest, :digest_key_version, :pseudonym, :deleted_at)"
)
_SELECT_TOMBSTONE_SQL = text(
    "SELECT id, digest_key_version, pseudonym FROM user_tombstone WHERE subject_digest = :subject_digest"
)


@dataclass(frozen=True, slots=True)
class TombstoneRestoreResult:
    inserted: int
    already_present: int


@dataclass(frozen=True, slots=True)
class _TombstoneValues:
    id: uuid.UUID
    subject_digest: bytes
    digest_key_version: int
    pseudonym: str
    deleted_at: datetime


def _tombstone_values(record: EffectiveRecord) -> _TombstoneValues:
    """Los valores de `user_tombstone` salen del `payload["tombstone"]` del diario (0064), contrastados con la linea.

    Los mensajes no llevan digests ni seudonimos: solo la generacion y el motivo.
    """
    where = f"registro user_deleted de la generacion {record.generation}"
    tombstone = record.payload.get("tombstone")
    if not isinstance(tombstone, dict):
        raise JournalReconciliationError(f"{where}: el payload no trae `tombstone`")
    try:
        values = _TombstoneValues(
            id=uuid.UUID(tombstone["id"]),
            subject_digest=bytes.fromhex(tombstone["subject_digest"]),
            digest_key_version=tombstone["digest_key_version"],
            pseudonym=tombstone["pseudonym"],
            deleted_at=datetime.fromisoformat(tombstone["deleted_at"]),
        )
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise JournalReconciliationError(
            f"{where}: el tombstone del payload esta incompleto o mal formado ({type(error).__name__})"
        ) from error
    if len(values.subject_digest) != _SUBJECT_DIGEST_BYTES:
        raise JournalReconciliationError(f"{where}: el subject_digest no mide {_SUBJECT_DIGEST_BYTES} bytes")
    if values.subject_digest != record.subject_digest or values.digest_key_version != record.digest_key_version:
        raise JournalReconciliationError(f"{where}: el tombstone del payload no coincide con la linea")
    if isinstance(values.digest_key_version, bool) or not isinstance(values.digest_key_version, int):
        raise JournalReconciliationError(f"{where}: digest_key_version no es un entero")
    if not isinstance(values.pseudonym, str) or not _PSEUDONYM_FORMAT.fullmatch(values.pseudonym):
        raise JournalReconciliationError(f"{where}: el seudonimo no tiene la forma esperada")
    if values.deleted_at.tzinfo is None:
        raise JournalReconciliationError(f"{where}: deleted_at no lleva zona horaria")
    return values


async def restore_tombstones(connection: AsyncConnection, records: list[EffectiveRecord]) -> TombstoneRestoreResult:
    """Paso 3: devuelve a `user_tombstone` los tombstones vigentes del diario, con los valores del diario.

    El llamante abre la transaccion (`engine.begin()`) con la reconciliacion reclamada (`state = 'running'`; si no,
    la funcion falla): todo o nada. Corre con `melora_owner`. La funcion deja la fila de la base (`ON CONFLICT
    (subject_digest) DO NOTHING`) cuando ya existe, asi que despues se comprueba que coincide con el diario en `id`, `pseudonym` y
    `digest_key_version`; si no, fallo cerrado (el borrado original y la re-seudonimizacion usarian seudonimos
    distintos para la misma persona). Un `id` o `pseudonym` ya usado por OTRO sujeto lo rechaza la base (UNIQUE).
    """
    values = [_tombstone_values(record) for record in records]
    inserted = 0
    mismatched = 0
    for item in values:
        parameters = {
            "id": item.id, "subject_digest": item.subject_digest,
            "digest_key_version": item.digest_key_version, "pseudonym": item.pseudonym,
            "deleted_at": item.deleted_at,
        }
        if (await connection.execute(_INSERT_TOMBSTONE_SQL, parameters)).scalar_one():
            inserted += 1
            continue
        row = (await connection.execute(_SELECT_TOMBSTONE_SQL, {"subject_digest": item.subject_digest})).one()
        if (row.id, row.pseudonym, row.digest_key_version) != (item.id, item.pseudonym, item.digest_key_version):
            mismatched += 1
    if mismatched:
        raise JournalReconciliationError(
            f"{mismatched} tombstone(s) de la base no coinciden con el diario (id, seudonimo o version de clave)"
        )
    return TombstoneRestoreResult(inserted=inserted, already_present=len(values) - inserted)


#: `revoke_reason` de lo que cierra la contencion; no es un codigo de `session.revoked` (no se notifica a nadie:
#: la instancia esta reconciliandose y ninguna sesion esta viva para recibirlo).
REVOKE_REASON_RESTORE_CONTAINMENT = "restore_containment"

_SELECT_USER_IDS_SQL = text("SELECT id FROM app_user")
_DISABLE_USERS_SQL = text(
    "UPDATE app_user SET status = 'disabled', permissions_version = permissions_version + 1, updated_at = :now "
    "WHERE id = ANY(CAST(:user_ids AS uuid[])) AND status != 'disabled'"
)
_REVOKE_ALL_SESSIONS_SQL = text(
    "UPDATE session SET revoked_at = :now, revoke_reason = :reason WHERE revoked_at IS NULL"
)
_REVOKE_ALL_REFRESH_TOKENS_SQL = text(
    "UPDATE refresh_token SET status = 'revoked', revoked_at = :now, revoke_reason = :reason "
    "WHERE status != 'revoked'"
)
# Misma definicion de «pendiente» que `invitation_manage._PENDING`.
_REVOKE_PENDING_INVITATIONS_SQL = text(
    "UPDATE invitation SET revoked_at = :now "
    "WHERE revoked_at IS NULL AND uses < max_uses AND expires_at > :now"
)
# Capa de defensa, no el hueco principal: una copia hecha por Melora EXCLUYE las filas de `credential_reset` (y de
# session, refresh_token, invitation; `EXCLUDED_TABLE_DATA`, D-389/D-390), asi que tras restaurarla esto no toca nada.
# Vale para el camino de ADR-0004 §8.4 en que el operador restaura un volcado propio y completo (`pg_dump` con todas
# las filas): ahi un vale pendiente seguiria vivo y permitiria fijar la contrasena de una identidad que el diario
# da por borrada. Misma definicion de «pendiente» que `credential_reset_access_revocation` (vivo = ni revocado, ni
# consumido, ni caducado). No usa `CredentialResetRevokeCause`: esa causa va en una entrada de auditoria por fila
# con actor, y la contencion corre sin actor y sin notificar a nadie, igual que las invitaciones (que tampoco
# auditan); la tabla no tiene columna de motivo.
_REVOKE_PENDING_CREDENTIAL_RESETS_SQL = text(
    "UPDATE credential_reset SET revoked_at = :now "
    "WHERE revoked_at IS NULL AND used_at IS NULL AND expires_at > :now"
)


@dataclass(frozen=True, slots=True)
class ContainmentResult:
    """Lo que dejo la fase A. Los `user_id` y los seudonimos solo viven aqui, en memoria: ni `repr` ni logs."""

    #: `user_id` resucitado -> seudonimo de SU tombstone, tal como lo emparejo la contencion con el diario. El paso 5
    #: consume esto en vez de volver a buscar el tombstone por otro camino (§8.5: dos formas de encontrar lo mismo).
    pseudonyms_by_user_id: Mapping[uuid.UUID, str] = field(repr=False)
    users_disabled: int
    sessions_revoked: int
    refresh_tokens_revoked: int
    invitations_revoked: int
    credential_resets_revoked: int

    @property
    def resurrected_user_ids(self) -> frozenset[uuid.UUID]:
        return frozenset(self.pseudonyms_by_user_id)


_LOCK_COUNTER_SQL = text("SELECT journal_generation FROM security_journal_state FOR UPDATE")
_READ_COUNTER_SQL = text("SELECT journal_generation FROM security_journal_state")
_COUNT_MIRROR_ABOVE_SQL = text("SELECT count(*) FROM security_journal_entry WHERE generation > :generation")
_BUMP_COUNTER_SQL = text("UPDATE security_journal_state SET journal_generation = :generation")
# Sin `ON CONFLICT`: una fila por encima del contador significaria que R-1 o R-2 estan rotos, y `DO NOTHING` lo
# taparia. `tombstone_id` sale de la subconsulta para quedar nulo cuando el `user_deleted` fue superado por un
# `tombstones_overridden` y el paso 3 no restauro su tombstone (la FK lo rechazaria).
_REPLAY_INSERT_SQL = text(
    "INSERT INTO security_journal_entry "
    "(generation, kind, subject_digest, digest_key_version, tombstone_id, payload, at, journaled_at) "
    "VALUES (:generation, :kind, :subject_digest, :digest_key_version, "
    "(SELECT id FROM user_tombstone WHERE id = :tombstone_id), CAST(:payload AS jsonb), :at, NULL)"
)
# La linea YA esta en el fichero: sin esto el vaciado la veria pendiente y la anexaria otra vez.
_REPLAY_MARK_JOURNALED_SQL = text(
    "UPDATE security_journal_entry SET journaled_at = now() WHERE generation = :generation AND journaled_at IS NULL"
)


async def read_journal_generation(connection: AsyncConnection) -> int:
    """El contador `H_db` de la base restaurada, con la conexion (y la instantanea) de quien llama."""
    return (await connection.execute(_READ_COUNTER_SQL)).scalar_one()


@dataclass(frozen=True, slots=True)
class JournalReplayResult:
    replayed: int
    final_generation: int


def _replayed_tombstone_id(fields: dict[str, Any]) -> uuid.UUID | None:
    tombstone = fields["payload"].get("tombstone") if fields["kind"] == USER_DELETED_KIND else None
    if not isinstance(tombstone, dict):
        return None
    try:
        return uuid.UUID(tombstone["id"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


async def replay_journal_into_mirror(engine: AsyncEngine, journal_fields: list[dict[str, Any]]) -> JournalReplayResult:
    """Paso 8: reproduce en el espejo las generaciones del fichero que la base no tiene, de una en una.

    Por cada `g` de `H_db + 1` a `J_max`, en orden y cada una en UNA transaccion: contador a `g` (exactamente +1, asi
    R-1 se cumple tal cual), `INSERT` de la fila con los valores de la linea y `journaled_at` de NULL a valor (R-3),
    porque la linea ya esta en el fichero. Los disparadores de la 0075 no necesitan excepcion alguna.

    `journal_fields` es la salida de `read_journal_fields`. `engine` conecta como `melora_owner`. Fallo cerrado
    (`JournalReconciliationError`) si hay filas del espejo por encima de `H_db`, si el contador cambia bajo los pies
    del bucle o si al terminar no vale `max(H_db, J_max)`.
    """
    journal_max = journal_fields[-1]["generation"]
    async with engine.connect() as connection:
        database_generation = (await connection.execute(_READ_COUNTER_SQL)).scalar_one()
        above = (await connection.execute(_COUNT_MIRROR_ABOVE_SQL, {"generation": database_generation})).scalar_one()
    if above:
        raise JournalReconciliationError(
            f"el espejo tiene {above} fila(s) por encima de la generacion {database_generation}: R-1 o R-2 rotos"
        )

    replayed = 0
    for generation in range(database_generation + 1, journal_max + 1):
        fields = journal_fields[generation - 1]
        if fields["generation"] != generation:
            raise JournalReconciliationError(f"la linea {generation - 1} del diario no es la generacion {generation}")
        subject_digest = fields["subject_digest"]
        async with engine.begin() as connection:
            current = (await connection.execute(_LOCK_COUNTER_SQL)).scalar_one()
            if current != generation - 1:
                raise JournalReconciliationError(
                    f"el contador del diario cambio durante la reconciliacion (esperaba {generation - 1}, hay {current})"
                )
            await connection.execute(_BUMP_COUNTER_SQL, {"generation": generation})
            await connection.execute(
                _REPLAY_INSERT_SQL,
                {
                    "generation": generation,
                    "kind": fields["kind"],
                    "subject_digest": None if subject_digest is None else bytes.fromhex(subject_digest),
                    "digest_key_version": fields["digest_key_version"],
                    "tombstone_id": _replayed_tombstone_id(fields),
                    "payload": json.dumps(fields["payload"], sort_keys=True, ensure_ascii=False),
                    "at": datetime.fromisoformat(fields["at"]),
                },
            )
            await connection.execute(_REPLAY_MARK_JOURNALED_SQL, {"generation": generation})
        replayed += 1

    expected = max(database_generation, journal_max)
    async with engine.connect() as connection:
        final = (await connection.execute(_READ_COUNTER_SQL)).scalar_one()
    if final != expected:
        raise JournalReconciliationError(f"el contador del diario vale {final} y deberia valer {expected}")
    return JournalReplayResult(replayed=replayed, final_generation=final)


async def contain_resurrected_identities(
    connection: AsyncConnection, keyring: Keyring, records: list[EffectiveRecord]
) -> ContainmentResult:
    """Paso 4, fase A (ADR-0004 §8.4, D-89, D-385): contiene antes de purgar, en la transaccion de quien llama.

    1. Busca POR DIGEST, nunca por `user_id`: calcula el digest de cada `user_id` de `app_user` con cada version de
       clave presente en los registros vigentes y lo compara con el de cada registro (NO lee
       `app_user.subject_digest`, que el relleno deja con la version activa de hoy y no se recalcula). Las
       coincidencias son las identidades resucitadas y pasan a `disabled`. De cada una se guarda el seudonimo del
       tombstone del registro que casó: es el emparejamiento que consume la purga.

       Si dos registros vigentes casan con el MISMO `user_id` y traen seudonimos distintos, fallo cerrado: es la
       misma clase de incoherencia que §8.5 trata como no recuperable, y elegir uno en silencio seria inventarse
       cual es el de la persona.
    2. Revoca TODAS las sesiones y refresh tokens de la instancia y todas las invitaciones y vales de
       restablecimiento de credenciales pendientes, de todo el mundo: el volcado resucita sesiones cerradas e
       invitaciones revocadas despues del backup. Con una copia de Melora estas tablas vienen vacias y es un no-op;
       importa con un volcado propio y completo del operador.

    Si el llamante hace rollback no queda nada a medias; si la ejecucion falla despues, queda en el lado seguro.
    Ningun mensaje ni log lleva `user_id` ni digests, solo recuentos.
    """
    pseudonyms_by_digest: dict[tuple[int, bytes], set[str]] = {}
    for record in records:
        key = (record.digest_key_version, record.subject_digest)
        pseudonyms_by_digest.setdefault(key, set()).add(_tombstone_values(record).pseudonym)
    key_versions = {version for version, _ in pseudonyms_by_digest}

    resurrected: dict[uuid.UUID, str] = {}
    user_ids = [row.id for row in (await connection.execute(_SELECT_USER_IDS_SQL)).all()]
    for key_version in key_versions:
        for user_id in user_ids:
            pseudonyms = pseudonyms_by_digest.get(
                (key_version, compute_subject_digest(keyring, user_id, key_version=key_version))
            )
            if pseudonyms is None:
                continue
            candidates = pseudonyms | ({resurrected[user_id]} if user_id in resurrected else set())
            if len(candidates) != 1:
                raise JournalReconciliationError(
                    "una identidad resucitada casa con registros vigentes de seudonimos distintos"
                )
            resurrected[user_id] = next(iter(candidates))

    now = datetime.now(timezone.utc)
    users_disabled = 0
    if resurrected:
        users_disabled = (
            await connection.execute(_DISABLE_USERS_SQL, {"user_ids": [str(user_id) for user_id in resurrected], "now": now})
        ).rowcount
    reason = {"now": now, "reason": REVOKE_REASON_RESTORE_CONTAINMENT}
    sessions_revoked = (await connection.execute(_REVOKE_ALL_SESSIONS_SQL, reason)).rowcount
    refresh_tokens_revoked = (await connection.execute(_REVOKE_ALL_REFRESH_TOKENS_SQL, reason)).rowcount
    invitations_revoked = (await connection.execute(_REVOKE_PENDING_INVITATIONS_SQL, {"now": now})).rowcount
    credential_resets_revoked = (
        await connection.execute(_REVOKE_PENDING_CREDENTIAL_RESETS_SQL, {"now": now})
    ).rowcount
    return ContainmentResult(
        pseudonyms_by_user_id=resurrected,
        users_disabled=users_disabled,
        sessions_revoked=sessions_revoked,
        refresh_tokens_revoked=refresh_tokens_revoked,
        invitations_revoked=invitations_revoked,
        credential_resets_revoked=credential_resets_revoked,
    )

