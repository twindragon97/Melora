"""M27 T7: carátula en la materialización y resolución perezosa (S-bf1, S-bf2) contra `melora_ci`.

Lo que las pruebas unitarias no ejercitaban: el SQL de `ArtworkBackfillStore.lookup` y
`fill_if_null` sobre filas reales de las cuatro tablas, el `INSERT`/`UPDATE ... IS NULL`
de la materialización y el privilegio `UPDATE (artwork_id)` de `melora_app`. Sin red: el
proveedor es un doble; el reloj del freno es inyectable. Toda espera lleva tope de tiempo.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.materialization import plan_materialization
from melora.catalog.search_result_materialization import (
    materialize_planned_on,
    prepare_materialization_plan,
)
from melora.media.artwork_backfill import (
    RATE_LIMIT_BRAKE_SECONDS,
    ArtworkBackfill,
    ArtworkBackfillQueue,
    ArtworkBackfillStore,
    BackfillEntity,
)
from melora.media.artwork_fetch_store import ArtworkFetchStore
from melora.media.artwork_store import ArtworkStore
from melora.media.artwork_virtual import VirtualArtworkKind, virtual_artwork_id
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from melora.providers.catalog import ImageRef
from melora.providers.errors import RateLimited
from tests.integration.test_artwork_chain import _album, _artist, _track  # noqa: F401
from tests.integration.test_artwork_ingest import (  # noqa: F401  (fixtures y ayudas de T1)
    _seed,
    _NotifyListener,
    app_engine,
    listener,
    owner_engine,
)
from tests.integration.test_artwork_route import _clean_catalog  # noqa: F401  (autouse)
from tests.integration.test_search_result_download_route import (
    _user,
    _valid_details,
)

TIMEOUT_SECONDS = 30.0
_HOST = "lh3.googleusercontent.com"
_NOW = datetime(2026, 10, 26, 12, 0, tzinfo=UTC)
_CAP = 1000
_RECORDING_SQL = (
    "INSERT INTO track_recording (id, track_id, video_id, confidence, resolution_id) "
    "VALUES (gen_random_uuid(), :track, :video, 'matched_manual', NULL)"
)


async def _bounded[T](awaitable) -> T:
    async with asyncio.timeout(TIMEOUT_SECONDS):
        return await awaitable


def _images_for(provider_id: str) -> tuple[ImageRef, ...]:
    return (
        ImageRef(url=f"https://{_HOST}/{provider_id}=w60-h60", width=60, height=60),
        ImageRef(url=f"https://{_HOST}/{provider_id}=w544-h544", width=544, height=544),
    )


class _Provider:
    """Responde con imágenes derivadas del id pedido; `rate_limited` lanza un 429."""

    def __init__(self, *, rate_limited: bool = False) -> None:
        self.rate_limited = rate_limited
        self.calls: list[tuple[str, str]] = []

    def _answer(self, name: str, provider_id: str) -> Any:
        self.calls.append((name, provider_id))
        if self.rate_limited:
            raise RateLimited("429")
        return SimpleNamespace(images=_images_for(provider_id))

    async def get_song_details(self, video_id: str) -> Any:
        return self._answer("song", video_id)

    async def get_artist(self, browse_id: str) -> Any:
        return self._answer("artist", browse_id)

    async def get_album(self, browse_id: str) -> Any:
        return self._answer("album", browse_id)


class _Clock:
    def __init__(self) -> None:
        self.now = _NOW

    def __call__(self) -> datetime:
        return self.now


def _backfill(
    app_engine: AsyncEngine,  # noqa: F811
    queue: ArtworkBackfillQueue,
    provider: _Provider,
    clock: _Clock | None = None,
) -> ArtworkBackfill:
    return ArtworkBackfill(
        queue,
        ArtworkBackfillStore(app_engine, lambda: _KEYRING),
        ArtworkStore(app_engine),
        lambda: provider,  # type: ignore[arg-type,return-value]
        clock=clock or _Clock(),
    )


# --- sembrado ----------------------------------------------------------------------------


async def _track_with_video(
    owner_engine: AsyncEngine,  # noqa: F811
    video_id: str,
    artwork_id: uuid.UUID | None = None,
) -> uuid.UUID:
    artist_id = await _artist(owner_engine)
    track_id = await _track(owner_engine, artist_id, [], artwork_id)
    async with owner_engine.begin() as connection:
        await connection.execute(text(_RECORDING_SQL), {"track": track_id, "video": video_id})
    return track_id


async def _artist_with_channel(
    owner_engine: AsyncEngine,  # noqa: F811
    channel: str | None,
    artwork_id: uuid.UUID | None = None,
) -> uuid.UUID:
    artist_id = await _artist(owner_engine, artwork_id)
    if channel is not None:
        async with owner_engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO artist_provider_ref (artist_id, provider, external_id, "
                    "confidence) VALUES (:a, 'youtube_music', :c, 'provider_declared')"
                ),
                {"a": artist_id, "c": channel},
            )
    return artist_id


async def _user_id(owner_engine: AsyncEngine, settings: Settings) -> uuid.UUID:  # noqa: F811
    account = await _user(settings)
    async with owner_engine.connect() as connection:
        return await connection.scalar(
            text("SELECT id FROM app_user WHERE username = :u"), {"u": account.username}
        )


async def _external_row(
    owner_engine: AsyncEngine,  # noqa: F811
    entity: BackfillEntity,
    user_id: uuid.UUID,
    browse_id: str,
    artwork_id: uuid.UUID | None = None,
) -> uuid.UUID:
    row_id = uuid.uuid4()
    if entity is BackfillEntity.FOLLOWED_EXTERNAL_ARTIST:
        sql = (
            "INSERT INTO followed_external_artist (id, user_id, provider, browse_id, name, "
            "artwork_id) VALUES (:id, :u, 'youtube_music', :b, 'Externo', :art)"
        )
    else:
        sql = (
            "INSERT INTO saved_external_album (id, user_id, provider, browse_id, title, "
            "artwork_id) VALUES (:id, :u, 'youtube_music', :b, 'Disco', :art)"
        )
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(sql), {"id": row_id, "u": user_id, "b": browse_id, "art": artwork_id}
        )
    return row_id


async def _artwork_of(
    owner_engine: AsyncEngine,  # noqa: F811
    table: str,
    row_id: uuid.UUID,
) -> uuid.UUID | None:
    async with owner_engine.connect() as connection:
        return await connection.scalar(
            text(f"SELECT artwork_id FROM {table} WHERE id = :id"), {"id": row_id}
        )


async def _source_of(owner_engine: AsyncEngine, artwork_id: uuid.UUID) -> str:  # noqa: F811
    async with owner_engine.connect() as connection:
        return await connection.scalar(
            text("SELECT source_url_canonical FROM artwork_source WHERE artwork_id = :a"),
            {"a": artwork_id},
        )


# --- 1. materialización (S-bf1) ----------------------------------------------------------


async def _materialize(
    app_engine: AsyncEngine,  # noqa: F811
    user_id: uuid.UUID,
    video_id: str,
):
    details = replace(
        _valid_details(video_id=video_id),
        images=(
            ImageRef(url=f"https://{_HOST}/{video_id}=w60-h60", width=60, height=60),
            ImageRef(url=f"https://{_HOST}/{video_id}=w544-h544", width=544, height=544),
        ),
    )
    # Sin `channel_id` el plan no llama al proveedor; la carátula se registra aparte.
    plan = await _bounded(
        prepare_materialization_plan(
            app_engine,
            None,  # type: ignore[arg-type]
            details,
            artwork_store=ArtworkStore(app_engine),
        )
    )
    async with app_engine.begin() as connection:
        return plan, await _bounded(
            materialize_planned_on(connection, plan, user_id=user_id, session_id=None, cap=_CAP)
        )


async def test_el_alta_copia_el_imageref_mayor_a_la_pista_nueva(
    test_db_env: Settings,
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    user_id = await _user_id(owner_engine, test_db_env)

    plan, result = await _materialize(app_engine, user_id, "NUEVAAAAAAA")

    assert result.kind == "created"
    artwork_id = await _artwork_of(owner_engine, "track", result.track_id)
    assert artwork_id is not None
    assert artwork_id == plan.track_artwork_id
    # La mayor de las dos, no la miniatura.
    assert (await _source_of(owner_engine, artwork_id)).startswith("cover:")
    assert "NUEVAAAAAAA" in await _source_of(owner_engine, artwork_id)


async def test_una_pista_existente_sin_carátula_se_rellena_y_con_carátula_no_se_pisa(
    test_db_env: Settings,
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    user_id = await _user_id(owner_engine, test_db_env)
    previous = await _seed(owner_engine, "previa")
    kept = await _track_with_video(owner_engine, "CONARTEAAAA", previous)
    empty = await _track_with_video(owner_engine, "SINARTEAAAA")

    _, reused_kept = await _materialize(app_engine, user_id, "CONARTEAAAA")
    _, reused_empty = await _materialize(app_engine, user_id, "SINARTEAAAA")

    assert (reused_kept.kind, reused_kept.track_id) == ("reused", kept)
    assert (reused_empty.kind, reused_empty.track_id) == ("reused", empty)
    assert await _artwork_of(owner_engine, "track", kept) == previous
    filled = await _artwork_of(owner_engine, "track", empty)
    assert filled is not None
    assert "SINARTEAAAA" in await _source_of(owner_engine, filled)


async def test_sin_artwork_store_el_alta_no_pone_carátula(
    test_db_env: Settings,
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    user_id = await _user_id(owner_engine, test_db_env)
    details = replace(
        _valid_details(video_id="SINSTOREAAA"),
        images=(ImageRef(url=f"https://{_HOST}/x=w544-h544", width=544, height=544),),
    )
    plan = plan_materialization(details)
    async with app_engine.begin() as connection:
        result = await _bounded(
            materialize_planned_on(connection, plan, user_id=user_id, session_id=None, cap=_CAP)
        )

    assert await _artwork_of(owner_engine, "track", result.track_id) is None


# --- 2. la resolución perezosa sobre filas reales ----------------------------------------


async def test_cada_tipo_rellena_su_fila_real_y_deja_en_paz_la_que_ya_tiene_carátula(
    test_db_env: Settings,
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    user_id = await _user_id(owner_engine, test_db_env)
    existing = await _seed(owner_engine, "existente")
    track = await _track_with_video(owner_engine, "PISTAVIDEO1")
    artist = await _artist_with_channel(owner_engine, "UCartistaCANAL0000001")
    followed = await _external_row(
        owner_engine, BackfillEntity.FOLLOWED_EXTERNAL_ARTIST, user_id, "UCseguidoCANAL000001"
    )
    album = await _external_row(
        owner_engine, BackfillEntity.SAVED_EXTERNAL_ALBUM, user_id, "MPREb_albumGuardado"
    )
    track_done = await _track_with_video(owner_engine, "PISTAVIDEO2", existing)
    queue = ArtworkBackfillQueue()
    provider = _Provider()
    cases = [
        (BackfillEntity.TRACK, track, "track", "PISTAVIDEO1", "song"),
        (BackfillEntity.ARTIST, artist, "artist", "UCartistaCANAL0000001", "artist"),
        (
            BackfillEntity.FOLLOWED_EXTERNAL_ARTIST,
            followed,
            "followed_external_artist",
            "UCseguidoCANAL000001",
            "artist",
        ),
        (
            BackfillEntity.SAVED_EXTERNAL_ALBUM,
            album,
            "saved_external_album",
            "MPREb_albumGuardado",
            "album",
        ),
    ]
    for entity, row_id, *_ in cases:
        queue.enqueue(entity, row_id)
    queue.enqueue(BackfillEntity.TRACK, track_done)
    backfill = _backfill(app_engine, queue, provider)

    for _ in range(len(cases) + 1):
        await _bounded(backfill.run_once())

    for _, row_id, table, provider_id, _call in cases:
        filled = await _artwork_of(owner_engine, table, row_id)
        assert filled is not None, table
        assert provider_id in await _source_of(owner_engine, filled)
    assert sorted(provider.calls) == sorted((call, pid) for *_, pid, call in cases)
    # La que ya tenía carátula no se tocó ni se llamó por ella.
    assert await _artwork_of(owner_engine, "track", track_done) == existing
    assert len(queue) == 0


async def test_fill_if_null_no_pisa_y_lookup_ignora_lo_que_ya_tiene_carátula(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    existing = await _seed(owner_engine, "existente")
    other = await _seed(owner_engine, "otra")
    artist = await _artist_with_channel(owner_engine, "UCartistaCANAL0000001", existing)
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)

    assert await _bounded(store.lookup(BackfillEntity.ARTIST, artist)) is None
    await _bounded(store.fill_if_null(BackfillEntity.ARTIST, artist, other))

    assert await _artwork_of(owner_engine, "artist", artist) == existing


async def test_rellenar_una_pista_rellena_su_álbum_sin_carátula_y_no_pisa_el_que_la_tiene(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    existing = await _seed(owner_engine, "albumprevio")
    artwork = await _seed(owner_engine, "pista")
    artist = await _artist(owner_engine)
    empty_album = await _album(owner_engine, artist)
    kept_album = await _album(owner_engine, artist, existing)
    unrelated_album = await _album(owner_engine, artist)
    track = await _track(owner_engine, artist, [empty_album, kept_album])
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)

    await _bounded(store.fill_if_null(BackfillEntity.TRACK, track, artwork))

    assert await _artwork_of(owner_engine, "track", track) == artwork
    assert await _artwork_of(owner_engine, "album", empty_album) == artwork
    assert await _artwork_of(owner_engine, "album", kept_album) == existing
    assert await _artwork_of(owner_engine, "album", unrelated_album) is None


async def test_un_artista_sin_referencia_de_proveedor_se_salta_y_sale_de_la_cola(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    artist = await _artist_with_channel(owner_engine, None)
    queue = ArtworkBackfillQueue()
    queue.enqueue(BackfillEntity.ARTIST, artist)
    provider = _Provider()

    await _bounded(_backfill(app_engine, queue, provider).run_once())

    assert provider.calls == []
    assert await _artwork_of(owner_engine, "artist", artist) is None
    assert len(queue) == 0


# --- 3. freno ante RateLimited -----------------------------------------------------------


async def test_un_429_para_diez_minutos_sin_llamadas_y_la_entidad_sigue_en_la_cola(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    track = await _track_with_video(owner_engine, "PISTAVIDEO1")
    queue = ArtworkBackfillQueue()
    queue.enqueue(BackfillEntity.TRACK, track)
    provider = _Provider(rate_limited=True)
    clock = _Clock()
    backfill = _backfill(app_engine, queue, provider, clock)

    wait = await _bounded(backfill.run_once())

    assert wait == RATE_LIMIT_BRAKE_SECONDS
    assert len(provider.calls) == 1
    assert len(queue) == 1

    clock.now = _NOW + timedelta(seconds=RATE_LIMIT_BRAKE_SECONDS - 1)
    remaining = await _bounded(backfill.run_once())

    assert remaining == pytest.approx(1.0)
    assert len(provider.calls) == 1, "durante el freno no puede haber llamadas"
    assert len(queue) == 1

    provider.rate_limited = False
    clock.now = _NOW + timedelta(seconds=RATE_LIMIT_BRAKE_SECONDS + 1)
    await _bounded(backfill.run_once())

    assert len(provider.calls) == 2
    assert len(queue) == 0
    assert await _artwork_of(owner_engine, "track", track) is not None


# --- 4. el privilegio UPDATE (artwork_id) de melora_app ----------------------------------


@pytest.mark.parametrize(
    "entity",
    [
        BackfillEntity.TRACK,
        BackfillEntity.ARTIST,
        BackfillEntity.FOLLOWED_EXTERNAL_ARTIST,
        BackfillEntity.SAVED_EXTERNAL_ALBUM,
    ],
)
async def test_melora_app_puede_actualizar_artwork_id_en_las_cuatro_tablas(
    entity: BackfillEntity,
    test_db_env: Settings,
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    artwork_id = await _seed(owner_engine, "grant")
    if entity is BackfillEntity.TRACK:
        row_id = await _track_with_video(owner_engine, "GRANTVIDEO1")
    elif entity is BackfillEntity.ARTIST:
        row_id = await _artist_with_channel(owner_engine, None)
    else:
        row_id = await _external_row(
            owner_engine, entity, await _user_id(owner_engine, test_db_env), "UCgrantCANAL00000001"
        )

    async with app_engine.begin() as connection:
        result = await _bounded(
            connection.execute(
                text(f"UPDATE {entity.value} SET artwork_id = :a WHERE id = :id"),
                {"a": artwork_id, "id": row_id},
            )
        )

    assert result.rowcount == 1
    assert await _artwork_of(owner_engine, entity.value, row_id) == artwork_id


async def test_melora_app_no_puede_actualizar_otras_columnas_de_track(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    track = await _track_with_video(owner_engine, "GRANTVIDEO2")

    with pytest.raises(DBAPIError, match="permission denied"):
        async with app_engine.begin() as connection:
            await _bounded(
                connection.execute(
                    text("UPDATE track SET title = 'otro' WHERE id = :id"), {"id": track}
                )
            )




async def _track_at(
    owner_engine: AsyncEngine,  # noqa: F811
    artist: uuid.UUID,
    album: uuid.UUID,
    disc_no: int,
    track_no: int,
    artwork_id: uuid.UUID | None,
) -> uuid.UUID:
    track = await _track(owner_engine, artist, [], artwork_id)
    async with owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
                "VALUES (:album, :track, :disc, :number)"
            ),
            {"album": album, "track": track, "disc": disc_no, "number": track_no},
        )
    return track


async def test_la_pasada_de_álbumes_toma_la_primera_pista_con_carátula_sin_pisar_ninguna(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    first = await _seed(owner_engine, "primera")
    second = await _seed(owner_engine, "segunda")
    existing = await _seed(owner_engine, "previa")
    artist = await _artist(owner_engine)
    ordered = await _album(owner_engine, artist)
    kept = await _album(owner_engine, artist, existing)
    bare = await _album(owner_engine, artist)
    # La pista 2 se inserta antes que la 1 y la 0 no tiene carátula: manda disc_no, track_no.
    await _track_at(owner_engine, artist, ordered, 1, 2, second)
    await _track_at(owner_engine, artist, ordered, 1, 1, first)
    await _track_at(owner_engine, artist, ordered, 1, 0, None)
    await _track_at(owner_engine, artist, kept, 1, 1, first)
    await _track_at(owner_engine, artist, bare, 1, 1, None)
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)  # `melora_app`, no el propietario

    filled = await _bounded(store.fill_albums_from_tracks())

    assert filled == 1
    assert await _artwork_of(owner_engine, "album", ordered) == first
    assert await _artwork_of(owner_engine, "album", kept) == existing
    assert await _artwork_of(owner_engine, "album", bare) is None
    assert await _bounded(store.fill_albums_from_tracks()) == 0  # idempotente


async def _as_video(owner_engine: AsyncEngine, track: uuid.UUID, video_id: str) -> None:  # noqa: F811
    """Marca la pista como grabación de videoclip y le da una grabación (D-255)."""
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE track SET is_official_audio = false WHERE id = :track"), {"track": track}
        )
        await connection.execute(text(_RECORDING_SQL), {"track": track, "video": video_id})


async def test_la_pasada_de_álbumes_prefiere_la_pista_atv_al_videoclip(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    frame = await _seed(owner_engine, "fotogramapasada")
    official = await _seed(owner_engine, "oficialpasada")
    previous = await _seed(owner_engine, "previaatv")
    artist = await _artist(owner_engine)
    mixed = await _album(owner_engine, artist)
    only_videos = await _album(owner_engine, artist)
    kept = await _album(owner_engine, artist, previous)
    video_one = await _track_at(owner_engine, artist, mixed, 1, 1, frame)
    await _as_video(owner_engine, video_one, "VIDPASADA01")
    await _track_at(owner_engine, artist, mixed, 1, 2, official)
    for number, video_id in ((1, "VIDPASADA02"), (2, "VIDPASADA03")):
        video = await _track_at(owner_engine, artist, only_videos, 1, number, frame)
        await _as_video(owner_engine, video, video_id)
    kept_video = await _track_at(owner_engine, artist, kept, 1, 1, frame)
    await _as_video(owner_engine, kept_video, "VIDPASADA04")
    await _track_at(owner_engine, artist, kept, 1, 2, official)
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)

    await _bounded(store.fill_albums_from_tracks())

    assert await _artwork_of(owner_engine, "album", mixed) == official
    assert await _artwork_of(owner_engine, "album", only_videos) == frame
    assert await _artwork_of(owner_engine, "album", kept) == previous


async def test_rellenar_una_pista_de_videoclip_espera_a_la_atv_del_álbum_y_sin_atv_rellena(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    frame = await _seed(owner_engine, "fotogramaf10")
    official = await _seed(owner_engine, "oficialf10")
    previous = await _seed(owner_engine, "previaf10")
    artist = await _artist(owner_engine)
    mixed = await _album(owner_engine, artist)
    only_videos = await _album(owner_engine, artist)
    kept = await _album(owner_engine, artist, previous)
    video_one = await _track_at(owner_engine, artist, mixed, 1, 1, None)
    await _as_video(owner_engine, video_one, "VIDF10A01")
    atv_two = await _track_at(owner_engine, artist, mixed, 1, 2, None)
    async with owner_engine.begin() as connection:
        await connection.execute(text(_RECORDING_SQL), {"track": atv_two, "video": "ATVF10A02"})
    lone_video = await _track_at(owner_engine, artist, only_videos, 1, 1, None)
    await _as_video(owner_engine, lone_video, "VIDF10B01")
    kept_video = await _track_at(owner_engine, artist, kept, 1, 1, None)
    await _as_video(owner_engine, kept_video, "VIDF10C01")
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)

    await _bounded(store.fill_if_null(BackfillEntity.TRACK, video_one, frame))
    assert await _artwork_of(owner_engine, "album", mixed) is None  # espera a la ATV
    await _bounded(store.fill_if_null(BackfillEntity.TRACK, atv_two, official))
    assert await _artwork_of(owner_engine, "album", mixed) == official

    await _bounded(store.fill_if_null(BackfillEntity.TRACK, lone_video, frame))
    assert await _artwork_of(owner_engine, "album", only_videos) == frame
    await _bounded(store.fill_if_null(BackfillEntity.TRACK, kept_video, frame))
    assert await _artwork_of(owner_engine, "album", kept) == previous


async def test_f26_una_atv_que_ya_tenia_portada_rellena_el_album_al_rellenar_su_videoclip(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    frame = await _seed(owner_engine, "fotogramaf26a")
    official = await _seed(owner_engine, "oficialf26a")
    artist = await _artist(owner_engine)
    album = await _album(owner_engine, artist)
    video = await _track_at(owner_engine, artist, album, 1, 1, None)
    await _as_video(owner_engine, video, "VIDF26A01")
    # La ATV ya tiene portada por otra vía (S-bf1) y el álbum quedó NULL.
    atv = await _track_at(owner_engine, artist, album, 1, 2, official)
    async with owner_engine.begin() as connection:
        await connection.execute(text(_RECORDING_SQL), {"track": atv, "video": "ATVF26A02"})
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)

    await _bounded(store.fill_if_null(BackfillEntity.TRACK, video, frame))

    assert await _artwork_of(owner_engine, "album", album) == official


class _NoImageForAtv(_Provider):
    async def get_song_details(self, video_id: str) -> Any:
        if video_id.startswith("ATV"):
            self.calls.append(("song", video_id))
            return SimpleNamespace(images=())
        return await super().get_song_details(video_id)


async def test_f26_si_la_atv_no_tiene_imagen_el_album_toma_la_del_videoclip_sin_reiniciar(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    frame = await _seed(owner_engine, "fotogramaf26b")
    artist = await _artist(owner_engine)
    album = await _album(owner_engine, artist)
    video = await _track_at(owner_engine, artist, album, 1, 1, None)
    await _as_video(owner_engine, video, "VIDF26B01")
    atv = await _track_at(owner_engine, artist, album, 1, 2, None)
    async with owner_engine.begin() as connection:
        await connection.execute(text(_RECORDING_SQL), {"track": atv, "video": "ATVF26B02"})
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)
    # El vídeo se rellena mientras la ATV está pendiente: el álbum espera.
    await _bounded(store.fill_if_null(BackfillEntity.TRACK, video, frame))
    assert await _artwork_of(owner_engine, "album", album) is None
    queue = ArtworkBackfillQueue()
    queue.enqueue(BackfillEntity.TRACK, atv)
    backfill = _backfill(app_engine, queue, _NoImageForAtv())

    await _bounded(backfill.run_once())

    assert await _artwork_of(owner_engine, "album", album) == frame
    assert await _artwork_of(owner_engine, "track", atv) is None


async def test_f26_una_atv_sin_grabacion_no_bloquea_el_album_de_un_videoclip(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    frame = await _seed(owner_engine, "fotogramaf26c")
    artist = await _artist(owner_engine)
    album = await _album(owner_engine, artist)
    video = await _track_at(owner_engine, artist, album, 1, 1, None)
    await _as_video(owner_engine, video, "VIDF26C01")
    await _track_at(owner_engine, artist, album, 1, 2, None)  # ATV sin track_recording
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)

    await _bounded(store.fill_if_null(BackfillEntity.TRACK, video, frame))

    assert await _artwork_of(owner_engine, "album", album) == frame


async def test_f27_liberar_una_atv_no_libera_a_las_demas_atv_pendientes_del_álbum(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    frame = await _seed(owner_engine, "fotogramaf27")
    official = await _seed(owner_engine, "oficialf27")
    artist = await _artist(owner_engine)
    album = await _album(owner_engine, artist)
    video = await _track_at(owner_engine, artist, album, 1, 1, frame)
    await _as_video(owner_engine, video, "VIDF27A01")
    atv_one = await _track_at(owner_engine, artist, album, 1, 2, None)
    atv_two = await _track_at(owner_engine, artist, album, 1, 3, None)
    async with owner_engine.begin() as connection:
        await connection.execute(text(_RECORDING_SQL), {"track": atv_one, "video": "ATVF27A02"})
        await connection.execute(text(_RECORDING_SQL), {"track": atv_two, "video": "ATVF27A03"})
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)

    await _bounded(store.release_albums_of_track(atv_one, _KEYRING))
    assert await _artwork_of(owner_engine, "album", album) is None  # ATV2 sigue pendiente

    await _bounded(store.fill_if_null(BackfillEntity.TRACK, atv_two, official))
    assert await _artwork_of(owner_engine, "album", album) == official


# --- 5. barrido de arranque (D-251, S-sw3) -----------------------------------------------


async def test_el_barrido_recorre_los_cuatro_tipos_en_orden_y_sólo_lo_resoluble(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
    test_db_env: Settings,
) -> None:
    user_id = await _user_id(owner_engine, test_db_env)
    track_a = await _track_with_video(owner_engine, "SWEEPTRACKA")
    track_b = await _track_with_video(owner_engine, "SWEEPTRACKB")
    track_no_recording = await _track(owner_engine, await _artist(owner_engine), [], None)
    artist = await _artist_with_channel(owner_engine, "UCSWEEPARTIST")
    artist_no_channel = await _artist_with_channel(owner_engine, None)
    followed = await _external_row(
        owner_engine, BackfillEntity.FOLLOWED_EXTERNAL_ARTIST, user_id, "UCSWEEPFOLLOW"
    )
    saved = await _external_row(
        owner_engine, BackfillEntity.SAVED_EXTERNAL_ALBUM, user_id, "MPRESWEEPALBUM"
    )
    provider = _Provider()
    backfill = _backfill(app_engine, ArtworkBackfillQueue(), provider)

    for _ in range(12):
        await _bounded(backfill.run_once())

    assert sorted(provider.calls[:2]) == [("song", "SWEEPTRACKA"), ("song", "SWEEPTRACKB")]
    assert provider.calls[2:] == [
        ("artist", "UCSWEEPARTIST"),
        ("artist", "UCSWEEPFOLLOW"),
        ("album", "MPRESWEEPALBUM"),
    ]
    for table, row in (
        ("track", track_a),
        ("track", track_b),
        ("artist", artist),
        ("followed_external_artist", followed),
        ("saved_external_album", saved),
    ):
        assert await _artwork_of(owner_engine, table, row) is not None
    assert await _artwork_of(owner_engine, "track", track_no_recording) is None
    assert await _artwork_of(owner_engine, "artist", artist_no_channel) is None


async def test_lo_servido_a_mitad_del_barrido_pasa_delante(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
    test_db_env: Settings,
) -> None:
    user_id = await _user_id(owner_engine, test_db_env)
    await _track_with_video(owner_engine, "MIDTRACKA")
    await _track_with_video(owner_engine, "MIDTRACKB")
    saved = await _external_row(
        owner_engine, BackfillEntity.SAVED_EXTERNAL_ALBUM, user_id, "MPREMIDALBUM"
    )
    provider = _Provider()
    queue = ArtworkBackfillQueue()
    backfill = _backfill(app_engine, queue, provider)

    await _bounded(backfill.run_once())  # primera pista del barrido
    queue.enqueue(BackfillEntity.SAVED_EXTERNAL_ALBUM, saved)
    await _bounded(backfill.run_once())

    assert [call[0] for call in provider.calls] == ["song", "album"]
    assert provider.calls[1] == ("album", "MPREMIDALBUM")


async def test_la_lectura_del_barrido_no_devuelve_lo_irresoluble(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    track = await _track_with_video(owner_engine, "READTRACK")
    track_no_recording = await _track(owner_engine, await _artist(owner_engine), [], None)
    artist = await _artist_with_channel(owner_engine, "UCREADARTIST")
    artist_no_channel = await _artist_with_channel(owner_engine, None)
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)  # `melora_app`
    start = uuid.UUID(int=0)

    tracks = await store.sweep_page(BackfillEntity.TRACK, start, 100)
    artists = await store.sweep_page(BackfillEntity.ARTIST, start, 100)

    assert track in tracks
    assert track_no_recording not in tracks
    assert artist in artists
    assert artist_no_channel not in artists


# --- 6. alias virtual (D-252, S-live2) -----------------------------------------------------

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})


async def _artwork_row(owner_engine: AsyncEngine, artwork_id: uuid.UUID) -> Any:  # noqa: F811
    async with owner_engine.connect() as connection:
        return (
            await connection.execute(
                text(
                    "SELECT kind, state, merged_into_id, "
                    "(SELECT count(*) FROM artwork_source WHERE artwork_id = :id) AS sources "
                    "FROM artwork WHERE id = :id"
                ),
                {"id": artwork_id},
            )
        ).first()


async def _count_artwork(owner_engine: AsyncEngine, artwork_id: uuid.UUID) -> int:  # noqa: F811
    async with owner_engine.connect() as connection:
        return await connection.scalar(
            text("SELECT count(*) FROM artwork WHERE id = :id"), {"id": artwork_id}
        )


async def test_rellenar_una_pista_aliasa_su_v_y_avisa_de_v(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
    listener: _NotifyListener,
) -> None:
    real = await _seed(owner_engine, "aliaspista")
    track = await _track(owner_engine, await _artist(owner_engine), [])
    virtual = virtual_artwork_id(_KEYRING, VirtualArtworkKind.TRACK, track)
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)

    await _bounded(store.fill_if_null(BackfillEntity.TRACK, track, real))

    row = await _artwork_row(owner_engine, virtual)
    assert row.merged_into_id == real
    assert row.state == "pending"
    assert row.kind == "cover"
    assert row.sources == 0
    await listener.wait_for(virtual)


async def test_rellenar_una_pista_aliasa_tambien_sus_álbumes_rellenados(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    existing = await _seed(owner_engine, "aliasalbumprevio")
    real = await _seed(owner_engine, "aliasalbumpista")
    artist = await _artist(owner_engine)
    empty_album = await _album(owner_engine, artist)
    kept_album = await _album(owner_engine, artist, existing)
    track = await _track(owner_engine, artist, [empty_album, kept_album])
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)

    await _bounded(store.fill_if_null(BackfillEntity.TRACK, track, real))

    filled_alias = virtual_artwork_id(_KEYRING, VirtualArtworkKind.ALBUM, empty_album)
    kept_alias = virtual_artwork_id(_KEYRING, VirtualArtworkKind.ALBUM, kept_album)
    assert (await _artwork_row(owner_engine, filled_alias)).merged_into_id == real
    assert await _count_artwork(owner_engine, kept_alias) == 0


@pytest.mark.parametrize(
    ("entity", "table"),
    [
        (BackfillEntity.ARTIST, "artist"),
    ],
)
async def test_rellenar_un_artista_aliasa_con_su_tipo(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
    entity: BackfillEntity,
    table: str,
) -> None:
    real = await _seed(owner_engine, f"alias{table}")
    row_id = await _artist_with_channel(owner_engine, "UCALIASARTIST")
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)

    await _bounded(store.fill_if_null(entity, row_id, real))

    virtual = virtual_artwork_id(_KEYRING, VirtualArtworkKind(entity.value), row_id)
    assert (await _artwork_row(owner_engine, virtual)).merged_into_id == real


async def test_la_pasada_de_álbumes_aliasa_cada_álbum_rellenado(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    cover = await _seed(owner_engine, "aliaspasada")
    artist = await _artist(owner_engine)
    album = await _album(owner_engine, artist)
    await _track_at(owner_engine, artist, album, 1, 1, cover)
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)

    assert await _bounded(store.fill_albums_from_tracks()) == 1

    virtual = virtual_artwork_id(_KEYRING, VirtualArtworkKind.ALBUM, album)
    assert (await _artwork_row(owner_engine, virtual)).merged_into_id == cover


async def test_si_r_es_un_alias_v_apunta_a_su_superviviente(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    survivor = await _seed(owner_engine, "supervivienteR")
    alias_r = await _seed(owner_engine, "aliasR", merged_into_id=survivor)
    track = await _track(owner_engine, await _artist(owner_engine), [])
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)

    await _bounded(store.fill_if_null(BackfillEntity.TRACK, track, alias_r))

    virtual = virtual_artwork_id(_KEYRING, VirtualArtworkKind.TRACK, track)
    assert (await _artwork_row(owner_engine, virtual)).merged_into_id == survivor


async def test_repetir_el_relleno_no_duplica_ni_falla_y_v_no_es_reclamable(
    owner_engine: AsyncEngine,  # noqa: F811
    app_engine: AsyncEngine,  # noqa: F811
) -> None:
    real = await _seed(owner_engine, "repetir")
    other = await _seed(owner_engine, "repetirotra")
    track = await _track(owner_engine, await _artist(owner_engine), [])
    virtual = virtual_artwork_id(_KEYRING, VirtualArtworkKind.TRACK, track)
    store = ArtworkBackfillStore(app_engine, lambda: _KEYRING)

    await _bounded(store.fill_if_null(BackfillEntity.TRACK, track, real))
    await _bounded(store.fill_if_null(BackfillEntity.TRACK, track, other))  # no pisa: 0 filas
    await _bounded(
        ArtworkBackfillStore(app_engine, lambda: _KEYRING).fill_if_null(
            BackfillEntity.TRACK, track, real
        )
    )

    assert await _count_artwork(owner_engine, virtual) == 1
    assert (await _artwork_row(owner_engine, virtual)).merged_into_id == real
    # El reclamo del fetcher ignora un alias aunque este `pending`.
    fetch_store = ArtworkFetchStore(app_engine)
    assert await _bounded(fetch_store.claim_one(virtual, 60)) is None
    claimed = await _bounded(fetch_store.claim_next(60))
    assert claimed is None or claimed.artwork_id != virtual
