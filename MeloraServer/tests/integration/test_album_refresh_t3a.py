"""Refresco de la copia de un album (D-257 S5b2/S5c) de punta a punta contra `melora_ci`.

Se construye el `AlbumRefresher` real con el motor de `melora_app` (los permisos de columna
de 0040 cuentan) y un proveedor falso cuya lectura cambia entre refrescos. Las copias se
crean con el PUT real; para envejecerlas se escribe como propietario.
"""

from __future__ import annotations

import time
import uuid

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.interfaces.http.album_refresh import (
    AlbumRefresher,
    AlbumRefreshBudget,
    RefreshRunStatus,
)
from melora.interfaces.http.external_search import ExternalSearchService
from melora.catalog.album_refresh_plan import RefreshOutcome
from melora.platform.config import Settings
from melora.providers.catalog import (
    MUSIC_VIDEO_TYPE,
    OFFICIAL_AUDIO_VIDEO_TYPE,
    AlbumDetail,
    ArtistRef,
    CandidateTrack,
)
from melora.providers.errors import UpstreamUnavailable
from tests.integration.test_external_albums_t5 import (
    _album_id,
    _app,
    _migrated,  # noqa: F401 - fixture autouse de migraciones y limpieza
    _owner,
    _Provider,
    _put,
    _session,
)

_BROWSE = _album_id("a")
_PLAYLIST = "OLAK5uy_" + "a" * 20


class _MutableProvider(_Provider):
    """`get_album` devuelve lo que `albums` tenga ahora; `None` si el id esta en `missing`."""

    def __init__(self) -> None:
        super().__init__()
        self.missing: set[str] = set()
        self.audio_fails = False

    async def get_album(self, browse_id: str):
        self.calls.append(browse_id)
        if browse_id in self.missing:
            return None
        return self._albums[browse_id]

    async def get_album_audio_tracks(self, playlist_id, *, expected_count, fallback_artists):
        if self.audio_fails:
            raise UpstreamUnavailable("audio")
        return ()


def _album(
    numbers: tuple[int, ...],
    *,
    title: str = "Album Refrescado",
    omv: tuple[int, ...] = (),
    playlist: str | None = None,
) -> AlbumDetail:
    tracks = tuple(
        CandidateTrack(
            video_id=f"copyvid{n:04d}"[:11],
            title=f"Cancion {n}",
            artists=(ArtistRef(name="Artista Uno", provider_id="UC" + "x" * 22),),
            duration_s=200 + n,
            video_type=MUSIC_VIDEO_TYPE if n in omv else OFFICIAL_AUDIO_VIDEO_TYPE,
        )
        for n in numbers
    )
    return AlbumDetail(
        browse_id=_BROWSE,
        title=title,
        artists=(ArtistRef("Artista Uno"),),
        year=2020,
        tracks=tracks,
        audio_playlist_id=playlist,
    )


class _World:
    def __init__(self, settings: Settings, provider: _MutableProvider, refresher: AlbumRefresher):
        self.settings = settings
        self.provider = provider
        self.refresher = refresher

    async def positions(self) -> list[tuple[int, str, bool]]:
        rows = await _owner(
            self.settings,
            "SELECT track_no, provider_video_id, upstream_missing_since IS NOT NULL "
            "FROM album_track ORDER BY track_no",
        )
        return [(r[0], r[1], r[2]) for r in rows]

    async def ref(self) -> dict:
        row = (
            await _owner(
                self.settings,
                "SELECT fetched_at, upstream_suspect_since, "
                "EXTRACT(EPOCH FROM (refresh_claimed_until - now())) AS claim_secs "
                "FROM album_provider_ref",
            )
        )[0]
        return {"fetched_at": row[0], "suspect": row[1], "claim_secs": row[2]}

    async def age(self) -> None:
        """Hace la copia vieja y caduca la reserva, como si hubiera pasado el tiempo."""
        await _owner(
            self.settings,
            "UPDATE album_provider_ref SET refresh_claimed_until = now() - interval '1 minute', "
            "fetched_at = now() - interval '40 days'",
        )

    async def refresh(self, browse_id: str = _BROWSE):
        return await self.refresher.refresh(browse_id)


@pytest.fixture
async def world(test_db_env: Settings):
    provider = _MutableProvider()
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    refresher = AlbumRefresher(
        engine,
        ExternalSearchService(provider),
        None,  # type: ignore[arg-type]  # las lecturas de prueba no llevan imagenes
        AlbumRefreshBudget(100, time.monotonic),
    )
    yield _World(test_db_env, provider, refresher)
    await engine.dispose()


