"""F19 (M27): las filas del catálogo de las páginas externas llevan carátula.

Álbum externo, `top_tracks` del artista externo y pistas de género comparten
`_compose_rows`; antes sus filas del catálogo salían con `artwork` nulo.
"""

from __future__ import annotations

import uuid
from dataclasses import replace

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.integration.test_external_pages_route import (
    _album,
    _album_path,
    _artist_page,
    _artist_path,
    _candidate,
    _FakeProvider,
    _get,
    _insert_artist,
    _insert_track,
    _migrated,  # noqa: F401  (fixture autouse)
    _seed,
    _session,
)
from melora.providers.catalog import ImageRef
from tests.integration.test_artwork_ingest import _public_url
from tests.integration.test_genre_route import _GenreProvider, _row
from tests.integration.virtual_artwork_shape import assert_pending_virtual_artwork

_WITH_ART = "vidConArte01"
_WITHOUT_ART = "vidSinArte01"
_EXTERNAL = "vidExterno01"


async def _seed_two_catalog_tracks(settings: Settings) -> dict[str, uuid.UUID]:
    ids: dict[str, uuid.UUID] = {"cover": uuid.uuid4()}

    async def fill(connection: AsyncConnection) -> None:
        artist = await _insert_artist(connection, "Grupo Prueba")
        ids["with_art"] = await _insert_track(connection, artist, "Con", video_id=_WITH_ART)
        ids["without_art"] = await _insert_track(connection, artist, "Sin", video_id=_WITHOUT_ART)
        await connection.execute(
            text(
                "INSERT INTO artwork (id, kind, state, content_hash) "
                "VALUES (:id, 'cover', 'available', :h)"
            ),
            {"id": ids["cover"], "h": uuid.uuid4().hex * 2},
        )
        await connection.execute(
            text("UPDATE track SET artwork_id = :a WHERE id = :t"),
            {"a": ids["cover"], "t": ids["with_art"]},
        )

    await _seed(settings, fill)
    return ids


def _candidates() -> tuple:
    return (_candidate(_WITH_ART), _candidate(_WITHOUT_ART), _candidate(_EXTERNAL))


def _check_rows(rows: list[dict], ids: dict[str, uuid.UUID]) -> None:
    by_video = {row["video_id"]: row for row in rows}
    covered = by_video[_WITH_ART]["track"]["artwork"]
    assert covered["state"] == "available"
    assert covered["artwork_id"] == str(ids["cover"])
    assert covered["url"]
    assert_pending_virtual_artwork(by_video[_WITHOUT_ART]["track"]["artwork"])
    external = by_video[_EXTERNAL]
    assert "track_id" not in external
    # El álbum de este helper no trae imagen, así que no hay nada que heredar (F23 lo cubre
    # abajo con un álbum con carátula).
    assert external["artwork"] is None


async def test_album_externo_trae_caratula_en_filas_del_catalogo(test_db_env: Settings) -> None:
    ids = await _seed_two_catalog_tracks(test_db_env)
    app = create_app(catalog_provider_factory=lambda: _FakeProvider(album=_album(*_candidates())))
    _, headers = await _session(test_db_env, app)

    response = await _get(app, headers, _album_path())

    assert response.status_code == 200
    _check_rows(response.json()["tracks"], ids)


async def test_top_tracks_del_artista_externo_traen_caratula_en_filas_del_catalogo(
    test_db_env: Settings,
) -> None:
    ids = await _seed_two_catalog_tracks(test_db_env)
    app = create_app(
        catalog_provider_factory=lambda: _FakeProvider(artist=_artist_page(*_candidates()))
    )
    _, headers = await _session(test_db_env, app)

    response = await _get(app, headers, _artist_path())

    assert response.status_code == 200
    _check_rows(response.json()["top_tracks"], ids)


async def test_pistas_del_proveedor_sin_miniatura_heredan_la_del_album(
    test_db_env: Settings,
) -> None:
    """F23: la fila del proveedor sin imagen propia toma la del álbum; con imagen, la suya."""
    ids = await _seed_two_catalog_tracks(test_db_env)
    cover = ImageRef(_public_url("album-heredada"), 544, 544)
    own = ImageRef(_public_url("pista-propia"), 544, 544)
    inheriting = replace(_candidate(_EXTERNAL), images=())
    with_own = replace(_candidate("vidPropia001"), images=(own,))
    album = replace(_album(_candidate(_WITH_ART), inheriting, with_own), images=(cover,))
    app = create_app(catalog_provider_factory=lambda: _FakeProvider(album=album))
    _, headers = await _session(test_db_env, app)

    response = await _get(app, headers, _album_path())

    assert response.status_code == 200
    body = response.json()
    album_artwork = body["album"]["artwork"]
    by_video = {row["video_id"]: row for row in body["tracks"]}
    inherited = by_video[_EXTERNAL]["artwork"]
    assert inherited["artwork_id"] == album_artwork["artwork_id"]
    assert inherited["inherited"] == "album"
    assert by_video["vidPropia001"]["artwork"]["artwork_id"] != album_artwork["artwork_id"]
    assert by_video["vidPropia001"]["artwork"]["inherited"] != "album"
    catalog_art = by_video[_WITH_ART]["track"]["artwork"]
    assert catalog_art["artwork_id"] == str(ids["cover"])


@pytest.mark.parametrize("genre", ["rock"])
async def test_pistas_de_genero_traen_caratula_en_filas_del_catalogo(
    test_db_env: Settings, genre: str
) -> None:
    ids = await _seed_two_catalog_tracks(test_db_env)
    provider = _GenreProvider((_row(_WITH_ART), _row(_WITHOUT_ART), _row(_EXTERNAL)))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _get(app, headers, f"/api/v1/genres/{genre}")

    assert response.status_code == 200
    _check_rows(response.json()["tracks"], ids)


async def test_pistas_del_proveedor_en_genero_traen_caratula_o_nulo(
    test_db_env: Settings,
) -> None:
    """F22: las filas del proveedor del género registran su imagen; sin imagen, `null`."""
    ids = await _seed_two_catalog_tracks(test_db_env)
    with_thumb = replace(
        _row(_EXTERNAL), images=(ImageRef(_public_url("genero-externa"), 544, 544),)
    )
    provider = _GenreProvider((_row(_WITH_ART), with_thumb, _row("vidSinImagen")))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    response = await _get(app, headers, "/api/v1/genres/rock")

    assert response.status_code == 200
    by_video = {row["video_id"]: row for row in response.json()["tracks"]}
    assert by_video[_WITH_ART]["track"]["artwork"]["artwork_id"] == str(ids["cover"])
    external = by_video[_EXTERNAL]["artwork"]
    assert external is not None
    assert external["state"] in {"pending", "available"}
    assert external["artwork_id"]
    assert by_video["vidSinImagen"]["artwork"] is None
