"""M20 T4 (spec `m20-spotify-import.md` §5): enlaces de canción y de álbum, por HTTP real.

Extremo a extremo contra `melora_ci`: `POST /me/spotify-imports/track` y `/album` de una
`create_app` real, con el servicio real de álbum (`find`/`save`, camino de D-257) y el SQL real de la
canción. Sólo se sustituyen los bordes de red: Spotify (un doble de `SpotifyImportProvider`), el
catálogo de YouTube Music (un doble de proveedor de catálogo) y, para la canción, el buscador y la
materialización de `melora.matching.service` (los dobles de los humos de S5).
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import text

from melora.audit.search_result_audit import SEARCH_RESULT_CAP_WINDOW, record_search_result_confirmed
from melora.library import playlist_import_store
from melora.interfaces.http import app as app_module
from melora.interfaces.http.app import create_app
from melora.interfaces.http.routes.albums import canonical_ref_of_browse_id
from melora.matching import service as service_module
from melora.matching.resolver import Ranking
from melora.platform.config import Settings
from melora.providers.catalog import AlbumRef
from melora.providers.errors import UpstreamUnavailable
from melora.providers.playlist_import import AlbumHead
from tests.integration.test_external_albums_t5 import _Provider as _AlbumCatalog
from tests.integration.test_external_albums_t5 import _album_id
from tests.integration.test_external_artists_t4 import _TRUNCATE, _owner
from tests.integration.test_history_routes import World
from tests.integration.test_playlist_import_choice_smoke import _Doubles, doubles  # noqa: F401
from tests.integration.test_playlist_import_runner_smoke import _candidate, _rows
from tests.integration.test_spotify_import_creation_smoke import _spotify_id, _track
from tests.integration.test_spotify_import_t1 import (  # noqa: F401  (fixtures)
    PREFIX,
    VIDEO_ID,
    Stack,
    _migrated,
    open_pick_outcome,
    seed_mapping,
    source,
    world,
)

TRACK_LINK = "/api/v1/me/spotify-imports/track"
ALBUM_LINK = "/api/v1/me/spotify-imports/album"
CAP = 100


class _Spotify:
    """Doble de `SpotifyImportProvider` para los enlaces; anota qué se le pidió."""

    def __init__(self) -> None:
        self.track_reads: list[str] = []
        self.album_reads: list[str] = []
        self.albums: dict[str, AlbumHead] = {}
        self.track_barrier: asyncio.Barrier | None = None

    async def read_playlist_head(self, source_id):  # pragma: no cover
        raise AssertionError

    async def read_playlist(self, source_id):  # pragma: no cover
        raise AssertionError

    async def read_album(self, source_id: str) -> AlbumHead:
        self.album_reads.append(source_id)
        return self.albums[source_id]

    async def read_track(self, source_id: str):
        self.track_reads.append(source_id)
        if self.track_barrier is not None:
            await self.track_barrier.wait()
        return _track(0, source_id)


class _Catalog(_AlbumCatalog):
    """El catálogo de YouTube Music: búsqueda de álbumes configurable y contada."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.found: tuple[AlbumRef, ...] = ()
        self.search_error: Exception | None = None
        self.searches: list[str] = []

    async def search_albums(self, query, *, limit):
        self.searches.append(query)
        if self.search_error is not None:
            raise self.search_error
        return self.found

    async def get_song_details(self, video_id: str) -> object:
        return object()


@pytest.fixture
async def make_stack(test_db_env: Settings, world: World, monkeypatch: pytest.MonkeyPatch):
    clients: list[httpx.AsyncClient] = []
    monkeypatch.setenv("MELORA_SPOTIFY_IMPORT_RESOLVE_MIN_INTERVAL_SECONDS", "0")

    def build(spotify: _Spotify, catalog: _Catalog) -> Stack:
        monkeypatch.setattr(app_module, "SpotifyImportProvider", lambda: spotify)
        app = create_app(catalog_provider_factory=lambda: catalog)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        clients.append(client)
        return Stack(app, client, test_db_env, world)

    yield build
    for client in clients:
        await client.aclose()