async def _create_copy(world: _World, detail: AlbumDetail) -> None:
    world.provider._albums[_BROWSE] = detail
    app = _app(world.provider)
    _, headers = await _session(world.settings, app)
    assert (await _put(app, headers)).status_code == 200


async def _count(settings: Settings, table: str) -> int:
    return (await _owner(settings, f"SELECT count(*) FROM {table}"))[0][0]


async def _seed_asset(settings: Settings, video_id: str) -> uuid.UUID:
    track_id = (
        await _owner(
            settings, "SELECT track_id FROM album_track WHERE provider_video_id = :v", {"v": video_id}
        )
    )[0][0]
    asset_id = uuid.uuid4()
    await _owner(
        settings,
        "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, container, "
        "codec, bitrate_bps, sample_rate_hz, channels, duration_ms_measured, source_kind, "
        "source_ref, acquired_at, acquired_by_source_id, state) "
        "VALUES (:id, :sha, 'ref', 1000, 'm4a', 'aac', 128000, 44100, 2, 200000, "
        "'youtube_music', 'x', now(), NULL, 'available')",
        {"id": asset_id, "sha": uuid.uuid4().hex},
    )
    await _owner(
        settings,
        "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
        "VALUES (:t, :a, true, 'auto', now())",
        {"t": track_id, "a": asset_id},
    )
    return track_id


_V1, _V2, _V3, _V4 = ("copyvid0001", "copyvid0002", "copyvid0003", "copyvid0004")


# --- 1 y 2. Una pista desaparece del proveedor y luego vuelve -------------------


async def test_pista_quitada_en_origen_se_marca_no_se_borra_y_su_audio_sigue(
    world: _World,
) -> None:
    await _create_copy(world, _album((1, 2, 3)))
    track_id = await _seed_asset(world.settings, _V2)
    tables = ("album_track", "track", "audio_asset", "track_asset")
    before = {t: await _count(world.settings, t) for t in tables}
    world.provider._albums[_BROWSE] = _album((1, 3))
    await world.age()

    result = await world.refresh()

    assert (result.status, result.outcome) == (RefreshRunStatus.APPLIED, RefreshOutcome.APPLY)
    assert await world.positions() == [(1, _V1, False), (2, _V2, True), (3, _V3, False)]
    assert {t: await _count(world.settings, t) for t in tables} == before
    asset = await _owner(
        world.settings,
        "SELECT ta.asset_id FROM track_asset ta JOIN audio_asset a ON a.id = ta.asset_id "
        "WHERE ta.track_id = :t AND a.state = 'available'",
        {"t": track_id},
    )
    assert len(asset) == 1
    ref = await world.ref()
    assert ref["fetched_at"] is not None and ref["claim_secs"] is None


async def test_pista_que_vuelve_limpia_la_marca_y_el_orden_es_el_del_proveedor(
    world: _World,
) -> None:
    await _create_copy(world, _album((1, 2, 3)))
    world.provider._albums[_BROWSE] = _album((1, 3))
    await world.age()
    await world.refresh()
    assert (await world.positions())[1] == (2, _V2, True)
    world.provider._albums[_BROWSE] = _album((1, 2, 3))
    await world.age()

    result = await world.refresh()

    assert result.status is RefreshRunStatus.APPLIED
    assert await world.positions() == [(1, _V1, False), (2, _V2, False), (3, _V3, False)]


# --- 3. Reordenar sin chocar con ux_album_track_position -------------------------


async def test_reordenar_renumera_en_el_orden_nuevo_sin_violar_la_unicidad(
    world: _World,
) -> None:
    await _create_copy(world, _album((1, 2, 3)))
    world.provider._albums[_BROWSE] = _album((3, 2, 1))
    await world.age()

    result = await world.refresh()

    assert result.status is RefreshRunStatus.APPLIED
    assert await world.positions() == [(1, _V3, False), (2, _V2, False), (3, _V1, False)]
    page = await _owner(world.settings, "SELECT total_tracks FROM album")
    assert page[0][0] == 3


# --- 4 y 5. Sustitucion fallida y proveedor caido: espera de 15 minutos ----------


