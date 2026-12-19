"""«Go to radio» del lado de la API.

Solo inserta o toca la fila `mix` de la radio y marca demanda; componerla es del worker. La semilla es
siempre un artista: desde una pista su artista principal, desde un álbum el del álbum, desde un artista él mismo.
La identidad es `(user_id, radio, on_demand, seed_key)`, así que dos toques convergen en la misma fila.

**Privacidad.** Nada de aquí se registra: ni ids de entidad ni nombres. La única huella es una entrada de
auditoría sin recurso ni resumen por radio creada, que es la cuenta del tope diario.
"""

from __future__ import annotations

import uuid
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.audit import store as audit_store
from melora.audit.actor_snapshot import load_audit_actor
from melora.audit.entry import AuditAction, AuditEntry, AuditOutcome, ChangeSummary
from melora.catalog.normalization import normalize_name
from melora.data.advisory_lock import (
    acquire_personalization_instance_gate,
    acquire_personalization_user_lock,
    acquire_radio_request_lock,
)
from melora.personalization.generation_state_store import (
    DEMAND_FILLING,
    DEMAND_NONE,
    DEMAND_REGENERATION,
)
from melora.personalization.mix_models import MixSeedKind, RadioEntryKind
from melora.personalization.mix_publisher_store import FIRST_GENERATION
from melora.personalization.mix_reading import MixSummary, get_mix
from melora.personalization.radio_on_demand import is_closed_without_material, radio_is_stale

RADIO_ON_DEMAND_MAX_PER_USER: Final = 10
RADIO_ON_DEMAND_FRESH_FOR: Final = timedelta(hours=24)
RADIO_ON_DEMAND_REQUESTS_PER_MINUTE: Final = 10
#: Radios nuevas por usuario y 24 h; `MELORA_RADIO_ON_DEMAND_DAILY_MAX` lo cambia.
DEFAULT_RADIO_ON_DEMAND_DAILY_MAX: Final = 20

_REQUEST_LOCK_TIMEOUT_MS = 5000
_TITLE_SUFFIX = " Radio"
_MAX_TITLE_CHARS = 200

_SEED_FROM_TRACK = text(
    "SELECT a.name FROM track t JOIN artist a ON a.id = t.primary_artist_id WHERE t.id = :entry_id"
)
_SEED_FROM_ALBUM = text(
    "SELECT a.name FROM album al JOIN artist a ON a.id = al.primary_artist_id WHERE al.id = :entry_id"
)
_SEED_FROM_ARTIST = text("SELECT name FROM artist WHERE id = :entry_id")
_SEED_QUERIES = {
    RadioEntryKind.TRACK: _SEED_FROM_TRACK,
    RadioEntryKind.ALBUM: _SEED_FROM_ALBUM,
    RadioEntryKind.ARTIST: _SEED_FROM_ARTIST,
}
# `FOR SHARE`: el borrado de la cuenta toma `app_user FOR UPDATE` y luego borra `mix`; sin este cerrojo la radio
# podía comitar su INSERT después y dejar una `on_demand` huérfana.
_USER_EXISTS = text("SELECT 1 FROM app_user WHERE id = :user_id FOR SHARE")
_LOCK_EXISTING = text(
    "SELECT id, next_due_at, is_filling, "
    "(SELECT count(*) FROM mix_item mi WHERE mi.mix_id = mix.id AND mi.generation = mix.current_generation) "
    "AS item_count FROM mix WHERE user_id = :user_id AND kind = 'radio' "
    "AND origin = 'on_demand' AND seed_key = :seed_key FOR UPDATE"
)
_TOUCH_EXISTING = text(
    "UPDATE mix SET last_requested_at = :now, entry_kind = :entry_kind, entry_ref = :entry_ref, "
    "title = :title WHERE id = :mix_id AND user_id = :user_id"
)
# 0054: la radio cerrada sin material vuelve a «en llenado» para que el worker la construya como nueva.
_REOPEN_FILLING = text("UPDATE mix SET is_filling = true WHERE id = :mix_id AND user_id = :user_id")
# El predicado es el del único parcial de 0051: sin él Postgres no infiere el índice.
_INSERT_RADIO = text(
    "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, is_filling, next_due_at, "
    "title, display_order, seed_kind, seed_key, seed_name, origin, entry_kind, entry_ref, last_requested_at) "
    "VALUES (:id, :user_id, 'radio', 0, :generation, :now, true, :next_due_at, :title, 0, :seed_kind, "
    ":seed_key, :seed_name, 'on_demand', :entry_kind, :entry_ref, :now) "
    "ON CONFLICT (user_id, kind, origin, seed_key) WHERE seed_key IS NOT NULL DO NOTHING RETURNING id"
)
# Ventana deslizante de 24 h sobre el reloj de la base, la misma del tope de álbumes importados. Se
# cuentan las entradas de auditoría y no las filas `mix`: las desalojadas se borran y crear/desalojar rotaría
# sin límite.
_COUNT_RECENT_CREATIONS = text(
    "SELECT count(*) FROM audit_event WHERE actor_user_id = :user_id AND action = :action "
    "AND occurred_at > now() - interval '24 hours'"
)
_LOCK_STATE = text("SELECT demand FROM mix_generation_state WHERE user_id = :user_id FOR UPDATE")
# Dos sentencias y no un CASE: el rol `api` no tiene SELECT sobre `not_before` (0047/0052) y un
# `ELSE not_before` la lee aunque la rama no se tome.
_WRITE_DEMAND = text(
    "UPDATE mix_generation_state SET demand = :demand, not_before = :now WHERE user_id = :user_id"
)
_WRITE_DEMAND_KEEPING_NOT_BEFORE = text(
    "UPDATE mix_generation_state SET demand = :demand WHERE user_id = :user_id"
)
_ON_DEMAND_BY_RECENCY = text(
    "SELECT id, last_requested_at FROM mix WHERE user_id = :user_id AND origin = 'on_demand'"
)
_DELETE_MIXES = text("DELETE FROM mix WHERE user_id = :user_id AND id IN :mix_ids").bindparams(
    bindparam("mix_ids", expanding=True)
)