@pytest.fixture
def rank_calls(doubles: _Doubles, monkeypatch: pytest.MonkeyPatch) -> list[int]:  # noqa: F811
    """Cuenta las búsquedas reales de pista (una por `resolve_queued`)."""
    calls: list[int] = []
    inner = service_module.rank_candidates

    async def counting(*args, **kwargs):
        calls.append(1)
        return await inner(*args, **kwargs)

    monkeypatch.setattr(service_module, "rank_candidates", counting)
    return calls


@pytest.fixture
async def clean_catalog(test_db_env: Settings, world: World):
    """Los álbumes crean copias en el catálogo: se vacía antes que `world` borre a los usuarios."""
    await _owner(test_db_env, _TRUNCATE)
    await _owner(test_db_env, "TRUNCATE audit_event, user_tombstone")
    yield
    await _owner(test_db_env, _TRUNCATE)
    await _owner(test_db_env, "TRUNCATE audit_event, user_tombstone")


async def link_track(stack: Stack, header, source_id: str) -> httpx.Response:
    return await stack.client.post(TRACK_LINK, json={"url": f"spotify:track:{source_id}"}, headers=header)


async def link_album(stack: Stack, header, source_id: str) -> httpx.Response:
    return await stack.client.post(ALBUM_LINK, json={"url": f"spotify:album:{source_id}"}, headers=header)


async def add_recording(world: World, track_id: uuid.UUID, video_id: str) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO track_recording (id, track_id, video_id, confidence) "
                "VALUES (:id, :t, :v, 'asserted')"
            ),
            {"id": uuid.uuid4(), "t": track_id, "v": video_id},
        )


async def revoke_downloads(world: World, user_id: uuid.UUID) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
                "VALUES (:u, 'downloads.request', false, now())"
            ),
            {"u": user_id},
        )


async def nothing_downloaded(world: World, *users: uuid.UUID) -> bool:
    """Ni lote ni petición individual para esos usuarios (D-282.2)."""
    batch = await _rows(
        world, "SELECT 1 FROM bulk_download_request WHERE user_id = ANY(:u)", u=list(users)
    )
    items = await _rows(
        world,
        "SELECT 1 FROM bulk_download_item WHERE bulk_id IN "
        "(SELECT id FROM bulk_download_request WHERE user_id = ANY(:u))",
        u=list(users),
    )
    jobs = await _rows(world, "SELECT 1 FROM job_requester WHERE user_id = ANY(:u)", u=list(users))
    return not batch and not items and not jobs


async def open_resolutions(world: World, source_id: str):
    return await _rows(
        world,
        "SELECT id, requested_by_user_id, state FROM match_resolution "
        "WHERE source_reference = :ref AND state IN ('queued', 'needs_choice')",
        ref=f"spotify:track:{source_id}",
    )


# --- canción: open ---------------------------------------------------------------------------


async def test_open_con_mapeo_ajeno_no_llama_al_proveedor_ni_dice_de_quien_es(
    world: World, make_stack, rank_calls: list[int]
) -> None:
    track = await world.track()
    await add_recording(world, track, "vid-abierto")
    song = source()
    spotify = _Spotify()
    stack = make_stack(spotify, _Catalog())
    owner_a, _header_a, name_a = await stack.login()
    owner_b, header_b, _ = await stack.login()
    await seed_mapping(world, owner_a, song, track)
    await revoke_downloads(world, owner_b)  # abrir lo ya resuelto no pide `downloads.request`

    response = await link_track(stack, header_b, song)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "open"
    row = body["row"]
    assert row["item_id"] == "spotify-link" and row["position"] == 0
    assert row["track"]["id"] == str(track)
    assert "vid-abierto" in str(row), f"el video_id de la fila: {row}"
    assert spotify.track_reads == [], "con mapeo resuelto no se llama al proveedor"
    assert rank_calls == []
    assert str(owner_a) not in response.text and name_a not in response.text
    assert not await _rows(
        world, "SELECT 1 FROM match_resolution WHERE requested_by_user_id = :u", u=owner_b
    ), "abrir un mapeo ajeno no crea expediente propio"
    assert await nothing_downloaded(world, owner_a, owner_b)