async def test_sustitucion_fallida_con_videoclip_solo_actualiza_metadatos_y_espera_15_min(
    world: _World,
) -> None:
    await _create_copy(world, _album((1, 2, 3), omv=(2,), playlist=_PLAYLIST))
    before = await world.positions()
    world.provider._albums[_BROWSE] = _album(
        (3, 2), title="Titulo Nuevo", omv=(2,), playlist=_PLAYLIST
    )
    world.provider.audio_fails = True
    await world.age()
    old_fetched_at = (await world.ref())["fetched_at"]

    result = await world.refresh()

    assert (result.status, result.outcome) == (
        RefreshRunStatus.APPLIED,
        RefreshOutcome.METADATA_ONLY,
    )
    assert await world.positions() == before
    ref = await world.ref()
    assert ref["fetched_at"] == old_fetched_at
    assert 14 * 60 < ref["claim_secs"] <= 15 * 60
    title = (await _owner(world.settings, "SELECT title FROM album"))[0][0]
    assert title == "Titulo Nuevo"


async def test_proveedor_caido_no_cambia_nada_y_espera_15_min(world: _World) -> None:
    await _create_copy(world, _album((1, 2, 3)))
    before = await world.positions()
    await world.age()
    old_fetched_at = (await world.ref())["fetched_at"]
    world.provider.get_album = _raise_unavailable  # type: ignore[method-assign]

    result = await world.refresh()

    assert (result.status, result.outcome) == (RefreshRunStatus.APPLIED, RefreshOutcome.BACKOFF)
    assert await world.positions() == before
    ref = await world.ref()
    assert ref["fetched_at"] == old_fetched_at
    assert 14 * 60 < ref["claim_secs"] <= 15 * 60


async def _raise_unavailable(browse_id: str):
    raise UpstreamUnavailable("caido")


# --- 6. Lectura sospechosa: se confirma a las 24 h --------------------------------


async def test_lectura_sospechosa_no_marca_a_la_primera_y_si_a_la_segunda_tras_24_h(
    world: _World,
) -> None:
    await _create_copy(world, _album((1, 2, 3)))
    world.provider._albums[_BROWSE] = _album((1,))
    await world.age()

    first = await world.refresh()

    assert (first.status, first.outcome) == (RefreshRunStatus.APPLIED, RefreshOutcome.FIRST_SUSPECT)
    assert all(not missing for _, _, missing in await world.positions())
    ref = await world.ref()
    assert ref["suspect"] is not None
    assert 23 * 3600 < ref["claim_secs"] <= 24 * 3600

    await _owner(
        world.settings,
        "UPDATE album_provider_ref SET upstream_suspect_since = now() - interval '25 hours', "
        "refresh_claimed_until = now() - interval '1 minute'",
    )
    second = await world.refresh()

    assert (second.status, second.outcome) == (RefreshRunStatus.APPLIED, RefreshOutcome.APPLY)
    assert await world.positions() == [(1, _V1, False), (2, _V2, True), (3, _V3, True)]
    assert (await world.ref())["suspect"] is None


async def test_perder_exactamente_la_mitad_no_es_sospechoso_y_se_aplica_a_la_primera(
    world: _World,
) -> None:
    await _create_copy(world, _album((1, 2, 3, 4)))
    world.provider._albums[_BROWSE] = _album((1, 3))
    await world.age()

    result = await world.refresh()

    assert (result.status, result.outcome) == (RefreshRunStatus.APPLIED, RefreshOutcome.APPLY)
    assert await world.positions() == [
        (1, _V1, False), (2, _V2, True), (3, _V3, False), (4, _V4, True)
    ]
    assert (await world.ref())["suspect"] is None


async def test_album_que_el_proveedor_ya_no_tiene_sigue_la_misma_regla_de_las_24_h(
    world: _World,
) -> None:
    await _create_copy(world, _album((1, 2, 3)))
    world.provider.missing.add(_BROWSE)
    await world.age()

    first = await world.refresh()

    assert first.outcome is RefreshOutcome.FIRST_SUSPECT
    assert all(not missing for _, _, missing in await world.positions())
    await _owner(
        world.settings,
        "UPDATE album_provider_ref SET upstream_suspect_since = now() - interval '25 hours', "
        "refresh_claimed_until = now() - interval '1 minute'",
    )

    second = await world.refresh()

    assert second.outcome is RefreshOutcome.APPLY
    assert all(missing for _, _, missing in await world.positions())
    assert (await world.ref())["suspect"] is None


# --- 7. Lo que no es copia no se toca ---------------------------------------------