class RadioStatus(StrEnum):
    ENTRY_NOT_FOUND = "entry_not_found"
    LINK_MISSING = "link_missing"
    #: Ya existía y es reciente: se reutiliza (200).
    FRESH = "fresh"
    #: Ya existía y es vieja: misma fila, con demanda de regeneración (202).
    REGENERATING = "regenerating"
    CREATED = "created"
    #: Radio nueva y el usuario ya creó el máximo de las últimas 24 h: no se crea nada.
    DAILY_CAP_REACHED = "daily_cap_reached"


@dataclass(frozen=True, slots=True)
class RadioOutcome:
    status: RadioStatus
    summary: MixSummary | None = None


@dataclass(frozen=True, slots=True)
class RadioSeed:
    key: str
    name: str
    title: str


def _lock_objid(user_id: uuid.UUID) -> int:
    """CRC32 del `user_id` como `int4` con signo."""
    unsigned = zlib.crc32(user_id.bytes)
    return unsigned - 2**32 if unsigned >= 2**31 else unsigned


def seed_from_artist_name(name: str | None) -> RadioSeed | None:
    """La semilla de un artista con nombre; `None` si no tiene nombre o su clave normalizada queda vacía.

    La clave es la de las semillas de Artist (`normalize_name`), la misma con que el worker lee el grafo de
    similares. El título es siempre «<Artista> Radio», entre por donde entre, y se recorta al tope de 200.
    """
    if name is None or not name.strip():
        return None
    display = name.strip()
    key = normalize_name(display)
    if not key:
        return None
    seed_name = display[:_MAX_TITLE_CHARS]
    return RadioSeed(key=key, name=seed_name, title=display[: _MAX_TITLE_CHARS - len(_TITLE_SUFFIX)] + _TITLE_SUFFIX)


def radios_to_evict(
    rows: Sequence[tuple[uuid.UUID, datetime]], max_per_user: int = RADIO_ON_DEMAND_MAX_PER_USER
) -> list[uuid.UUID]:
    """Las radios `on_demand` que sobran: se conservan las `max_per_user` pedidas más recientemente."""
    newest_first = sorted(rows, key=lambda row: (row[1], row[0]), reverse=True)
    return [mix_id for mix_id, _ in newest_first[max_per_user:]]


def demand_for_request(current: str, *, is_new: bool) -> str | None:
    """Qué demanda escribe la petición, o `None` si no toca nada.

    Nueva: `filling` sólo sobre `none`. Vieja: `regeneration` sobre `none` y `filling`. Nunca rebaja
    `initial` ni `regeneration` ni cambia el valor de los demás.
    """
    if current == DEMAND_NONE:
        return DEMAND_FILLING if is_new else DEMAND_REGENERATION
    if current == DEMAND_FILLING and not is_new:
        return DEMAND_REGENERATION
    return None


async def _mark_demand(connection: AsyncConnection, user_id: uuid.UUID, now: datetime, *, is_new: bool) -> None:
    current = (await connection.execute(_LOCK_STATE, {"user_id": user_id})).scalar_one_or_none()
    # Sin fila el usuario aún no ha cruzado a `ready`: `request_initial` le dará la demanda y el worker verá la radio.
    if current is None:
        return
    demand = demand_for_request(current, is_new=is_new)
    if demand is None:
        return
    if current == DEMAND_NONE:
        await connection.execute(_WRITE_DEMAND, {"user_id": user_id, "demand": demand, "now": now})
    else:
        await connection.execute(_WRITE_DEMAND_KEEPING_NOT_BEFORE, {"user_id": user_id, "demand": demand})


async def _seed_of(
    connection: AsyncConnection, entry_kind: RadioEntryKind, entry_id: uuid.UUID
) -> RadioSeed | None:
    name = (await connection.execute(_SEED_QUERIES[entry_kind], {"entry_id": entry_id})).scalar_one_or_none()
    return seed_from_artist_name(name)