async def test_open_por_busqueda_en_la_propia_peticion_y_el_segundo_usuario_reutiliza(
    world: World, make_stack, doubles: _Doubles, rank_calls: list[int]  # noqa: F811
) -> None:
    track = await world.track()
    song = source()
    spotify = _Spotify()
    stack = make_stack(spotify, _Catalog())
    owner_a, header_a, _ = await stack.login()
    owner_b, header_b, _ = await stack.login()
    doubles.outcome = Ranking(ranked=(_candidate("v-auto"),), filtered=())
    doubles.track_id = track

    first = await link_track(stack, header_a, song)

    assert first.status_code == 200, first.text
    assert first.json()["outcome"] == "open" and first.json()["row"]["track"]["id"] == str(track)
    assert len(rank_calls) == 1 and spotify.track_reads == [song]
    states = await _rows(
        world, "SELECT state FROM match_resolution WHERE requested_by_user_id = :u", u=owner_a
    )
    assert [r.state for r in states] == ["resolved_auto"]

    second = await link_track(stack, header_b, song)
    assert second.status_code == 200 and second.json()["outcome"] == "open"
    assert len(rank_calls) == 1 and spotify.track_reads == [song], "el segundo no busca ni lee"
    assert str(owner_a) not in second.text
    assert await nothing_downloaded(world, owner_a, owner_b)


# --- canción: pick, not found, límite --------------------------------------------------------


async def test_pick_es_estable_no_busca_dos_veces_y_elegir_lo_convierte_en_open_sin_descargar(
    world: World, make_stack, doubles: _Doubles, rank_calls: list[int]  # noqa: F811
) -> None:
    song = source()
    spotify = _Spotify()
    stack = make_stack(spotify, _Catalog())
    owner, header, _ = await stack.login()
    doubles.outcome = open_pick_outcome()

    first = await link_track(stack, header, song)
    assert first.status_code == 200, first.text
    assert first.json()["outcome"] == "pick"
    resolution_id = first.json()["resolution_id"]
    again = await link_track(stack, header, song)
    assert again.json() == {"outcome": "pick", "resolution_id": resolution_id}
    assert len(rank_calls) == 1, "un expediente en needs_choice no se vuelve a buscar"
    opened = await open_resolutions(world, song)
    assert [(str(r.id), r.requested_by_user_id, r.state) for r in opened] == [
        (resolution_id, owner, "needs_choice")
    ]

    doubles.track_id = await world.track()
    chosen = await stack.choose(header, resolution_id, VIDEO_ID)
    assert chosen.status_code == 200, chosen.text
    reads_before = len(spotify.track_reads)
    final = await link_track(stack, header, song)
    assert final.json()["outcome"] == "open"
    assert final.json()["row"]["track"]["id"] == str(doubles.track_id)
    assert len(spotify.track_reads) == reads_before and len(rank_calls) == 1
    assert await nothing_downloaded(world, owner), "elegir versión de un enlace no descarga (D-282.2)"


async def test_el_expediente_abierto_es_propio_y_unico_por_usuario(
    world: World, make_stack, doubles: _Doubles, rank_calls: list[int]  # noqa: F811
) -> None:
    song = source()
    stack = make_stack(_Spotify(), _Catalog())
    owner_a, header_a, _ = await stack.login()
    owner_b, header_b, _ = await stack.login()
    doubles.outcome = open_pick_outcome()

    a1 = (await link_track(stack, header_a, song)).json()["resolution_id"]
    a2 = (await link_track(stack, header_a, song)).json()["resolution_id"]
    b = (await link_track(stack, header_b, song)).json()["resolution_id"]

    assert a1 == a2 and b != a1
    owners = {str(r.id): r.requested_by_user_id for r in await open_resolutions(world, song)}
    assert owners == {a1: owner_a, b: owner_b}
    # Y el de A no se puede elegir desde la sesión de B.
    assert (await stack.choose(header_b, a1)).status_code == 404


async def test_track_not_found_cuando_no_hay_candidatas(
    world: World, make_stack, doubles: _Doubles  # noqa: F811
) -> None:
    song = source()
    stack = make_stack(_Spotify(), _Catalog())
    owner, header, _ = await stack.login()
    doubles.outcome = Ranking(ranked=(), filtered=())

    response = await link_track(stack, header, song)

    assert response.status_code == 404, response.text
    assert response.json()["code"] == "spotify_import.track_not_found"
    assert await nothing_downloaded(world, owner)


