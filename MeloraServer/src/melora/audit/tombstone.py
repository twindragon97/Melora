"""Tombstone de usuario eliminado y `pseudonymize_audit` (ADR-0006 §13.2 y §13.3).

## Qué compra el vínculo de un solo sentido, y qué cuesta

El tombstone (`user_tombstone`) es el **único** lugar donde vive "usuario
eliminado -> seudónimo", y solo se recorre en un sentido:

- `subject_digest = HMAC-SHA256(k_tombstone, user_id)`. Dado un `user_id` (que
  ya solo existe en un backup anterior) y la clave, se encuentra el seudónimo.
- El seudónimo son 128 bits de un CSPRNG. **No se calcula a partir de nada**:
  dado el seudónimo no hay función ni clave que devuelva el `user_id`.

**Lo que compra.** Quien lee la auditoría (`audit.read`), quien obtiene un
volcado de la base o quien compromete la aplicación ve `deleted-user:7Q...` y
no puede saber quién fue. Y una restauración de un backup anterior a la
eliminación puede volver a seudonimizar con **el mismo** seudónimo, porque
quien tiene la clave puede encontrar el tombstone a partir del `user_id`
resucitado.

**Lo que cuesta.**

- Nadie, ni el operador, puede responder "quién era `deleted-user:7Q...`".
  Es deliberado, pero también impide investigar un incidente antiguo por esa vía.
- Un tombstone sin su `k_tombstone` es un seudónimo que no se puede reencontrar:
  si el llavero se pierde, un backup viejo restaurado ya no se puede
  reseudonimizar (por eso el arranque falla cerrado, D-91).
- Es **seudonimización, no anonimización**: todas las acciones de una misma
  persona eliminada comparten seudónimo y siguen siendo correlacionables entre
  sí. La propiedad de "seudónimo estable" de §13.3 es justo eso.
- El digest depende de la versión de clave que lo produjo
  (`digest_key_version`); esa versión no se puede retirar del llavero mientras
  el tombstone exista (ADR-0006 §10).

Ni el `user_id` ni el digest ni la clave se escriben jamás en un log o en un
mensaje de error de este módulo. El seudónimo sí es seguro de mostrar.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.platform.keyring import KeyPurpose, Keyring

PSEUDONYM_PREFIX = "deleted-user:"

# Crockford: sin I, L, O ni U. El mismo alfabeto que el `CHECK` de la
# migración 0007 (`ck_user_tombstone_pseudonym_format`).
_CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_PSEUDONYM_ENTROPY_BYTES = 16
_BITS_PER_BASE32_CHARACTER = 5
# 128 bits caben en 26 caracteres de 5 bits (130): los dos primeros bits del
# primer carácter son siempre cero.
_PSEUDONYM_CHARACTERS = 26


@dataclass(frozen=True, slots=True)
class Tombstone:
    """Lo que `pseudonymize_audit` necesita saber de un tombstone: nada personal."""

    pseudonym: str


def generate_pseudonym() -> str:
    """`deleted-user:` y 128 bits de CSPRNG en base32 Crockford.

    Se genera **una sola vez por usuario eliminado** (ver `obtain_tombstone`);
    que nada la derive de datos del usuario es la propiedad "no derivable" de
    §13.3, no un detalle de implementación.
    """
    value = int.from_bytes(secrets.token_bytes(_PSEUDONYM_ENTROPY_BYTES), "big")
    characters: list[str] = []
    for _ in range(_PSEUDONYM_CHARACTERS):
        characters.append(_CROCKFORD_ALPHABET[value & 0b11111])
        value >>= _BITS_PER_BASE32_CHARACTER
    return PSEUDONYM_PREFIX + "".join(reversed(characters))


def compute_subject_digest(keyring: Keyring, user_id: uuid.UUID, *, key_version: int | None = None) -> bytes:
    """`HMAC-SHA256(k_tombstone, user_id)`, con la versión activa del llavero salvo que se pida otra.

    Se firma el UUID en su forma canónica de texto (minúsculas con guiones): es
    la misma representación para quien calcula hoy y para quien recalcule
    desde un backup, y no depende de cómo cada driver serialice un UUID.

    `key_version` existe para la contención tras restaurar (ADR-0004 §8.4 paso 4):
    un tombstone se escribió con la versión que estaba activa entonces, y
    comparar solo con la activa de hoy no encontraría los anteriores a una rotación.
    """
    tombstone_key = keyring.derive(KeyPurpose.TOMBSTONE, key_version=key_version)
    return hmac.new(tombstone_key, str(user_id).encode("ascii"), hashlib.sha256).digest()


_INSERT_TOMBSTONE_SQL = text(
    "INSERT INTO user_tombstone (id, subject_digest, digest_key_version, pseudonym, deleted_at) "
    "VALUES (:id, :subject_digest, :digest_key_version, :pseudonym, now()) "
    "ON CONFLICT (subject_digest) DO NOTHING"
)

_SELECT_PSEUDONYM_SQL = text(
    "SELECT pseudonym FROM user_tombstone WHERE subject_digest = :subject_digest"
)


async def obtain_tombstone(
    connection: AsyncConnection, keyring: Keyring, user_id: uuid.UUID
) -> Tombstone:
    """El tombstone de `user_id`, creándolo solo si no existía (§13.3).

    `INSERT ... ON CONFLICT (subject_digest) DO NOTHING` y después lectura: si
    el usuario ya tenía tombstone (resucitado por una restauración y eliminado
    de nuevo) se **reutiliza su seudónimo**. El que se genera aquí para el
    `INSERT` se descarta en ese caso; la unicidad la da la restricción de la
    base, no una comprobación previa que dos transacciones simultáneas podrían
    cruzar. Corre en la transacción de quien llama.
    """
    subject_digest = compute_subject_digest(keyring, user_id)
    await connection.execute(
        _INSERT_TOMBSTONE_SQL,
        {
            "id": uuid.uuid4(),
            "subject_digest": subject_digest,
            "digest_key_version": keyring.active_version,
            "pseudonym": generate_pseudonym(),
        },
    )
    pseudonym = await connection.scalar(_SELECT_PSEUDONYM_SQL, {"subject_digest": subject_digest})
    if pseudonym is None:
        # No debería ocurrir: el INSERT acaba de crearla o ya existía. Sin
        # fila no hay seudónimo que usar, y seguir adelante borraría al usuario
        # sin seudonimizar su rastro.
        raise RuntimeError("El tombstone no existe tras obtenerlo; se aborta la transacción.")
    return Tombstone(pseudonym=pseudonym)


async def read_tombstone_key_versions_on(connection: AsyncConnection) -> frozenset[int]:
    """Lo mismo que `read_tombstone_key_versions`, con la conexion (y la instantanea) de quien llama."""
    result = await connection.execute(text("SELECT DISTINCT digest_key_version FROM user_tombstone"))
    return frozenset(row[0] for row in result)


async def read_tombstone_key_versions(database_url: str) -> frozenset[int]:
    """Las versiones de `k_tombstone` de las que ya depende algún tombstone.

    Es la señal que `load_keyring` necesita para distinguir un primer arranque
    de un llavero perdido. Si la consulta falla, la excepción se propaga: un
    conjunto vacío por una base caída significaría "es seguro generar una
    clave nueva".
    """
    # `hide_parameters` por coherencia con el resto de motores que tocan datos
    # personales (CR-F1 de M5b): esta sentencia concreta no lleva ninguno, pero
    # el modulo si, y un motor que los oculta no tiene que acordarse de cual es
    # cual.
    engine = create_async_engine(
        database_url, poolclass=NullPool, hide_parameters=True
    )
    try:
        async with engine.connect() as connection:
            return await read_tombstone_key_versions_on(connection)
    finally:
        await engine.dispose()


# Dos sentencias y no una con `CASE`: cada regla es una transición que el
# disparador de la migración 0007 valida por separado, y una fila con el mismo
# usuario como actor y objetivo recibe las dos (§13.3 paso 3).
_PSEUDONYMIZE_ACTOR_SQL = text(
    "UPDATE audit_event SET "
    "actor_user_id = NULL, actor_display_name = NULL, actor_session_id = NULL, "
    "actor_pseudonym = :pseudonym "
    "WHERE actor_user_id = :user_id"
)

# `reason` se redacta aquí y no en el actor: un texto libre *sobre* la persona
# eliminada es donde más probablemente hay datos suyos; el de quien actuó es la
# justificación de una acción administrativa, parte del rastro que D-85 protege.
_PSEUDONYMIZE_TARGET_SQL = text(
    "UPDATE audit_event SET "
    "target_user_id = NULL, target_display_name = NULL, target_pseudonym = :pseudonym, "
    "reason = NULL, reason_redacted = true "
    "WHERE target_user_id = :user_id"
)


@dataclass(frozen=True, slots=True)
class PseudonymizationResult:
    """Cuántas filas tocó cada regla. Una fila actor+objetivo cuenta en las dos."""

    actor_rows: int
    target_rows: int


async def pseudonymize_audit(
    connection: AsyncConnection, tombstone: Tombstone, *, user_id: uuid.UUID
) -> PseudonymizationResult:
    """Seudonimiza en `audit_event` todas las filas de `user_id` (§13.3).

    `user_id` es el "`user_id` transitorio" del paso 1: solo vive en memoria
    durante la operación. Este paso resuelve únicamente el caso del borrado
    normal (§3), donde es el usuario que se elimina; el recorrido por digest
    de la reaplicación tras una restauración (§13.4) pertenece a ese flujo y
    no se implementa aquí.

    Solo anula campos de identidad y rellena el seudónimo; nunca inserta ni
    borra filas. Qué transiciones están permitidas lo decide el disparador de
    la migración 0007, no este código: si una sentencia se saliera de §13.3, la
    base de datos la rechaza.

    **Idempotente y estable** por construcción: tras aplicarla no queda ninguna
    fila con `user_id`, así que repetirla no encuentra nada, y el seudónimo se
    lee del tombstone, nunca se genera aquí. Corre en la transacción de quien
    llama, que debe existir: las dos reglas son una sola operación.
    """
    if not connection.in_transaction():
        raise RuntimeError("pseudonymize_audit debe ejecutarse dentro de una transacción.")

    parameters = {"pseudonym": tombstone.pseudonym, "user_id": user_id}
    actor_result = await connection.execute(_PSEUDONYMIZE_ACTOR_SQL, parameters)
    target_result = await connection.execute(_PSEUDONYMIZE_TARGET_SQL, parameters)
    return PseudonymizationResult(
        actor_rows=actor_result.rowcount, target_rows=target_result.rowcount
    )