async def request_radio(
    connection: AsyncConnection,
    user_id: uuid.UUID,
    entry_kind: RadioEntryKind,
    entry_id: uuid.UUID,
    now: datetime,
    *,
    session_id: uuid.UUID | None,
    max_per_user: int = RADIO_ON_DEMAND_MAX_PER_USER,
    daily_max: int = DEFAULT_RADIO_ON_DEMAND_DAILY_MAX,
    fresh_for: timedelta = RADIO_ON_DEMAND_FRESH_FOR,
) -> RadioOutcome:
    """Una transacción: busca o crea la fila, desaloja lo que sobre y marca demanda.

    Pedir de nuevo una radio que ya existe, fresca o vieja, no cuenta para `daily_max`: sólo la inserción.
    """
    seed = await _seed_of(connection, entry_kind, entry_id)
    if seed is None:
        return RadioOutcome(RadioStatus.ENTRY_NOT_FOUND)
    # Primero la serialización por usuario y luego la cuenta: sin ella dos peticiones con semillas distintas
    # cuentan cada una sin ver la fila sin comitar de la otra y ninguna desaloja.
    await acquire_radio_request_lock(
        connection, objid=_lock_objid(user_id), lock_timeout_ms=_REQUEST_LOCK_TIMEOUT_MS
    )
    # Orden de cerrojos: 14, 17 compartida, 16 y sólo entonces la fila de `app_user`; el borrado de la
    # cuenta toma 17 y 16 antes de bloquearla y la radio escribe `mix` y `mix_generation_state`.
    await acquire_personalization_instance_gate(connection, exclusive=False)
    await acquire_personalization_user_lock(connection, user_id)
    if (await connection.execute(_USER_EXISTS, {"user_id": user_id})).first() is None:
        return RadioOutcome(RadioStatus.LINK_MISSING)

    params = {
        "user_id": user_id,
        "seed_key": seed.key,
        "now": now,
        "entry_kind": entry_kind.value,
        "entry_ref": entry_id,
        "title": seed.title,
    }
    # Dos pasadas: si el INSERT choca con uno concurrente (que aún no veía el `SELECT`), la segunda relee la fila.
    for _ in range(2):
        existing = (await connection.execute(_LOCK_EXISTING, params)).first()
        if existing is not None:
            await connection.execute(_TOUCH_EXISTING, {**params, "mix_id": existing.id})
            is_fresh = not radio_is_stale(
                existing.next_due_at, item_count=existing.item_count, is_filling=existing.is_filling, now=now
            )
            if not is_fresh:
                if is_closed_without_material(item_count=existing.item_count, is_filling=existing.is_filling):
                    await connection.execute(_REOPEN_FILLING, {"user_id": user_id, "mix_id": existing.id})
                await _mark_demand(connection, user_id, now, is_new=False)
            return RadioOutcome(
                RadioStatus.FRESH if is_fresh else RadioStatus.REGENERATING,
                await _summary(connection, user_id, existing.id),
            )
        if await _recent_creations(connection, user_id) >= daily_max:
            return RadioOutcome(RadioStatus.DAILY_CAP_REACHED)
        mix_id = uuid.uuid4()
        inserted = (
            await connection.execute(
                _INSERT_RADIO,
                {
                    **params,
                    "id": mix_id,
                    "generation": FIRST_GENERATION,
                    "next_due_at": now + fresh_for,
                    "seed_kind": MixSeedKind.ARTIST.value,
                    "seed_name": seed.name,
                },
            )
        ).first()
        if inserted is not None:
            await _record_creation(connection, user_id, session_id)
            rows = (await connection.execute(_ON_DEMAND_BY_RECENCY, {"user_id": user_id})).all()
            surplus = radios_to_evict([(row.id, row.last_requested_at) for row in rows], max_per_user)
            if surplus:
                await connection.execute(_DELETE_MIXES, {"user_id": user_id, "mix_ids": surplus})
            await _mark_demand(connection, user_id, now, is_new=True)
            return RadioOutcome(RadioStatus.CREATED, await _summary(connection, user_id, mix_id))
    raise RuntimeError("la radio on_demand no converge tras releer")


async def _recent_creations(connection: AsyncConnection, user_id: uuid.UUID) -> int:
    action = AuditAction.PERSONALIZATION_RADIO_ON_DEMAND_CREATED.value
    return int((await connection.execute(_COUNT_RECENT_CREATIONS, {"user_id": user_id, "action": action})).scalar_one())


async def _record_creation(
    connection: AsyncConnection, user_id: uuid.UUID, session_id: uuid.UUID | None
) -> None:
    """Sin recurso, ni resumen ni semilla: la entrada sólo dice que este usuario creó una radio."""
    actor = await load_audit_actor(connection, user_id=user_id, session_id=session_id)
    await audit_store.record(
        connection,
        AuditEntry(
            action=AuditAction.PERSONALIZATION_RADIO_ON_DEMAND_CREATED,
            outcome=AuditOutcome.SUCCEEDED,
            actor=actor,
            change_summary=ChangeSummary.empty(),
        ),
    )


async def _summary(connection: AsyncConnection, user_id: uuid.UUID, mix_id: uuid.UUID) -> MixSummary:
    found = await get_mix(connection, user_id, mix_id)
    if found is None:
        raise RuntimeError("la radio on_demand recién escrita no se puede leer")
    return found[0]