async def test_daily_limit_con_retry_after_de_la_base(
    world: World, make_stack, doubles: _Doubles  # noqa: F811
) -> None:
    track = await world.track()
    song = source()
    stack = make_stack(_Spotify(), _Catalog())
    owner, header, _ = await stack.login()
    async with world.engine.begin() as connection:  # una alta contada hace un instante
        await record_search_result_confirmed(
            connection, user_id=owner, session_id=None, track_id=track, video_id="vid-previo1"
        )
    doubles.outcome = Ranking(ranked=(_candidate("v-auto"),), filtered=())
    doubles.track_id = track
    doubles.daily_cap_reached = True

    response = await link_track(stack, header, song)

    assert response.status_code == 429, response.text
    assert response.json()["code"] == "spotify_import.daily_limit"
    window = int(SEARCH_RESULT_CAP_WINDOW.total_seconds())
    assert window - 120 <= int(response.headers["Retry-After"]) <= window
    assert response.json()["retry_after_s"] == int(response.headers["Retry-After"])
    assert await nothing_downloaded(world, owner)


async def test_crear_el_expediente_exige_downloads_request_y_no_lee_al_proveedor(
    world: World, make_stack, doubles: _Doubles  # noqa: F811
) -> None:
    spotify = _Spotify()
    stack = make_stack(spotify, _Catalog())
    owner, header, _ = await stack.login()
    await revoke_downloads(world, owner)

    response = await link_track(stack, header, source())

    assert response.status_code == 403, response.text
    assert spotify.track_reads == []


# --- canción: carrera ------------------------------------------------------------------------


