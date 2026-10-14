"""`interfaces/http/external_search.py`: degradación, límite por usuario y `type` (M7 S13)."""

from __future__ import annotations

import logging
import uuid

import pytest

from melora.interfaces.http.external_search import (
    ExternalSearchService,
    ExternalSearchSettings,
    ExternalStatus,
    SearchType,
)
from melora.platform.config import load_external_search_settings
from melora.providers.catalog import AlbumRef, CandidateTrack, ExternalArtistRef
from melora.providers.errors import RateLimited, UpstreamChanged, UpstreamUnavailable

_USER = uuid.uuid4()
_OTHER_USER = uuid.uuid4()
_SECRET_QUERY = "consulta-privada-xyz"
_ATV = "MUSIC_VIDEO_TYPE_ATV"


class _Result:
    def all(self) -> list[object]:
        return []


class _Connection:
    async def execute(self, _statement: object, _params: dict[str, object]) -> _Result:
        return _Result()


class _Provider:
    """Doble sin red: cuenta llamadas y falla con lo que se le diga."""

    def __init__(self, *, tracks=None, artists=None, albums=None, errors=None) -> None:  # type: ignore[no-untyped-def]
        self.tracks = tracks if tracks is not None else (CandidateTrack("aaaaaaaaaaa", "t", video_type=_ATV),)
        self.artists = artists if artists is not None else (ExternalArtistRef("UC1", "Artista"),)
        self.albums = albums if albums is not None else (AlbumRef("MPREb_1", "Álbum", ("A",), 1980),)
        self.errors: dict[str, Exception] = errors or {}
        self.calls: list[str] = []

    async def _answer(self, name: str, value: object) -> object:
        self.calls.append(name)
        if name in self.errors:
            raise self.errors[name]
        return value

    async def search_tracks(self, query: str, *, limit: int, kind: object = None):  # type: ignore[no-untyped-def]
        return await self._answer("tracks", self.tracks)

    async def search_artists(self, query: str, *, limit: int):  # type: ignore[no-untyped-def]
        return await self._answer("artists", self.artists)

    async def search_albums(self, query: str, *, limit: int):  # type: ignore[no-untyped-def]
        return await self._answer("albums", self.albums)


def _service(provider: _Provider, limit: int = 60) -> ExternalSearchService:
    return ExternalSearchService(provider, ExternalSearchSettings(rate_limit_per_minute=limit))  # type: ignore[arg-type]


async def _search(service: ExternalSearchService, user=_USER, search_type=SearchType.ALL):  # type: ignore[no-untyped-def]
    fetched = await service.fetch(user_id=user, query=_SECRET_QUERY, search_type=search_type)
    return await service.cross(
        _Connection(),  # type: ignore[arg-type]
        user_id=user,
        fetched=fetched,
    )


async def test_type_all_devuelve_los_tres_bloques_con_status_ok() -> None:
    provider = _Provider()

    result = await _search(_service(provider))

    assert result.status is ExternalStatus.OK
    assert [t.video_id for t in result.tracks] == ["aaaaaaaaaaa"]
    assert result.artists == (ExternalArtistRef("UC1", "Artista"),)
    assert result.albums == (AlbumRef("MPREb_1", "Álbum", ("A",), 1980),)
    assert sorted(provider.calls) == ["albums", "artists", "tracks"]


@pytest.mark.parametrize(
    ("search_type", "expected_call"),
    [
        (SearchType.SONGS, "tracks"),
        (SearchType.ARTISTS, "artists"),
        (SearchType.ALBUMS, "albums"),
    ],
)
async def test_type_acota_las_llamadas_al_proveedor(
    search_type: SearchType, expected_call: str
) -> None:
    provider = _Provider()

    result = await _search(_service(provider), search_type=search_type)

    assert provider.calls == [expected_call]
    assert result.status is ExternalStatus.OK
    assert bool(result.tracks) is (expected_call == "tracks")
    assert bool(result.artists) is (expected_call == "artists")
    assert bool(result.albums) is (expected_call == "albums")


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (UpstreamChanged("forma rota"), ExternalStatus.UNAVAILABLE),
        (UpstreamUnavailable("caído"), ExternalStatus.UNAVAILABLE),
        (RateLimited("limitando"), ExternalStatus.RATE_LIMITED),
    ],
)
@pytest.mark.parametrize("failing", ["tracks", "artists", "albums"])
async def test_un_fallo_del_proveedor_no_sale_como_excepcion_ni_se_reintenta(
    error: Exception, status: ExternalStatus, failing: str
) -> None:
    provider = _Provider(errors={failing: error})

    result = await _search(_service(provider))

    assert result.status is status
    assert result.tracks == () and result.artists == () and result.albums == ()
    assert provider.calls.count(failing) == 1