async def test_un_album_sin_referencia_no_se_toca_y_un_id_sin_copia_no_se_reserva(
    world: _World,
) -> None:
    await _create_copy(world, _album((1, 2, 3)))
    artist_id, plain_id = uuid.uuid4(), uuid.uuid4()
    await _owner(
        world.settings,
        "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
        "VALUES (:id, 'Otro', 'otro', 1, now())",
        {"id": artist_id},
    )
    await _owner(
        world.settings,
        "INSERT INTO album (id, title, title_normalized, primary_artist_id, release_date, "
        "release_type, edition, total_tracks, normalizer_version, created_at) "
        "VALUES (:id, 'Suelto', 'suelto', :a, NULL, 'album', 'standard', 1, 1, now())",
        {"id": plain_id, "a": artist_id},
    )
    snapshot_sql = "SELECT title, total_tracks, artwork_id, primary_artist_id FROM album WHERE id = :id"
    plain_before = await _owner(world.settings, snapshot_sql, {"id": plain_id})
    world.provider._albums[_BROWSE] = _album((1, 3), title="Otro Titulo")
    await world.age()

    applied = await world.refresh()
    unknown = await world.refresh(_album_id("z"))

    assert applied.status is RefreshRunStatus.APPLIED
    assert unknown.status is RefreshRunStatus.NOT_CLAIMED
    assert await _owner(world.settings, snapshot_sql, {"id": plain_id}) == plain_before
    assert await _count(world.settings, "album_provider_ref") == 1
    assert world.provider.calls.count(_album_id("z")) == 0
    in_plain = await _owner(
        world.settings, "SELECT count(*) FROM album_track WHERE album_id = :id", {"id": plain_id}
    )
    assert in_plain[0][0] == 0


# --- 8. Auditoria ---------------------------------------------------------------------


async def test_el_refresco_aplicado_deja_una_fila_de_auditoria_del_sistema_con_contadores(
    world: _World,
) -> None:
    await _create_copy(world, _album((1, 2, 3)))
    world.provider._albums[_BROWSE] = _album((1, 3))
    await world.age()

    await world.refresh()

    rows = await _owner(
        world.settings,
        "SELECT actor_kind, actor_user_id, change_summary->>'marked_count', "
        "change_summary->>'added_count', change_summary->>'unmarked_count', "
        "change_summary->>'kept_count' "
        "FROM audit_event WHERE action = 'catalog.album_import.refreshed'",
    )
    assert len(rows) == 1
    kind, user_id, marked, added, unmarked, kept = rows[0]
    assert (kind, user_id) == ("system", None)
    assert (marked, added, unmarked, kept) == ("1", "0", "0", "0")


async def test_el_presupuesto_agotado_libera_la_reserva_y_no_llama_al_proveedor(
    test_db_env: Settings,
) -> None:
    provider = _MutableProvider()
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    refresher = AlbumRefresher(
        engine, ExternalSearchService(provider), None,  # type: ignore[arg-type]
        AlbumRefreshBudget(0, time.monotonic),
    )
    world = _World(test_db_env, provider, refresher)
    await _create_copy(world, _album((1, 2, 3)))
    calls = len(provider.calls)
    await world.age()

    result = await world.refresh()

    assert result.status is RefreshRunStatus.BUDGET_EXHAUSTED
    assert len(provider.calls) == calls
    assert (await world.ref())["claim_secs"] is None
    await engine.dispose()


# --- T3b. Concurrencia, cerrojo, espera, tope y fila sin provider_video_id ---------------

_AUDIT_SQL = "SELECT count(*) FROM audit_event WHERE action = :a"
_REFRESHED = {"a": "catalog.album_import.refreshed"}
_SKIPPED = {"a": "catalog.album_import.refresh_skipped"}


async def _audit_count(settings: Settings, params: dict) -> int:
    return (await _owner(settings, _AUDIT_SQL, params))[0][0]


async def test_dos_refrescos_a_la_vez_reservan_una_sola_vez(world: _World) -> None:
    import asyncio

    await _create_copy(world, _album((1, 2, 3)))
    world.provider._albums[_BROWSE] = _album((1, 3))
    await world.age()
    calls_before = len(world.provider.calls)

    results = await asyncio.gather(world.refresh(), world.refresh())

    assert sorted(r.status.value for r in results) == ["applied", "not_claimed"]
    assert len(world.provider.calls) - calls_before == 1
    assert await _audit_count(world.settings, _REFRESHED) == 1


