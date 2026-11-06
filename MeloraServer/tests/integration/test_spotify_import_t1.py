"""M20 T1 (spec `m20-spotify-import.md` §5): crear, leer y editar una importación, por HTTP real.

Extremo a extremo contra `melora_ci`: las rutas `/me/spotify-imports`, `/me/playlists` y
`/resolutions/{id}/choice` de una `create_app` real. Sólo se sustituyen los bordes de red:
Spotify (un doble de `SpotifyImportProvider`) y la búsqueda de YouTube Music (los dobles de
`melora.matching.service` que usan los humos de S5). El runner está desactivado en integración
(`conftest.py`), así que cada prueba acciona `run_turn` a mano.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import text

from melora.data.engine import create_app_engine
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http import app as app_module
from melora.interfaces.http.app import create_app
from melora.library.playlist_import_runner import (
    PlaylistImportRunner,
    PlaylistImportRunnerSettings,
)
from melora.matching.models import Resolution, ResolutionState
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING
from melora.providers.playlist_import import (
    ImportErrorCode,
    PlaylistImportError,
)
from tests.integration.test_history_routes import World
from tests.integration.test_playlist_import_choice_smoke import _Doubles, doubles  # noqa: F401
from tests.integration.test_playlist_import_runner_smoke import _candidate, _rows, _SongProvider
from tests.integration.test_spotify_import_creation_smoke import (
    _Provider,
    _result,
    _spotify_id,
    _track,
)

PASSWORD = "correcaminos-azul-42"
IMPORTS = "/api/v1/me/spotify-imports"
PLAYLISTS = "/api/v1/me/playlists"
PREFIX = "t20"
VIDEO_ID = "elegidoAAAA"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def world(test_db_env: Settings):
    seeded = World(test_db_env)
    yield seeded
    async with seeded.engine.begin() as connection:
        params = {"u": seeded.user_ids}
        refs = f"(SELECT id FROM match_resolution WHERE source_reference LIKE 'spotify:track:{PREFIX}%')"
        for sql in (
            "DELETE FROM bulk_download_item WHERE bulk_id IN "
            "(SELECT id FROM bulk_download_request WHERE user_id = ANY(:u))",
            "DELETE FROM playlist_import WHERE user_id = ANY(:u)",
            "DELETE FROM bulk_download_request WHERE user_id = ANY(:u)",
            "DELETE FROM playlist_item WHERE playlist_id IN "
            "(SELECT id FROM playlist WHERE user_id = ANY(:u))",
            "DELETE FROM playlist WHERE user_id = ANY(:u)",
            f"DELETE FROM match_candidate WHERE resolution_id IN {refs}",
            f"DELETE FROM match_resolution WHERE source_reference LIKE 'spotify:track:{PREFIX}%'",
        ):
            await connection.execute(text(sql), params if ":u" in sql else {})
    await seeded.cleanup()


def source() -> str:
    return PREFIX + uuid.uuid4().hex[:19]


def open_pick_outcome(video_id: str = VIDEO_ID) -> Resolution:
    return Resolution(state=ResolutionState.NEEDS_CHOICE, alternatives=(_candidate(video_id),))


class Stack:
    """La aplicación real, su cliente y los motores de la prueba."""

    def __init__(self, app, client: httpx.AsyncClient, settings: Settings, world: World) -> None:
        self.app = app
        self.client = client
        self.settings = settings
        self.world = world

    async def login(self) -> tuple[uuid.UUID, dict[str, str], str]:
        name = f"{PREFIX}-{uuid.uuid4().hex[:10]}"
        user_id = await create_user(
            self.settings,
            NewUser(username=name, email=f"{name}@example.test", password=PASSWORD, role=Role.LISTENER),
            TEST_KEYRING,
        )
        self.world.user_ids.append(user_id)
        response = await self.client.post(
            "/api/v1/auth/login",
            json={"username": name, "password": PASSWORD, "remember_device": False},
        )
        assert response.status_code == 200, response.text
        return user_id, {"Authorization": f"Bearer {response.json()['access_token']}"}, name

    def runner(self, *, cap: int = 100, install: bool = True) -> PlaylistImportRunner:
        """Un runner nuevo (= un arranque nuevo del proceso) sobre el mismo servicio y resolvedor."""
        runner = PlaylistImportRunner(
            engine=create_app_engine(self.settings),
            imports=self.app.state.playlist_import_service,
            resolution=self.app.state.resolution_service,
            settings=replace(PlaylistImportRunnerSettings(), resolve_min_interval_seconds=0),
            clock=lambda: datetime.now(UTC),
            search_result_daily_cap=cap,
        )
        if install:
            self.app.state.playlist_import_runner = runner
        return runner

    async def primed_runner(self, *, cap: int = 100):
        """Un runner que ya gastó su turno de «interrumpir readings viejas» (el del arranque)."""
        runner = self.runner(cap=cap)
        await runner.run_turn()
        return runner

    async def post_import(self, header, source_id: str, *, download: bool = False, duplicate: bool = False):
        return await self.client.post(
            IMPORTS,
            json={"url": f"spotify:playlist:{source_id}", "download": download, "allow_duplicate": duplicate},
            headers=header,
        )

    async def get_import(self, header, import_id) -> httpx.Response:
        return await self.client.get(f"{IMPORTS}/{import_id}", headers=header)

    async def detail(self, header, playlist_id) -> httpx.Response:
        return await self.client.get(f"{PLAYLISTS}/{playlist_id}", headers=header)

    async def choose(self, header, resolution_id, video_id: str = VIDEO_ID) -> httpx.Response:
        return await self.client.post(
            f"/api/v1/resolutions/{resolution_id}/choice", json={"video_id": video_id}, headers=header
        )


@pytest.fixture
async def make_stack(test_db_env: Settings, world: World, monkeypatch: pytest.MonkeyPatch):
    clients: list[httpx.AsyncClient] = []
    monkeypatch.setenv("MELORA_SPOTIFY_IMPORT_RESOLVE_MIN_INTERVAL_SECONDS", "0")

    def build(provider) -> Stack:
        monkeypatch.setattr(app_module, "SpotifyImportProvider", lambda: provider)
        app = create_app(catalog_provider_factory=lambda: _SongProvider())
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        clients.append(client)
        return Stack(app, client, test_db_env, world)

    yield build
    for client in clients:
        await client.aclose()


def provider_for(playlist_id: str, sources: list[str]) -> _Provider:
    return _Provider(_result(playlist_id, tuple(_track(n, s) for n, s in enumerate(sources))))


async def resolutions_by_position(world: World, playlist_id) -> list[uuid.UUID]:
    rows = await _rows(
        world,
        "SELECT resolution_id FROM playlist_item WHERE playlist_id = :p ORDER BY position",
        p=playlist_id,
    )
    return [row.resolution_id for row in rows]


async def seed_mapping(world: World, owner: uuid.UUID, source_id: str, track: uuid.UUID) -> uuid.UUID:
    mapped = uuid.uuid4()
    async with world.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO match_resolution (id, track_id, target_title, target_artists, "
                "source_reference, request_kind, requested_by_user_id, state) "
                "VALUES (:id, :t, 'x', '[]'::jsonb, :ref, 'import', :u, 'resolved_auto')"
            ),
            {"id": mapped, "t": track, "ref": f"spotify:track:{source_id}", "u": owner},
        )
    return mapped


# --- crear -----------------------------------------------------------------------------------


async def test_crear_deja_reading_lee_en_orden_y_reutiliza_el_mapeo_ajeno_sin_exponerlo(
    world: World, make_stack, doubles: _Doubles
) -> None:
    track = await world.track()
    known, fresh = source(), source()
    playlist_source = _spotify_id()
    stack = make_stack(provider_for(playlist_source, [known, fresh, known]))
    owner_a, header_a, name_a = await stack.login()
    owner_b, header_b, _ = await stack.login()
    mapped = await seed_mapping(world, owner_a, known, track)
    doubles.outcome = open_pick_outcome()
    runner = await stack.primed_runner()

    created = await stack.post_import(header_b, playlist_source)
    assert created.status_code == 202, created.text
    body = created.json()
    assert body["state"] == "reading" and body["playlist_id"] is None
    assert body["counts"]["total"] is None
    assert created.headers["Location"] == f"{IMPORTS}/{body['id']}"
    refused = await stack.post_import(header_b, playlist_source, duplicate=True)
    assert refused.status_code == 429 and "Retry-After" in refused.headers

    turn = await runner.run_turn()
    assert turn.read == 1

    shown = (await stack.get_import(header_b, body["id"])).json()
    assert shown["playlist_id"] is not None
    assert shown["counts"]["total"] == 5 and shown["counts"]["skipped_local"] == 1
    assert shown["counts"]["matched"] == 2 and shown["counts"]["needs_pick"] == 1
    detail = await stack.detail(header_b, shown["playlist_id"])
    assert detail.status_code == 200, detail.text
    assert [item["row"]["position"] for item in detail.json()["items"]] == [1, 3]
    assert [item["row"]["track"]["id"] for item in detail.json()["items"]] == [str(track), str(track)]
    assert [(u["position"], u["status"]) for u in detail.json()["unresolved_items"]] == [(2, "needs_pick")]
    own = await _rows(
        world,
        "SELECT r.id, r.requested_by_user_id FROM playlist_item i JOIN match_resolution r "
        "ON r.id = i.resolution_id WHERE i.playlist_id = :p AND i.position = 0",
        p=shown["playlist_id"],
    )
    assert own[0].id == mapped, "el mapeo del otro usuario se reutiliza"
    # ...pero nada de lo que ve B sabe de A: ni su id ni su nombre.
    for text_seen in (created.text, detail.text, str(shown)):
        assert str(owner_a) not in text_seen and name_a not in text_seen
    assert (await stack.get_import(header_a, body["id"])).status_code == 404


async def test_lectura_fallida_no_deja_playlist_ni_expedientes(
    world: World, make_stack, doubles: _Doubles
) -> None:
    stack = make_stack(_Provider(None, error=ImportErrorCode.INCOMPLETE_RESULT))
    owner, header, _ = await stack.login()
    runner = await stack.primed_runner()
    created = (await stack.post_import(header, _spotify_id())).json()

    await runner.run_turn()

    shown = (await stack.get_import(header, created["id"])).json()
    assert shown["state"] == "failed" and shown["failure_class"] == "incomplete"
    assert shown["playlist_id"] is None
    listed = (await stack.client.get(PLAYLISTS, headers=header)).json()["items"]
    assert listed == []
    assert not await _rows(world, "SELECT 1 FROM playlist WHERE user_id = :u", u=owner)
    assert not await _rows(
        world, "SELECT 1 FROM match_resolution WHERE requested_by_user_id = :u", u=owner
    )


# --- editar ----------------------------------------------------------------------------------


async def test_resolver_no_sube_la_revision_y_quitar_una_fila_no_resuelta_si(
    world: World, make_stack, doubles: _Doubles
) -> None:
    sources = [source(), source(), source()]
    playlist_source = _spotify_id()
    stack = make_stack(provider_for(playlist_source, sources))
    _owner, header, _ = await stack.login()
    doubles.outcome = open_pick_outcome()
    runner = await stack.primed_runner()
    created = (await stack.post_import(header, playlist_source)).json()
    await runner.run_turn()
    playlist_id = (await stack.get_import(header, created["id"])).json()["playlist_id"]
    before = await stack.detail(header, playlist_id)
    revision = before.json()["playlist"]["revision"]
    assert before.headers["ETag"] == f'"{revision}"'
    assert len(before.json()["unresolved_items"]) == 3

    # Resolver una fila a mano rellena la casilla en el sitio...
    doubles.track_id = await world.track()
    first = (await resolutions_by_position(world, playlist_id))[0]
    chosen = await stack.choose(header, first)
    assert chosen.status_code == 200, chosen.text
    after = await stack.detail(header, playlist_id)
    assert after.json()["playlist"]["revision"] == revision, "rellenar no sube `revision`"
    assert [item["row"]["position"] for item in after.json()["items"]] == [1]
    assert len(after.json()["unresolved_items"]) == 2

    # ...así que un `move` con el `If-Match` anterior a la resolución sigue valiendo.
    resolved_item = after.json()["items"][0]["item_id"]
    moved = await stack.client.post(
        f"{PLAYLISTS}/{playlist_id}/items/{resolved_item}/move",
        json={"to_index": 2},
        headers={**header, "If-Match": f'"{revision}"'},
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["revision"] == revision + 1

    # Quitar una fila no resuelta sí cuenta como edición.
    victim = after.json()["unresolved_items"][0]["item_id"]
    stale = await stack.client.delete(
        f"{PLAYLISTS}/{playlist_id}/items/{victim}", headers={**header, "If-Match": f'"{revision}"'}
    )
    assert stale.status_code in (409, 412), stale.text
    deleted = await stack.client.delete(
        f"{PLAYLISTS}/{playlist_id}/items/{victim}",
        headers={**header, "If-Match": f'"{revision + 1}"'},
    )
    assert deleted.status_code == 204, deleted.text
    final = await stack.detail(header, playlist_id)
    assert final.json()["playlist"]["revision"] == revision + 2
    assert len(final.json()["unresolved_items"]) == 1


async def test_expediente_abierto_propio_y_unico_por_cancion_y_usuario(
    world: World, make_stack, doubles: _Doubles
) -> None:
    song = source()
    playlist_source = _spotify_id()
    stack = make_stack(provider_for(playlist_source, [song]))
    owner_a, header_a, _ = await stack.login()
    owner_b, header_b, _ = await stack.login()
    doubles.outcome = open_pick_outcome()
    runner = await stack.primed_runner()
    playlists = {}
    for label, header in (("a1", header_a), ("a2", header_a), ("b", header_b)):
        created = (await stack.post_import(header, playlist_source, duplicate=True)).json()
        await runner.run_turn()
        playlists[label] = (await stack.get_import(header, created["id"])).json()["playlist_id"]

    a1 = await resolutions_by_position(world, playlists["a1"])
    a2 = await resolutions_by_position(world, playlists["a2"])
    b = await resolutions_by_position(world, playlists["b"])
    assert a1 == a2, "dos importaciones del mismo usuario comparten un único expediente abierto"
    assert b != a1, "otro usuario tiene el suyo"
    owners = await _rows(
        world,
        "SELECT id, requested_by_user_id FROM match_resolution WHERE id = ANY(:ids)",
        ids=[a1[0], b[0]],
    )
    assert {row.id: row.requested_by_user_id for row in owners} == {a1[0]: owner_a, b[0]: owner_b}


# --- aislamiento -----------------------------------------------------------------------------


async def test_las_activas_y_el_detalle_son_de_cada_usuario(world: World, make_stack) -> None:
    playlist_source = _spotify_id()
    stack = make_stack(provider_for(playlist_source, [source()]))
    _a, header_a, _ = await stack.login()
    _b, header_b, _ = await stack.login()
    import_a = (await stack.post_import(header_a, playlist_source)).json()["id"]
    import_b = (await stack.post_import(header_b, playlist_source)).json()["id"]

    active_a = (await stack.client.get(f"{IMPORTS}?active=true", headers=header_a)).json()["items"]
    active_b = (await stack.client.get(f"{IMPORTS}?active=true", headers=header_b)).json()["items"]

    assert [item["id"] for item in active_a] == [import_a]
    assert [item["id"] for item in active_b] == [import_b]
    crossed = await stack.get_import(header_a, import_b)
    assert crossed.status_code == 404 and crossed.json()["code"] == "spotify_import.not_found"


# --- huecos que dejó S4 ----------------------------------------------------------------------


async def test_limite_de_playlists_alcanzado_durante_la_lectura_es_failed_interrupted(
    world: World, make_stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MELORA_PLAYLISTS_PER_USER_MAX", "1")
    playlist_source = _spotify_id()
    stack = make_stack(provider_for(playlist_source, [source()]))
    owner, header, _ = await stack.login()
    runner = await stack.primed_runner()
    created = await stack.post_import(header, playlist_source)
    assert created.status_code == 202, created.text
    # Mientras el trabajo espera en `reading`, el usuario llena su cupo por otro camino.
    manual = await stack.client.post(PLAYLISTS, json={"name": "Manual"}, headers=header)
    assert manual.status_code == 201, manual.text

    await runner.run_turn()

    shown = (await stack.get_import(header, created.json()["id"])).json()
    assert (shown["state"], shown["failure_class"]) == ("failed", "interrupted")
    assert shown["playlist_id"] is None
    rows = await _rows(world, "SELECT name FROM playlist WHERE user_id = :u", u=owner)
    assert [row.name for row in rows] == ["Manual"]


async def test_si_el_trabajo_deja_de_estar_en_reading_durante_la_lectura_no_se_crea_nada(
    world: World, make_stack
) -> None:
    playlist_source = _spotify_id()
    inner = provider_for(playlist_source, [source()])
    stack_box: dict[str, object] = {}

    class _RacyProvider:
        async def read_playlist_head(self, source_id):  # pragma: no cover
            raise AssertionError

        async def read_playlist(self, source_id):
            # Otro camino (p. ej. el arranque de otro proceso) cierra el trabajo a mitad de lectura.
            async with world.engine.begin() as connection:
                await connection.execute(
                    text(
                        "UPDATE playlist_import SET state = 'failed', failure_class = 'interrupted', "
                        "finished_at = now() WHERE user_id = :u"
                    ),
                    {"u": stack_box["owner"]},
                )
            return await inner.read_playlist(source_id)

    stack = make_stack(_RacyProvider())
    owner, header, _ = await stack.login()
    stack_box["owner"] = owner
    runner = await stack.primed_runner()
    created = (await stack.post_import(header, playlist_source)).json()

    turn = await runner.run_turn()

    assert turn.errors == 0
    shown = (await stack.get_import(header, created["id"])).json()
    assert (shown["state"], shown["failure_class"], shown["playlist_id"]) == ("failed", "interrupted", None)
    assert not await _rows(world, "SELECT 1 FROM playlist WHERE user_id = :u", u=owner)
