"""Conversion de arranque de los guardados heredados (D-257 S6/T4) contra `melora_ci`.

Se construye `SavedAlbumConversion` con el motor de `melora_app` (los permisos de columna
cuentan), el `ExternalSearchService` real sobre un proveedor falso y el presupuesto real.
Las filas heredadas se siembran como propietario.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.interfaces.http.album_refresh import AlbumRefreshBudget
from melora.interfaces.http.external_search import ExternalSearchService
from melora.library.saved_album_conversion import SavedAlbumConversion
from melora.platform.config import Settings
from melora.providers.errors import UpstreamUnavailable
from tests.integration.test_album_refresh_t3a import _MutableProvider
from tests.integration.test_external_albums_t5 import (
    _album_id,
    _app,
    _detail,
    _migrated,  # noqa: F401 - fixture autouse de migraciones y limpieza
    _owner,
    _put,
    _session,
)
from tests.integration.test_external_artists_t4 import _call

_LIBRARY_ALBUMS = "/api/v1/me/library/albums"
_EXTERNAL = "/api/v1/me/library/external-albums"
_CREATED = {"a": "catalog.album_import.created"}


def _past(days: int) -> datetime:
    return (datetime.now(UTC) - timedelta(days=days)).replace(microsecond=0)


class _World:
    def __init__(self, settings: Settings, provider: _MutableProvider, engine, max_attempts: int):
        self.settings = settings
        self.provider = provider
        self.engine = engine
        self.conversion = SavedAlbumConversion(
            engine,
            ExternalSearchService(provider),
            None,  # type: ignore[arg-type]  # las lecturas de prueba no llevan imagenes
            AlbumRefreshBudget(max_attempts, time.monotonic),
        )

    async def seed(self, user_id, letter: str, saved_at: datetime, artwork_id=None) -> None:
        await _owner(
            self.settings,
            "INSERT INTO saved_external_album (id, user_id, provider, browse_id, title, "
            "artist_name, artwork_id, saved_at) VALUES (gen_random_uuid(), :u, 'youtube_music', "
            ":b, 'Heredado', 'Viejo', :art, :s)",
            {"u": user_id, "b": _album_id(letter), "art": artwork_id, "s": saved_at},
        )
        self.provider._albums.setdefault(_album_id(letter), _detail(_album_id(letter)))

    async def count(self, table: str) -> int:
        return (await _owner(self.settings, f"SELECT count(*) FROM {table}"))[0][0]

    async def saved_at(self, user_id) -> list[datetime]:
        rows = await _owner(
            self.settings,
            "SELECT saved_at FROM saved_album WHERE user_id = :u ORDER BY saved_at",
            {"u": user_id},
        )
        return [r[0] for r in rows]


@pytest.fixture
async def world(test_db_env: Settings):
    provider = _MutableProvider()
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    yield _World(test_db_env, provider, engine, 100)
    await engine.dispose()


async def _artwork(settings: Settings) -> uuid.UUID:
    artwork_id = uuid.uuid4()
    await _owner(
        settings,
        "INSERT INTO artwork (id, kind, state, content_hash) "
        "VALUES (:id, 'cover', 'available', :h)",
        {"id": artwork_id, "h": uuid.uuid4().hex * 2},
    )
    return artwork_id


async def _users(world: _World):
    app = _app(world.provider)
    user_a, headers_a = await _session(world.settings, app)
    user_b, headers_b = await _session(world.settings, app)
    return app, user_a, headers_a, user_b, headers_b


# --- 1. Camino feliz, dos usuarios, dos filas ---------------------------------------


async def test_dos_usuarios_dos_filas_se_convierten_con_su_fecha_y_auditoria_del_sistema(
    world: _World,
) -> None:
    _, user_a, _, user_b, _ = await _users(world)
    date_a, date_b = _past(30), _past(10)
    await world.seed(user_a, "a", date_a)
    await world.seed(user_b, "b", date_b)

    report = await world.conversion.run_once()

    assert (report.converted, report.skipped, report.failed) == (2, 0, 0)
    assert await world.count("album_provider_ref") == 2
    assert await world.count("saved_external_album") == 0
    assert await world.saved_at(user_a) == [date_a]
    assert await world.saved_at(user_b) == [date_b]
    rows = await _owner(
        world.settings,
        "SELECT actor_kind, actor_user_id, target_user_id FROM audit_event WHERE action = :a",
        _CREATED,
    )
    assert sorted(str(r[2]) for r in rows) == sorted([str(user_a), str(user_b)])
    assert {(r[0], r[1]) for r in rows} == {("system", None)}


# --- 2. Copia existente -----------------------------------------------------------------


async def test_copia_existente_no_llama_al_proveedor_ni_gasta_presupuesto(
    test_db_env: Settings,
) -> None:
    provider = _MutableProvider()
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    world = _World(test_db_env, provider, engine, 0)  # presupuesto 0: cualquier lectura falla
    app, _, headers_a, user_b, _ = await _users(world)
    world.provider._albums[_album_id("a")] = _detail(_album_id("a"))
    assert (await _put(app, headers_a, "a")).status_code == 200
    calls = len(provider.calls)
    date_b = _past(5)
    await world.seed(user_b, "a", date_b)

    report = await world.conversion.run_once()

    assert (report.converted, report.budget_exhausted) == (1, False)
    assert len(provider.calls) == calls
    assert await world.saved_at(user_b) == [date_b]
    assert await world.count("saved_external_album") == 0
    assert await world.count("album") == 1
    await engine.dispose()


# --- 3. Caratula -----------------------------------------------------------------------


async def test_la_caratula_heredada_rellena_la_del_album_nuevo_sin_caratula(
    world: _World,
) -> None:
    _, user_a, _, _, _ = await _users(world)
    x = await _artwork(world.settings)
    await world.seed(user_a, "a", _past(3), artwork_id=x)

    await world.conversion.run_once()

    assert (await _owner(world.settings, "SELECT artwork_id FROM album"))[0][0] == x


async def test_una_caratula_que_el_album_ya_tiene_no_se_pisa(world: _World) -> None:
    app, _, headers_a, user_b, _ = await _users(world)
    world.provider._albums[_album_id("a")] = _detail(_album_id("a"))
    assert (await _put(app, headers_a, "a")).status_code == 200
    x, y = await _artwork(world.settings), await _artwork(world.settings)
    await _owner(world.settings, "UPDATE album SET artwork_id = :y", {"y": y})
    await world.seed(user_b, "a", _past(2), artwork_id=x)

    await world.conversion.run_once()

    assert (await _owner(world.settings, "SELECT artwork_id FROM album"))[0][0] == y
    assert await world.count("saved_external_album") == 0


# --- 4. Proveedor caido -------------------------------------------------------------------


async def test_proveedor_caido_deja_la_fila_intacta_y_las_demas_se_convierten(
    world: _World,
) -> None:
    _, user_a, _, user_b, _ = await _users(world)
    await world.seed(user_a, "a", _past(9))
    await world.seed(user_b, "b", _past(8))
    original = world.provider.get_album

    async def fail_for_a(browse_id: str):
        if browse_id == _album_id("a"):
            world.provider.calls.append(browse_id)
            raise UpstreamUnavailable("caido")
        return await original(browse_id)

    world.provider.get_album = fail_for_a  # type: ignore[method-assign]

    report = await world.conversion.run_once()

    assert (report.converted, report.skipped, report.failed) == (1, 1, 0)
    legacy = await _owner(world.settings, "SELECT browse_id FROM saved_external_album")
    assert [r[0] for r in legacy] == [_album_id("a")]
    assert await world.saved_at(user_a) == []
    assert len(await world.saved_at(user_b)) == 1
    assert await world.count("album") == 1


# --- 5. Idempotencia ---------------------------------------------------------------------


async def test_segunda_pasada_no_hace_nada(world: _World) -> None:
    _, user_a, _, user_b, _ = await _users(world)
    await world.seed(user_a, "a", _past(9))
    await world.seed(user_b, "b", _past(8))
    await world.conversion.run_once()
    calls = len(world.provider.calls)
    tables = ("album", "saved_album", "audit_event")
    counts = {t: await world.count(t) for t in tables}

    report = await world.conversion.run_once()

    assert (report.converted, report.skipped, report.failed) == (0, 0, 0)
    assert len(world.provider.calls) == calls
    assert {t: await world.count(t) for t in tables} == counts


# --- 6. NOT_FOUND ----------------------------------------------------------------------------


async def test_not_found_crea_copia_minima_con_artista_nuevo_sin_pistas(world: _World) -> None:
    _, user_a, _, _, _ = await _users(world)
    date_a = _past(20)
    await world.seed(user_a, "a", date_a)
    world.provider.missing.add(_album_id("a"))
    await _owner(
        world.settings,
        "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
        "VALUES (gen_random_uuid(), 'Viejo', 'viejo', 1, now())",
    )
    (existing,) = await _owner(world.settings, "SELECT id FROM artist WHERE name = 'Viejo'")

    report = await world.conversion.run_once()

    assert (report.converted, report.failed) == (1, 0)
    assert await world.count("album") == 1
    assert await world.count("album_track") == 0
    ref = await _owner(world.settings, "SELECT fetched_at FROM album_provider_ref")
    assert [r[0] for r in ref] == [None]
    assert await world.count("artist") == 2
    primary = await _owner(world.settings, "SELECT primary_artist_id FROM album")
    assert primary[0][0] != existing[0]
    assert await world.count("saved_external_album") == 0
    assert await world.saved_at(user_a) == [date_a]


# --- 7. Presupuesto -----------------------------------------------------------------------------


async def test_presupuesto_de_un_intento_convierte_una_fila_y_deja_la_otra(
    test_db_env: Settings,
) -> None:
    provider = _MutableProvider()
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    world = _World(test_db_env, provider, engine, 1)
    _, user_a, _, user_b, _ = await _users(world)
    await world.seed(user_a, "a", _past(9))
    await world.seed(user_b, "b", _past(8))

    report = await world.conversion.run_once()

    assert (report.converted, report.budget_exhausted) == (1, True)
    legacy = await _owner(test_db_env, "SELECT browse_id FROM saved_external_album")
    assert [r[0] for r in legacy] == [_album_id("b")]  # la mas antigua va primero
    assert len(provider.calls) == 1
    await engine.dispose()


# --- 8. La aplicacion lo ve ----------------------------------------------------------------------


async def test_tras_convertir_la_biblioteca_lista_el_album_y_la_lista_heredada_esta_vacia(
    world: _World,
) -> None:
    app, user_a, headers_a, _, _ = await _users(world)
    await world.seed(user_a, "a", _past(9))
    await world.conversion.run_once()

    albums = await _call(app, "GET", _LIBRARY_ALBUMS, headers_a)
    legacy = await _call(app, "GET", _EXTERNAL, headers_a)

    assert albums.status_code == legacy.status_code == 200
    assert [i["album"]["browse_id"] for i in albums.json()["items"]] == [_album_id("a")]
    assert legacy.json()["items"] == []
