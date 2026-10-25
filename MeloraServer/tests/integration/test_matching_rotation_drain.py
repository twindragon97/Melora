"""M15 X4 (D-243): rotar una pista en «Matching…» cambia de verdad el orden en que el
drenador la identifica, y la espera de 6 s ya no se paga sin petición al proveedor.

Contra PostgreSQL real: la rotación va por HTTP (la misma ruta del cliente) y el
drenador es el real, con proveedor y resolución falsos sin red; el reloj es falso y
su `sleep` lo adelanta, así que nada duerme de verdad.
"""

from __future__ import annotations

import uuid

import pytest

from melora.acquisition.bulk_service import ExternalBulkTrack
from melora.interfaces.http.app import create_app
from melora.matching.models import ResolutionState
from melora.platform.config import Settings
from melora.providers.catalog import SongDetails
from tests.integration.test_bulk_download_service import (
    _insert_tracks,
    _owner_execute,
    _owner_rows,
)
from tests.integration.test_bulk_downloads_http import _BULKS, _post, _user
from tests.integration.test_bulk_drainer_provider import (
    _ATV,
    _create_external,
    _FakeProvider,
    _FakeResolution,
    _migrated,  # noqa: F401  (fixture autouse: migra y vacía)
    _World,
    world,  # noqa: F401  (fixture)
)

pytestmark = pytest.mark.asyncio

_CHANNEL = "UCx4channelx4channelx4ch"


async def _identity_bulk(
    settings: Settings, user: uuid.UUID, count: int
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    """Lote activo con `count` items `deferred(identity)` en las posiciones 0..count-1."""
    tracks = await _insert_tracks(settings, count)
    bulk_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO bulk_download_request "
        "(id, user_id, source_kind, source_ref, state, item_count) "
        "VALUES (:id, :u, 'liked', 'liked', 'active', :n)",
        {"id": bulk_id, "u": user, "n": count},
    )
    for position, track in enumerate(tracks):
        await _owner_execute(settings, "DELETE FROM track_recording WHERE track_id = :t", {"t": track})
        await _owner_execute(
            settings,
            "INSERT INTO bulk_download_item "
            "(id, bulk_id, position, track_id, variant_key, state, deferred_reason) "
            "VALUES (:id, :b, :p, :t, :v, 'deferred', 'identity')",
            {"id": uuid.uuid4(), "b": bulk_id, "p": position, "t": track, "v": f"v{position}"},
        )
    return bulk_id, tracks


async def _rotate(app, headers, bulk_id, track_id) -> None:
    response = await _post(app, headers, f"{_BULKS}/{bulk_id}/rotate", {"track_id": str(track_id)})
    assert response.status_code == 200, response.text


class _RotatesOnFirstRequest(_FakeResolution):
    """Rota `track_to_rotate` por HTTP justo cuando el drenador pide la primera identidad."""

    def __init__(self, app, headers, bulk_id, track_to_rotate) -> None:
        super().__init__(ResolutionState.NO_CANDIDATES)
        self._rotation = (app, headers, bulk_id, track_to_rotate)

    async def request(self, *, track_id, user_id, session_id):
        if not self.requests:
            await _rotate(*self._rotation)
        return await super().request(track_id=track_id, user_id=user_id, session_id=session_id)


async def test_rotar_el_ultimo_en_matching_lo_hace_el_primero_en_identificarse(
    test_db_env: Settings, world: _World  # noqa: F811
) -> None:
    app = create_app()
    user, headers = await _user(test_db_env, app)
    bulk_id, t = await _identity_bulk(test_db_env, user, 4)
    await _rotate(app, headers, bulk_id, t[3])
    resolution = _FakeResolution(ResolutionState.NO_CANDIDATES)

    await world.drainer(resolution=resolution).run_turn()

    assert [r["track_id"] for r in resolution.requests] == [t[3], t[0], t[1], t[2]]


async def test_rotar_a_mitad_de_turno_el_drenador_relee_y_el_siguiente_es_el_rotado(
    test_db_env: Settings, world: _World  # noqa: F811
) -> None:
    app = create_app()
    user, headers = await _user(test_db_env, app)
    bulk_id, t = await _identity_bulk(test_db_env, user, 4)
    resolution = _RotatesOnFirstRequest(app, headers, bulk_id, t[3])

    await world.drainer(resolution=resolution).run_turn()

    # t0 ya estaba en curso cuando se rotó t3; sin relectura seguiría t1.
    assert [r["track_id"] for r in resolution.requests] == [t[0], t[3], t[1], t[2]]


class _ChannelProvider(_FakeProvider):
    """Devuelve `channel_id` y cuenta las peticiones de crédito de artista."""

    def __init__(self, clock) -> None:
        super().__init__(clock)
        self.credit_calls = 0

    async def get_song_details(self, video_id: str) -> SongDetails:
        base = await super().get_song_details(video_id)
        return SongDetails(
            video_id=base.video_id, title=base.title, author=base.author,
            duration_s=base.duration_s, video_type=_ATV, playability_status="OK",
            channel_id=_CHANNEL,
        )

    async def get_first_artist_credit(self, video_id: str):
        self.credit_calls += 1
        self._clock.sleeps.append(0.0)  # marca de que se pidió (no mueve el reloj)
        return None


async def test_x1_materializar_con_el_artista_ya_en_el_catalogo_no_llama_ni_espera(
    test_db_env: Settings, world: _World  # noqa: F811
) -> None:
    user, _ = await _user(test_db_env, create_app())
    artist_id = uuid.uuid4()
    await _owner_execute(
        test_db_env,
        "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
        "VALUES (:id, 'Grupo Externo', 'grupo externo', 1, now())",
        {"id": artist_id},
    )
    await _owner_execute(
        test_db_env,
        "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
        "VALUES (:a, 'youtube_music', :c, 'provider_declared')",
        {"a": artist_id, "c": _CHANNEL},
    )
    world.provider = _ChannelProvider(world.clock)
    await _create_external(
        world, user, [ExternalBulkTrack(video_id="vidx1owned1", display_snapshot={"title": "X"})]
    )

    result = await world.drainer().run_turn()

    assert result.admitted == 1
    assert world.provider.credit_calls == 0
    assert world.clock.sleeps == []
    rows = await _owner_rows(test_db_env, "SELECT primary_artist_id FROM track")
    assert [r["primary_artist_id"] for r in rows] == [artist_id]


async def test_x1_control_con_el_canal_nuevo_si_pide_el_credito_y_espera_el_ritmo(
    test_db_env: Settings, world: _World  # noqa: F811
) -> None:
    user, _ = await _user(test_db_env, create_app())
    world.provider = _ChannelProvider(world.clock)
    await _create_external(
        world, user, [ExternalBulkTrack(video_id="vidx1newxx1", display_snapshot={"title": "X"})]
    )

    result = await world.drainer().run_turn()

    assert result.admitted == 1
    assert world.provider.credit_calls == 1
    assert max(world.clock.sleeps) >= 6