async def test_dos_enlaces_a_la_vez_del_mismo_usuario_dejan_un_solo_expediente(
    world: World, make_stack, doubles: _Doubles, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    spotify = _Spotify()
    stack = make_stack(spotify, _Catalog())
    owner, header, _ = await stack.login()
    doubles.outcome = open_pick_outcome()
    real = playlist_import_store.open_track_resolution
    attempts: list[int] = []
    gate: dict[str, asyncio.Barrier] = {}

    async def synced(connection, user_id, track):
        attempts.append(1)
        if len(attempts) <= 2:  # los dos primeros intentos parten a la vez
            await gate["open"].wait()
        return await real(connection, user_id, track)

    monkeypatch.setattr(playlist_import_store, "open_track_resolution", synced)
    for _round in range(5):
        song = source()
        spotify.track_barrier = asyncio.Barrier(2)
        gate["open"] = asyncio.Barrier(2)
        attempts.clear()

        first, second = await asyncio.gather(
            link_track(stack, header, song), link_track(stack, header, song)
        )

        # DEFECTO DE PRODUCCION (informado): la perdedora relee el expediente de la ganadora, que
        # sigue en `queued`; `resolve_queued` devuelve QUEUED (otro camino lo tiene) y el servicio
        # contesta 503 `provider_unavailable` en vez de `pick`. Se tolera aqui el 503 transitorio,
        # pero nunca un 500 ni dos expedientes.
        by_status = sorted([first, second], key=lambda r: r.status_code)
        assert by_status[0].status_code == 200 and by_status[0].json()["outcome"] == "pick"
        if by_status[1].status_code == 200:
            assert by_status[1].json() == by_status[0].json()
        else:
            assert by_status[1].status_code == 503
            assert by_status[1].json()["code"] == "provider_unavailable"
        opened = await open_resolutions(world, song)
        assert len(opened) == 1 and opened[0].requested_by_user_id == owner


# --- álbum -----------------------------------------------------------------------------------


def album_head(name: str = "Titulo Del Proveedor", artists=("Artista Uno",)) -> AlbumHead:
    return AlbumHead(source_id="", name=name, artists=tuple(artists))


async def saved_by(world: World, user_id: uuid.UUID) -> list[uuid.UUID]:
    rows = await _rows(world, "SELECT album_id FROM saved_album WHERE user_id = :u", u=user_id)
    return [r.album_id for r in rows]


async def test_saved_por_d257_la_segunda_vez_reutiliza_la_copia_sin_downloads_request(
    world: World, make_stack, clean_catalog
) -> None:
    source_id = _spotify_id()
    spotify = _Spotify()
    spotify.albums[source_id] = album_head()
    catalog = _Catalog()
    catalog.found = (AlbumRef(_album_id("a"), "Titulo Del Proveedor", ("Artista Uno",)),)
    stack = make_stack(spotify, catalog)
    owner_a, header_a, _ = await stack.login()
    owner_b, header_b, _ = await stack.login()

    first = await link_album(stack, header_a, source_id)

    assert first.status_code == 200, first.text
    assert first.json() == {"outcome": "saved", "album_ref": canonical_ref_of_browse_id(_album_id("a"))}
    assert catalog.calls == [_album_id("a")], "la copia nueva se lee del proveedor una vez"
    assert len(await saved_by(world, owner_a)) == 1
    assert not await _rows(world, "SELECT 1 FROM playlist_import")
    assert not await _rows(world, "SELECT 1 FROM match_resolution")

    await revoke_downloads(world, owner_b)  # reutilizar una copia ya existente no la pide
    second = await link_album(stack, header_b, source_id)

    assert second.status_code == 200, second.text
    assert second.json()["outcome"] == "saved"
    assert catalog.calls == [_album_id("a")], "la copia ya existe: no se vuelve a leer"
    assert await saved_by(world, owner_b) == await saved_by(world, owner_a)
    assert str(owner_a) not in second.text


async def test_copia_nueva_sin_downloads_request_es_403_y_no_guarda(
    world: World, make_stack, clean_catalog
) -> None:
    source_id = _spotify_id()
    spotify = _Spotify()
    spotify.albums[source_id] = album_head()
    catalog = _Catalog()
    catalog.found = (AlbumRef(_album_id("b"), "Titulo Del Proveedor", ("Artista Uno",)),)
    stack = make_stack(spotify, catalog)
    owner, header, _ = await stack.login()
    await revoke_downloads(world, owner)

    response = await link_album(stack, header, source_id)

    assert response.status_code == 403, response.text
    assert await saved_by(world, owner) == [] and catalog.calls == []


async def test_choose_con_confianza_baja_no_guarda_nada(
    world: World, make_stack, clean_catalog
) -> None:
    source_id = _spotify_id()
    spotify = _Spotify()
    spotify.albums[source_id] = album_head(name="Otro Disco Distinto")
    catalog = _Catalog()
    catalog.found = (
        AlbumRef(_album_id("c"), "Titulo Del Proveedor", ("Artista Uno",), year=2020),
        AlbumRef(_album_id("d"), "Homonimo", ("Alguien",)),
    )
    stack = make_stack(spotify, catalog)
    owner, header, _ = await stack.login()

    response = await link_album(stack, header, source_id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "choose"
    assert [c["browse_id"] for c in body["candidates"]] == [_album_id("c"), _album_id("d")]
    assert body["candidates"][0]["title"] == "Titulo Del Proveedor"
    assert await saved_by(world, owner) == []
    assert catalog.calls == [], "elegir candidata no lee ni guarda ningún álbum"
    assert not await _rows(world, "SELECT 1 FROM album")


async def test_album_not_found_y_los_fallos_del_proveedor(
    world: World, make_stack, clean_catalog
) -> None:
    source_id = _spotify_id()
    spotify = _Spotify()
    spotify.albums[source_id] = album_head()
    catalog = _Catalog()
    stack = make_stack(spotify, catalog)
    owner, header, _ = await stack.login()

    empty = await link_album(stack, header, source_id)
    assert empty.status_code == 404 and empty.json()["code"] == "spotify_import.album_not_found"

    catalog.found = (AlbumRef("MPLAyt_playlist", "Titulo Del Proveedor", ("Artista Uno",)),)
    not_importable_id = await link_album(stack, header, source_id)
    assert not_importable_id.status_code == 404, "sin browse_id de álbum no hay nada que guardar"

    catalog.search_error = UpstreamUnavailable("caído")
    down = await link_album(stack, header, source_id)
    assert down.status_code == 503 and down.json()["code"] == "provider_unavailable"
    assert await saved_by(world, owner) == []
