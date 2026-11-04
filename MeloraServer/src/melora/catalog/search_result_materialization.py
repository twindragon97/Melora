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
from dataclasses import dataclass, replace
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.acquisition import store
from melora.acquisition.store import resolve_live_track_id
from melora.audit.search_result_audit import (
    ensure_under_search_result_cap,
    record_mix_candidate_created,
    record_loved_sync_created,
    record_loved_sync_reused,
    record_mix_candidate_reused,
    record_search_result_confirmed,
    record_search_result_reused,
)
from melora.catalog.artist_identity import channel_is_owned, resolve_artist_for_insert
from melora.catalog.materialization import (
    MaterializationPlan,
    apply_artist_credit,
    plan_materialization,
)
from melora.catalog.variant import VariantDescriptor, variant_key
from melora.media.artwork_store import ArtworkStore, largest_image_source
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.artwork_url import canonical_source_url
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
    "merged_into_id, created_at, artwork_id) "
    "VALUES (:id, :title, :title_normalized, :primary_artist_id, :duration_ms, NULL, "
    ":version_type, :explicitness, :version_label, :remaster_year, :is_official_audio, "
    ":variant_key, :normalizer_version, NULL, now(), :artwork_id)"
)
# Una pista ya existente sólo recibe carátula si no tenía: nunca se pisa la que tenga.
_FILL_TRACK_ARTWORK_SQL = text(
    "UPDATE track SET artwork_id = :artwork_id WHERE id = :track_id AND artwork_id IS NULL"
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
    artwork_store: ArtworkStore | None = None,
) -> MaterializationResult:
    try:
        plan = await prepare_materialization_plan(
            engine, provider, details, artwork_store=artwork_store
        )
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
    artwork_store: ArtworkStore | None = None,
) -> MaterializationPlan:
    """El plan con el crédito del artista y la carátula, **fuera de toda transacción de escritura**.

    Puede llamar al proveedor; por eso va antes de abrir la transacción que
    llama a `materialize_planned_on`. `run_request` envuelve esa única petición
    de red (el drenador le pone ritmo y plazo); solo se invoca cuando de verdad
    hay petición, de modo que un plan local no paga espera alguna.

    `artwork_store` registra la mayor imagen del vídeo en su propia transacción
    (S-bf1) y deja el id en el plan; la transacción de alta sólo lo copia.
    """
    plan = await _plan_with_artist_credit(
        engine, provider, plan_materialization(details), run_request
    )
    return await _with_track_artwork(plan, artwork_store)


async def _with_track_artwork(
    plan: MaterializationPlan, artwork_store: ArtworkStore | None
) -> MaterializationPlan:
    source = largest_image_source(plan.images, "cover")
    if source is None or artwork_store is None:
        return plan
    try:
        registered = await artwork_store.upsert_sources([source])
    except DatabaseUnavailableError:
        # La carátula es accesoria: sin ella la pista se da de alta igual y la
        # resolución perezosa (S-bf2) la rellena después.
        logger.warning("materialización: no se pudo registrar la carátula de la pista")
        return plan
    canonical = canonical_source_url(source.url, source.kind)
    return replace(plan, track_artwork_id=registered.get(canonical) if canonical else None)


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
    async def enforce_cap() -> None:
        await _ensure_under_cap(connection, user_id, cap)

    async def audit_created(track_id: uuid.UUID) -> None:
        await record_search_result_confirmed(
            connection,
            user_id=user_id,
            session_id=session_id,
            track_id=track_id,
            video_id=plan.video_id,
        )

    async def audit_reused(track_id: uuid.UUID) -> None:
        await record_search_result_reused(
            connection,
            user_id=user_id,
            session_id=session_id,
            track_id=track_id,
            video_id=plan.video_id,
        )

    return await _materialize(
        connection,
        plan,
        enforce_cap=enforce_cap,
        audit_created=audit_created,
        audit_reused=audit_reused,
    )