async def test_reserva_tomada_a_mitad_de_vuelo_no_escribe_nada(world: _World) -> None:
    await _create_copy(world, _album((1, 2, 3)))
    world.provider._albums[_BROWSE] = _album((1, 3), title="Titulo Que No Debe Entrar")
    await world.age()
    positions_before = await world.positions()
    fetched_before = (await world.ref())["fetched_at"]
    title_before = (await _owner(world.settings, "SELECT title FROM album"))[0][0]
    audit_before = await _audit_count(world.settings, _REFRESHED)
    original_get_album = world.provider.get_album

    async def get_album_while_another_worker_takes_the_claim(browse_id: str):
        await _owner(
            world.settings,
            "UPDATE album_provider_ref SET refresh_claimed_until = now() + interval '1 hour'",
        )
        return await original_get_album(browse_id)

    world.provider.get_album = get_album_while_another_worker_takes_the_claim  # type: ignore[method-assign]

    result = await world.refresh()

    assert result.status is RefreshRunStatus.CLAIM_LOST
    assert await world.positions() == positions_before
    ref = await world.ref()
    assert ref["fetched_at"] == fetched_before
    assert 59 * 60 < ref["claim_secs"] <= 60 * 60  # sigue siendo la del otro trabajador
    assert (await _owner(world.settings, "SELECT title FROM album"))[0][0] == title_before
    assert await _audit_count(world.settings, _REFRESHED) == audit_before


async def test_la_espera_tras_un_proveedor_caido_se_respeta(world: _World) -> None:
    await _create_copy(world, _album((1, 2, 3)))
    await world.age()
    world.provider.get_album = _raise_unavailable  # type: ignore[method-assign]
    first = await world.refresh()
    assert first.outcome is RefreshOutcome.BACKOFF
    attempts = []

    async def count_calls(browse_id: str):
        attempts.append(browse_id)
        raise UpstreamUnavailable("no debia llamarse")

    world.provider.get_album = count_calls  # type: ignore[method-assign]

    second = await world.refresh()

    assert second.status is RefreshRunStatus.NOT_CLAIMED
    assert attempts == []


async def test_pasar_del_tope_de_200_posiciones_se_salta_y_espera_24_h(world: _World) -> None:
    started = time.monotonic()
    await _create_copy(world, _album(tuple(range(1, 201))))
    print(f"CAP_FIXTURE_SECONDS={time.monotonic() - started:.1f}")
    assert len(await world.positions()) == 200
    # 199 de las viejas + 1 nueva = 200 presentes (importable), y la que falta se conserva: 201.
    world.provider._albums[_BROWSE] = _album((*range(1, 200), 201))
    await world.age()
    before = await world.positions()

    result = await world.refresh()

    assert (result.status, result.outcome) == (RefreshRunStatus.APPLIED, RefreshOutcome.SKIP_CAP)
    assert await world.positions() == before
    rows = await _owner(
        world.settings,
        "SELECT change_summary->>'reason' FROM audit_event WHERE action = :a",
        _SKIPPED,
    )
    assert [r[0] for r in rows] == ["position_cap"]
    assert 23 * 3600 < (await world.ref())["claim_secs"] <= 24 * 3600


async def test_fila_sin_provider_video_id_no_rompe_el_refresco(world: _World) -> None:
    await _create_copy(world, _album((1, 2, 3)))
    await _owner(
        world.settings, "UPDATE album_track SET provider_video_id = NULL WHERE track_no = 3"
    )
    world.provider._albums[_BROWSE] = _album((1, 2))
    await world.age()

    result = await world.refresh()

    positions = await world.positions()
    assert result.status is RefreshRunStatus.APPLIED
    # La fila que el plan no conoce va al final y no se queda en `track_no + 10000`.
    assert [(no, video_id) for no, video_id, _ in positions] == [
        (1, "copyvid0001"),
        (2, "copyvid0002"),
        (3, None),
    ]


async def test_posicion_nueva_que_resuelve_a_la_pista_de_una_fila_sin_video_id_se_omite(
    world: _World,
) -> None:
    await _create_copy(world, _album((1, 2, 3)))
    # La fila 3 pierde su video_id y su grabacion pasa al video 4: el video 4, nuevo para el
    # plan, resuelve a una pista que ya esta en el album pero que el plan no conoce.
    await _owner(
        world.settings, "UPDATE album_track SET provider_video_id = NULL WHERE track_no = 3"
    )
    await _owner(
        world.settings,
        "UPDATE track_recording SET video_id = :new WHERE video_id = :old",
        {"new": _V4, "old": _V3},
    )
    world.provider._albums[_BROWSE] = _album((1, 2, 4))
    await world.age()

    result = await world.refresh()

    assert result.status is RefreshRunStatus.APPLIED
    assert await _count(world.settings, "album_track") == 3
    # La posicion nueva se omite, pero su numero cuenta: la fila sin video_id va detras (4).
    assert (await world.ref())["fetched_at"] is not None
    assert [(no, video_id) for no, video_id, _ in await world.positions()] == [
        (1, _V1),
        (2, _V2),
        (4, None),
    ]
