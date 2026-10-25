"""La transacción que da de alta (o reutiliza) la pista de un resultado externo (M7 S17b).

ADR-0020 §4.2 punto 2: una transacción, después de leer al proveedor y **sin
ninguna E/S de red dentro**. Orden: tope diario, R0 (el `video_id` ya tiene
grabación), artista, pista, `track_artist`, `track_recording` y auditoría de
alta. Si otra petición ganó la inserción de `track_recording`, el alta se
deshace con un SAVEPOINT (sin huérfanos y sin `DELETE`) y el clic pasa a ser un
R0 en la misma transacción, que repite el tope.

R0 no toca la identidad existente; RS escribe `matched_manual` sin
`resolution_id` sobre una pista creada en el mismo acto (ADR-0020 §1).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.acquisition import store
from melora.acquisition.store import resolve_live_track_id
from melora.audit.search_result_audit import (
    ensure_under_search_result_cap,
    record_search_result_confirmed,
    record_search_result_reused,
)
from melora.catalog.artist_identity import channel_is_owned, resolve_artist_for_insert
from melora.catalog.materialization import (
    MaterializationPlan,
    apply_artist_credit,
    plan_materialization,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.catalog import MusicCatalogProvider, SongDetails
from melora.providers.errors import ProviderError, RateLimited

logger = logging.getLogger(__name__)

_MANUAL_CONFIDENCE = "matched_manual"
_PRIMARY_ROLE = "primary"
_PRIMARY_POSITION = 1

# El `now()` de la base, porque las filas de auditoría se sellan con él: el tope
# tiene que medir con el mismo reloj que las escribe.
_DATABASE_NOW_SQL = text("SELECT now()")
_SELECT_RECORDING_SQL = text("SELECT track_id FROM track_recording WHERE video_id = :video_id")
_INSERT_TRACK_SQL = text(
    "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
    "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
    "remaster_year, is_official_audio, variant_key, normalizer_version, "
    "merged_into_id, created_at) "
    "VALUES (:id, :title, :title_normalized, :primary_artist_id, :duration_ms, NULL, "
    ":version_type, :explicitness, :version_label, :remaster_year, :is_official_audio, "
    ":variant_key, :normalizer_version, NULL, now())"
)
_INSERT_TRACK_ARTIST_SQL = text(
    "INSERT INTO track_artist (track_id, artist_id, role, position) "
    "VALUES (:track_id, :artist_id, :role, :position)"
)
_INSERT_RECORDING_SQL = text(
    "INSERT INTO track_recording (id, track_id, video_id, confidence, resolution_id) "
    "VALUES (:id, :track_id, :video_id, :confidence, NULL) "
    "ON CONFLICT (video_id) DO NOTHING RETURNING id"
)


@dataclass(frozen=True, slots=True)
class MaterializationResult:
    track_id: uuid.UUID
    kind: Literal["reused", "created"]


class _LostTheRace(Exception):
    """Señal interna: otra petición ganó `track_recording`; hay que deshacer el alta.

    Una excepción y no un `return` porque tiene que abortar el SAVEPOINT:
    salir con un valor lo liberaría y dejaría la pista y el artista recién creados.
    """


async def materialize_search_result(
    engine: AsyncEngine,
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    details: SongDetails,
    cap: int,
    provider: MusicCatalogProvider,
) -> MaterializationResult:
    try:
        plan = await prepare_materialization_plan(engine, provider, details)
        async with engine.begin() as connection:
            # Clave 5 como primera sentencia: el drenador cuenta el mismo tope
            # bajo ella, y sin ella un clic y el drenador a cap-1 insertarían
            # los dos (cap+1). `DatabaseUnavailableError` por `lock_timeout`
            # sale tal cual y la ruta la traduce al mismo 503 que cualquier fallo de BD.
            await store.lock_active_request_quota(connection, user_id=user_id)
            return await materialize_planned_on(
                connection, plan, user_id=user_id, session_id=session_id, cap=cap
            )
    except SQLAlchemyError as exc:
        raise DatabaseUnavailableError("No se pudo dar de alta la pista.") from exc


RequestRunner = Callable[[Callable[[], Awaitable[Any]]], Awaitable[Any]]


async def prepare_materialization_plan(
    engine: AsyncEngine,
    provider: MusicCatalogProvider,
    details: SongDetails,
    *,
    run_request: RequestRunner | None = None,
) -> MaterializationPlan:
    """El plan con el crédito del artista, **fuera de toda transacción de escritura**.

    Puede llamar al proveedor; por eso va antes de abrir la transacción que
    llama a `materialize_planned_on`. `run_request` envuelve esa única petición
    de red (el drenador le pone ritmo y plazo); solo se invoca cuando de verdad
    hay petición, de modo que un plan local no paga espera alguna.
    """
    return await _plan_with_artist_credit(
        engine, provider, plan_materialization(details), run_request
    )


async def materialize_planned_on(
    connection: AsyncConnection,
    plan: MaterializationPlan,
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID | None,
    cap: int,
) -> MaterializationResult:
    """Da de alta (o reutiliza) la pista del plan sobre la conexión del llamante.

    Precondiciones: el llamante ya está dentro de una transacción (la abre y la
    cierra él) y, si necesita serializar al usuario, ya tiene su cerrojo
    consultivo. Esta función no abre transacciones desde un motor, no hace
    E/S de red y no hace `COMMIT`.

    La carrera perdida sobre `track_recording` se deshace con un SAVEPOINT, no
    con la transacción entera: la del llamante sigue siendo utilizable y el
    trabajo previo (p. ej. el recuento del tope o altas anteriores) se conserva.

    `SearchResultDailyCapReachedError` sale tal cual para que el llamante la
    atienda; los `SQLAlchemyError` también, y los traduce quien posee la
    transacción. `session_id` puede ser `None` (`audit_event.actor_session_id`
    es nullable).
    """
    await _ensure_under_cap(connection, user_id, cap)

    existing = await connection.scalar(_SELECT_RECORDING_SQL, {"video_id": plan.video_id})
    if existing is not None:
        return await _record_reuse(
            connection, existing, plan.video_id, user_id=user_id, session_id=session_id
        )

    try:
        async with connection.begin_nested():
            track_id = await _create_track_and_recording(connection, plan)
    except _LostTheRace:
        return await _reuse_winner(
            connection, plan.video_id, user_id=user_id, session_id=session_id, cap=cap
        )

    await record_search_result_confirmed(
        connection,
        user_id=user_id,
        session_id=session_id,
        track_id=track_id,
        video_id=plan.video_id,
    )
    return MaterializationResult(track_id=track_id, kind="created")


async def _plan_with_artist_credit(
    engine: AsyncEngine,
    provider: MusicCatalogProvider,
    plan: MaterializationPlan,
    run_request: RequestRunner | None = None,
) -> MaterializationPlan:
    """Si el canal es nuevo, pide el crédito del artista antes de abrir la transacción.

    Con el canal ya referenciado se reutiliza su artista y no hay llamada. Un
    fallo del proveedor no tumba el clic (el artista se crea sin canal), salvo un
    429 (`RateLimited`): ese sale tal cual, la ruta lo responde 503
    `provider_unavailable` con Retry-After y el drenador frena al proveedor.
    """
    channel_id = plan.youtube_music_artist_id
    if channel_id is None:
        return plan
    async with engine.connect() as connection:
        if await channel_is_owned(connection, channel_id):
            return plan
    try:
        request = lambda: provider.get_first_artist_credit(plan.video_id)  # noqa: E731
        credit = await (run_request(request) if run_request is not None else request())
    except RateLimited:
        # Un 429 no se traga: el drenador lo necesita para frenar al proveedor.
        raise
    except ProviderError:
        logger.warning("materialización: sin crédito de artista, el canal no se asocia")
        credit = None
    return apply_artist_credit(plan, credit)


async def _create_track_and_recording(
    connection: AsyncConnection, plan: MaterializationPlan
) -> uuid.UUID:
    """Artista, pista, `track_artist` y grabación; `_LostTheRace` si la grabación ya existe."""
    artist_id = await resolve_artist_for_insert(
        connection,
        youtube_music_id=plan.youtube_music_artist_id,
        artist_name=plan.artist_name,
        artist_name_normalized=plan.artist_name_normalized,
        normalizer_version=plan.normalizer_version,
    )

    track_id = uuid.uuid4()
    descriptor = plan.descriptor
    await connection.execute(
        _INSERT_TRACK_SQL,
        {
            "id": track_id,
            "title": plan.title,
            "title_normalized": plan.title_normalized,
            "primary_artist_id": artist_id,
            "duration_ms": plan.duration_ms,
            "version_type": descriptor.version_type,
            "explicitness": descriptor.explicitness,
            "version_label": descriptor.version_label,
            "remaster_year": descriptor.remaster_year,
            "is_official_audio": descriptor.is_official_audio,
            "variant_key": plan.variant_key,
            "normalizer_version": plan.normalizer_version,
        },
    )
    await connection.execute(
        _INSERT_TRACK_ARTIST_SQL,
        {
            "track_id": track_id,
            "artist_id": artist_id,
            "role": _PRIMARY_ROLE,
            "position": _PRIMARY_POSITION,
        },
    )
    inserted = await connection.scalar(
        _INSERT_RECORDING_SQL,
        {
            "id": uuid.uuid4(),
            "track_id": track_id,
            "video_id": plan.video_id,
            "confidence": _MANUAL_CONFIDENCE,
        },
    )
    if inserted is None:
        raise _LostTheRace
    return track_id


async def _reuse_winner(
    connection: AsyncConnection,
    video_id: str,
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID | None,
    cap: int,
) -> MaterializationResult:
    """El clic que perdió la carrera, ya como R0: tope repetido y auditoría de reutilización."""
    await _ensure_under_cap(connection, user_id, cap)
    winner = await connection.scalar(_SELECT_RECORDING_SQL, {"video_id": video_id})
    if winner is None:
        # `track_recording` no tiene DELETE para la aplicación: no debería ocurrir.
        raise DatabaseUnavailableError(
            "La grabación que ganó la carrera no se encuentra al releerla."
        )
    return await _record_reuse(
        connection, winner, video_id, user_id=user_id, session_id=session_id
    )


async def _record_reuse(
    connection: AsyncConnection,
    recorded_track_id: uuid.UUID,
    video_id: str,
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID | None,
) -> MaterializationResult:
    track_id = await resolve_live_track_id(connection, recorded_track_id)
    await record_search_result_reused(
        connection,
        user_id=user_id,
        session_id=session_id,
        track_id=track_id,
        video_id=video_id,
    )
    return MaterializationResult(track_id=track_id, kind="reused")


async def _ensure_under_cap(connection: AsyncConnection, user_id: uuid.UUID, cap: int) -> None:
    now = await connection.scalar(_DATABASE_NOW_SQL)
    await ensure_under_search_result_cap(connection, user_id, now, limit=cap)