async def materialize_planned_in_background(
    connection: AsyncConnection, plan: MaterializationPlan
) -> MaterializationResult:
    """Da de alta (o reutiliza) la pista de un candidato de mix, sin usuario (M23b S9c).

    ADR-0036 punto 15: el alta la firma un actor de sistema, no el usuario, y no
    pasa por el tope diario de búsquedas (ese tope es de clics de usuario; con
    `actor_user_id` NULL estas filas tampoco cuentan para el de nadie). Mismas
    precondiciones que `materialize_planned_on`: transacción del llamante, sin
    red y sin `COMMIT`. Corre con el engine del worker.
    """

    async def audit_created(track_id: uuid.UUID) -> None:
        await record_mix_candidate_created(
            connection, track_id=track_id, video_id=plan.video_id
        )

    async def audit_reused(track_id: uuid.UUID) -> None:
        await record_mix_candidate_reused(
            connection, track_id=track_id, video_id=plan.video_id
        )

    return await _materialize(
        connection,
        plan,
        enforce_cap=None,
        audit_created=audit_created,
        audit_reused=audit_reused,
    )


async def materialize_planned_for_loved(
    connection: AsyncConnection, plan: MaterializationPlan
) -> MaterializationResult:
    """Alta (o reutiliza) la pista de un loved de Last.fm: actor de sistema y sin tope (D-316 Q2)."""

    async def audit_created(track_id: uuid.UUID) -> None:
        await record_loved_sync_created(connection, track_id=track_id, video_id=plan.video_id)

    async def audit_reused(track_id: uuid.UUID) -> None:
        await record_loved_sync_reused(connection, track_id=track_id, video_id=plan.video_id)

    return await _materialize(
        connection,
        plan,
        enforce_cap=None,
        audit_created=audit_created,
        audit_reused=audit_reused,
    )


async def _materialize(
    connection: AsyncConnection,
    plan: MaterializationPlan,
    *,
    enforce_cap: Callable[[], Awaitable[None]] | None,
    audit_created: Callable[[uuid.UUID], Awaitable[None]],
    audit_reused: Callable[[uuid.UUID], Awaitable[None]],
) -> MaterializationResult:
    """El cuerpo común: tope (si lo hay), R0, alta con SAVEPOINT y auditoría.

    Lo único que varía entre el clic de usuario y el generador es el tope y quién
    firma la auditoría; por eso entran como funciones.
    """
    if enforce_cap is not None:
        await enforce_cap()

    existing = await find_recording_track_id(connection, plan.video_id)
    if existing is not None:
        return await _record_reuse(connection, existing, plan, audit_reused=audit_reused)

    try:
        async with connection.begin_nested():
            track_id = await _create_track_and_recording(connection, plan)
    except _LostTheRace:
        return await _reuse_winner(
            connection,
            plan,
            enforce_cap=enforce_cap,
            audit_reused=audit_reused,
        )

    await audit_created(track_id)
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
    track_id = await insert_track_with_primary_artist(
        connection,
        title=plan.title,
        title_normalized=plan.title_normalized,
        youtube_music_artist_id=plan.youtube_music_artist_id,
        artist_name=plan.artist_name,
        artist_name_normalized=plan.artist_name_normalized,
        duration_ms=plan.duration_ms,
        descriptor=plan.descriptor,
        normalizer_version=plan.normalizer_version,
        artwork_id=plan.track_artwork_id,
    )
    if not await insert_manual_recording(connection, track_id=track_id, video_id=plan.video_id):
        raise _LostTheRace
    return track_id