async def test_fallo_parcial_vacia_los_bloques_y_gana_unavailable_sobre_rate_limited() -> None:
    provider = _Provider(errors={"artists": RateLimited("x"), "albums": UpstreamChanged("y")})

    result = await _search(_service(provider))

    assert result.status is ExternalStatus.UNAVAILABLE
    assert result.tracks == ()


async def test_limite_lleno_da_rate_limited_sin_llamar_al_proveedor() -> None:
    provider = _Provider()
    service = _service(provider, limit=2)

    await _search(service)
    await _search(service)
    provider.calls.clear()
    third = await _search(service)

    assert third.status is ExternalStatus.RATE_LIMITED
    assert third.tracks == () and third.artists == () and third.albums == ()
    assert provider.calls == []


async def test_el_limite_es_por_usuario() -> None:
    provider = _Provider()
    service = _service(provider, limit=1)

    await _search(service, user=_USER)
    blocked = await _search(service, user=_USER)
    other = await _search(service, user=_OTHER_USER)

    assert blocked.status is ExternalStatus.RATE_LIMITED
    assert other.status is ExternalStatus.OK


async def test_vaciado_silencioso_de_pistas_deja_warning_sin_la_consulta(
    caplog: pytest.LogCaptureFixture,
) -> None:
    provider = _Provider(tracks=(CandidateTrack("aaaaaaaaaaa", "t", video_type="FUTURE_TYPE"),))

    with caplog.at_level(logging.WARNING, logger="melora.interfaces.http.external_search"):
        result = await _search(_service(provider), search_type=SearchType.SONGS)

    assert result.status is ExternalStatus.OK and result.tracks == ()
    assert len(caplog.records) == 1
    assert "1" in caplog.records[0].getMessage()
    assert _SECRET_QUERY not in caplog.text


async def test_sin_filas_del_proveedor_no_hay_warning(caplog: pytest.LogCaptureFixture) -> None:
    provider = _Provider(tracks=())

    with caplog.at_level(logging.WARNING):
        await _search(_service(provider), search_type=SearchType.SONGS)

    assert caplog.records == []


def test_los_ajustes_se_leen_del_entorno_con_defecto_60(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MELORA_EXTERNAL_SEARCH_RATE_LIMIT_PER_MINUTE", raising=False)
    assert load_external_search_settings().rate_limit_per_minute == 60

    monkeypatch.setenv("MELORA_EXTERNAL_SEARCH_RATE_LIMIT_PER_MINUTE", "7")
    assert load_external_search_settings().rate_limit_per_minute == 7


async def test_fetch_no_recibe_conexion_y_cross_con_fallo_no_la_toca() -> None:
    provider = _Provider(errors={"tracks": UpstreamUnavailable("caído")})
    service = _service(provider)

    fetched = await service.fetch(user_id=_USER, query=_SECRET_QUERY, search_type=SearchType.ALL)

    assert fetched.status is ExternalStatus.UNAVAILABLE
    assert fetched.needs_crossing is False
    result = await service.cross(object(), user_id=_USER, fetched=fetched)  # type: ignore[arg-type]
    assert result.status is ExternalStatus.UNAVAILABLE
    assert result.tracks == () and result.artists == () and result.albums == ()


async def test_cross_devuelve_las_pistas_de_catalogo_en_orden_y_sin_repetir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M7 revisión (a) M1: `split.catalog` ya no se descarta."""
    from melora.interfaces.http import external_search as module
    from melora.interfaces.http.external_track_filter import CatalogTrackMatch, SplitTracks

    first, second = uuid.uuid4(), uuid.uuid4()

    async def fake_split(connection: object, *, user_id: uuid.UUID, candidates: object) -> SplitTracks:
        return SplitTracks(
            catalog=(
                CatalogTrackMatch(first, "aaaaaaaaaaa"),
                CatalogTrackMatch(second, "bbbbbbbbbbb"),
                CatalogTrackMatch(first, "ccccccccccc"),
            ),
            external=(),
        )

    monkeypatch.setattr(module, "split_external_tracks", fake_split)

    result = await _search(_service(_Provider()))

    assert result.catalog_track_ids == (first, second)
    assert result.tracks == ()
