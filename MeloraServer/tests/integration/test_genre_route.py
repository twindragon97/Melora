"""`GET /api/v1/genres/{genre}` (M7 T8, `m7-search.md` §3.1.3).

Contra PostgreSQL real (`melora_ci`) y con un proveedor doble sin red que cuenta
llamadas. Reutiliza la siembra y los ayudantes de T10 (`test_external_pages_route`).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.data.migrate import apply_migrations
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from melora.providers.catalog import ArtistRef, CandidateTrack, GenreKey
from melora.providers.errors import UpstreamChanged, UpstreamUnavailable
from tests.integration.test_external_pages_route import (
    _ATV,
    _OMV,
    _RATE_LIMIT_ENV,
    _SEARCH_PATH,
    _TRUNCATE,
    _UGC,
    _client,
    _counts,
    _get,
    _insert_artist,
    _insert_track,
    _owner_execute,
    _seed,
    _session,
)


class _GenreProvider:
    def __init__(
        self,
        tracks: tuple[CandidateTrack, ...] = (),
        error: Exception | None = None,
    ) -> None:
        self._tracks = tracks
        self._error = error
        self.calls: list[object] = []

    async def search_tracks(self, query: str, *, limit: int, kind=None):
        self.calls.append("tracks")
        return ()

    async def search_artists(self, query: str, *, limit: int):
        self.calls.append("artists")
        return ()

    async def search_albums(self, query: str, *, limit: int):
        self.calls.append("albums")
        return ()

    async def get_genre_tracks(self, genre: GenreKey):
        self.calls.append(genre)
        if self._error is not None:
            raise self._error
        return self._tracks

    async def aclose(self) -> None:
        return None


def _row(video_id: str, title: str = "Externa", video_type: str | None = _ATV):
    # El proveedor real no trae duración en las filas de género (§3.1.3).
    return CandidateTrack(
        video_id=video_id,
        title=title,
        artists=(ArtistRef("Grupo Externo"),),
        album_title=None,
        duration_s=None,
        video_type=video_type,
    )


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    yield
    await _owner_execute(test_db_env, _TRUNCATE)


def _path(genre: str) -> str:
    return f"/api/v1/genres/{genre}"


# --- 1. Género desconocido --------------------------------------------------


@pytest.mark.parametrize("genre", ["pop", "Rock", "rock%20", "ROCK", "classical%0A"])
async def test_genero_desconocido_da_422_sin_llamar_al_proveedor(
    test_db_env: Settings, genre: str
) -> None:
    provider = _GenreProvider((_row("v1"),))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _get(app, headers, _path(genre))

    assert response.status_code == 422
    assert provider.calls == []


# --- 2. Solo tres géneros ---------------------------------------------------


async def test_los_tres_generos_llegan_al_proveedor_con_su_clave(
    test_db_env: Settings,
) -> None:
    provider = _GenreProvider((_row("v1"),))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    for genre in ("rock", "metal", "classical"):
        response = await _get(app, headers, _path(genre))
        assert response.status_code == 200
        body = response.json()
        assert body["genre"] == genre
        assert body["external"] == {"status": "ok"}

    assert provider.calls == [GenreKey.ROCK, GenreKey.METAL, GenreKey.CLASSICAL]


# --- 3. D-151: del catálogo, una vez y en su posición -----------------------


async def test_pista_disponible_sale_del_catalogo_una_vez_y_en_su_posicion(
    test_db_env: Settings,
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _insert_artist(connection, "Grupo Prueba")
        ids["local"] = await _insert_track(
            connection, artista, "Cancion Zafiro", video_id="vid-local"
        )

    await _seed(test_db_env, fill)
    provider = _GenreProvider(
        (
            _row("vid-ext-1"),
            _row("vid-local", "Cancion Zafiro"),
            _row("vid-local", "Cancion Zafiro"),
            _row("vid-ext-2"),
        )
    )
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    rows = (await _get(app, headers, _path("rock"))).json()["tracks"]

    assert len(rows) == 3
    assert rows[0]["video_id"] == "vid-ext-1"
    assert "track_id" not in rows[0]
    assert rows[1]["track_id"] == str(ids["local"])
    assert rows[2]["video_id"] == "vid-ext-2"


# --- 4. D-150: ajena sin audio ----------------------------------------------


async def test_pista_ajena_con_recording_y_sin_audio_sale_externa_sin_track_id(
    test_db_env: Settings,
) -> None:
    async def fill(connection: AsyncConnection) -> None:
        artista = await _insert_artist(connection, "Grupo Prueba")
        await _insert_track(
            connection, artista, "Cancion Turquesa", state=None, video_id="vid-ajena"
        )

    await _seed(test_db_env, fill)
    provider = _GenreProvider((_row("vid-ajena", "Cancion Turquesa"),))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    rows = (await _get(app, headers, _path("metal"))).json()["tracks"]

    assert [row["video_id"] for row in rows] == ["vid-ajena"]
    assert "track_id" not in rows[0]


# --- 5. videoType -----------------------------------------------------------


async def test_un_video_type_no_permitido_o_ausente_no_sale(test_db_env: Settings) -> None:
    provider = _GenreProvider(
        (
            _row("vid-atv", video_type=_ATV),
            _row("vid-omv", video_type=_OMV),
            _row("vid-ugc", video_type=_UGC),
            _row("vid-none", video_type=None),
        )
    )
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    rows = (await _get(app, headers, _path("classical"))).json()["tracks"]

    assert [row["video_id"] for row in rows] == ["vid-atv", "vid-omv"]


# --- 6. Aislamiento ---------------------------------------------------------


async def test_pista_descargando_sale_del_catalogo_solo_para_su_solicitante(
    test_db_env: Settings,
) -> None:
    provider = _GenreProvider((_row("vid-desc", "Cancion Escarlata"),))
    app = create_app(catalog_provider_factory=lambda: provider)
    user_a, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)
    ids: dict[str, uuid.UUID] = {}

    async def fill(connection: AsyncConnection) -> None:
        artista = await _insert_artist(connection, "Grupo Prueba")
        ids["pista"] = await _insert_track(
            connection,
            artista,
            "Cancion Escarlata",
            state="downloading",
            requested_by=user_a,
            video_id="vid-desc",
        )

    await _seed(test_db_env, fill)

    rows_a = (await _get(app, headers_a, _path("rock"))).json()["tracks"]
    rows_b = (await _get(app, headers_b, _path("rock"))).json()["tracks"]

    assert [row.get("track_id") for row in rows_a] == [str(ids["pista"])]
    assert [row["video_id"] for row in rows_b] == ["vid-desc"]
    assert "track_id" not in rows_b[0]


# --- 7. Degradación ---------------------------------------------------------


@pytest.mark.parametrize("error", [UpstreamUnavailable("x"), UpstreamChanged("x")])
async def test_proveedor_caido_da_200_unavailable_con_pistas_vacias(
    test_db_env: Settings, error: Exception
) -> None:
    provider = _GenreProvider(error=error)
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _get(app, headers, _path("rock"))

    assert response.status_code == 200
    assert response.json() == {
        "genre": "rock",
        "tracks": [],
        "external": {"status": "unavailable"},
    }


# --- 8. Mismo limitador que la búsqueda -------------------------------------


async def test_el_limite_de_la_busqueda_tambien_cierra_la_pagina_de_genero(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(_RATE_LIMIT_ENV, "2")
    provider = _GenreProvider((_row("v1"),))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers_a = await _session(test_db_env, app)
    _, headers_b = await _session(test_db_env, app)

    for _ in range(2):
        async with _client(app) as client:
            r = await client.get(_SEARCH_PATH, params={"q": "externa"}, headers=headers_a)
        assert r.json()["external"]["status"] == "ok"
    calls_after_search = len(provider.calls)

    limited = await _get(app, headers_a, _path("rock"))

    assert limited.status_code == 200
    assert limited.json() == {
        "genre": "rock",
        "tracks": [],
        "external": {"status": "rate_limited"},
    }
    assert len(provider.calls) == calls_after_search

    other = await _get(app, headers_b, _path("rock"))

    assert other.json()["external"]["status"] == "ok"
    assert len(provider.calls) == calls_after_search + 1


# --- 9. Solo lectura --------------------------------------------------------


async def test_abrir_los_tres_generos_no_escribe_en_catalogo_ni_auditoria(
    test_db_env: Settings,
) -> None:
    async def fill(connection: AsyncConnection) -> None:
        artista = await _insert_artist(connection, "Grupo Prueba")
        await _insert_track(connection, artista, "Cancion Zafiro", video_id="vid-local")

    await _seed(test_db_env, fill)
    provider = _GenreProvider((_row("vid-local", "Cancion Zafiro"), _row("vid-ext")))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)
    before = await _counts(test_db_env)

    for genre in ("rock", "metal", "classical"):
        assert (await _get(app, headers, _path(genre))).status_code == 200

    assert await _counts(test_db_env) == before


# --- 10. Sin sesión y forma de la fila externa ------------------------------


async def test_sin_sesion_da_401_sin_llamar_al_proveedor(test_db_env: Settings) -> None:
    provider = _GenreProvider((_row("v1"),))
    app = create_app(catalog_provider_factory=lambda: provider)

    response = await _get(app, {}, _path("rock"))

    assert response.status_code == 401
    assert provider.calls == []


async def test_las_filas_externas_llevan_duration_ms_nulo(test_db_env: Settings) -> None:
    provider = _GenreProvider((_row("vid-ext"),))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    rows = (await _get(app, headers, _path("rock"))).json()["tracks"]

    assert len(rows) == 1
    assert "duration_ms" in rows[0]
    assert rows[0]["duration_ms"] is None