async def insert_track_with_primary_artist(
    connection: AsyncConnection,
    *,
    title: str,
    title_normalized: str,
    youtube_music_artist_id: str | None,
    artist_name: str,
    artist_name_normalized: str,
    duration_ms: int | None,
    descriptor: VariantDescriptor,
    normalizer_version: int,
    artwork_id: uuid.UUID | None,
) -> uuid.UUID:
    """Resuelve el artista, inserta la pista y su `track_artist` principal; devuelve el id.

    La `variant_key` sale del descriptor (es la misma que calcula el plan). No
    crea la grabación: eso es `insert_manual_recording`.
    """
    artist_id = await resolve_artist_for_insert(
        connection,
        youtube_music_id=youtube_music_artist_id,
        artist_name=artist_name,
        artist_name_normalized=artist_name_normalized,
        normalizer_version=normalizer_version,
    )
    track_id = uuid.uuid4()
    await connection.execute(
        _INSERT_TRACK_SQL,
        {
            "id": track_id,
            "title": title,
            "title_normalized": title_normalized,
            "primary_artist_id": artist_id,
            "duration_ms": duration_ms,
            "version_type": descriptor.version_type,
            "explicitness": descriptor.explicitness,
            "version_label": descriptor.version_label,
            "remaster_year": descriptor.remaster_year,
            "is_official_audio": descriptor.is_official_audio,
            "variant_key": variant_key(descriptor),
            "normalizer_version": normalizer_version,
            "artwork_id": artwork_id,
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
    return track_id


async def insert_manual_recording(
    connection: AsyncConnection, *, track_id: uuid.UUID, video_id: str
) -> bool:
    """Inserta la grabación `matched_manual`; `False` si otra petición ganó el `video_id`."""
    inserted = await connection.scalar(
        _INSERT_RECORDING_SQL,
        {
            "id": uuid.uuid4(),
            "track_id": track_id,
            "video_id": video_id,
            "confidence": _MANUAL_CONFIDENCE,
        },
    )
    return inserted is not None


async def find_recording_track_id(connection: AsyncConnection, video_id: str) -> uuid.UUID | None:
    """El `track_id` que ya tiene grabación para ese `video_id`, o `None`."""
    return await connection.scalar(_SELECT_RECORDING_SQL, {"video_id": video_id})


async def fill_track_artwork(
    connection: AsyncConnection, *, track_id: uuid.UUID, artwork_id: uuid.UUID
) -> None:
    """Pone la carátula a una pista que no tenía; nunca pisa la existente."""
    await connection.execute(
        _FILL_TRACK_ARTWORK_SQL, {"artwork_id": artwork_id, "track_id": track_id}
    )


async def _reuse_winner(
    connection: AsyncConnection,
    plan: MaterializationPlan,
    *,
    enforce_cap: Callable[[], Awaitable[None]] | None,
    audit_reused: Callable[[uuid.UUID], Awaitable[None]],
) -> MaterializationResult:
    """El clic que perdió la carrera, ya como R0: tope repetido y auditoría de reutilización."""
    if enforce_cap is not None:
        await enforce_cap()
    winner = await find_recording_track_id(connection, plan.video_id)
    if winner is None:
        # `track_recording` no tiene DELETE para la aplicación: no debería ocurrir.
        raise DatabaseUnavailableError(
            "La grabación que ganó la carrera no se encuentra al releerla."
        )
    return await _record_reuse(connection, winner, plan, audit_reused=audit_reused)


async def _record_reuse(
    connection: AsyncConnection,
    recorded_track_id: uuid.UUID,
    plan: MaterializationPlan,
    *,
    audit_reused: Callable[[uuid.UUID], Awaitable[None]],
) -> MaterializationResult:
    track_id = await resolve_live_track_id(connection, recorded_track_id)
    if plan.track_artwork_id is not None:
        await fill_track_artwork(
            connection, track_id=track_id, artwork_id=plan.track_artwork_id
        )
    await audit_reused(track_id)
    return MaterializationResult(track_id=track_id, kind="reused")


async def _ensure_under_cap(connection: AsyncConnection, user_id: uuid.UUID, cap: int) -> None:
    now = await connection.scalar(_DATABASE_NOW_SQL)
    await ensure_under_search_result_cap(connection, user_id, now, limit=cap)
