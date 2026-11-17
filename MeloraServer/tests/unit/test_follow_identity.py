"""`interfaces/http/follow_identity.py` (M10 S25, D-205) sin base: seguir es por identidad."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from melora.interfaces.http import follow_identity as module

_USER = uuid.uuid4()
_ARTIST = uuid.uuid4()
_OTHER_ARTIST = uuid.uuid4()
_YTM = "UC" + "a" * 22
_MBID_CHANNEL = "UC" + "b" * 22
_SOLO = "UC" + "c" * 22
_EARLY = datetime(2026, 1, 1, tzinfo=UTC)
_LATE = datetime(2026, 6, 1, tzinfo=UTC)


class _World:
    """Estado falso de las dos relaciones y de la identidad."""

    def __init__(self) -> None:
        self.identities: dict[str, uuid.UUID] = {}
        self.channels: dict[uuid.UUID, list[str]] = {}
        self.external: dict[str, datetime] = {}
        self.catalog: dict[uuid.UUID, datetime] = {}
        self.calls: list[str] = []
        self.locked: list[uuid.UUID] = []
        self.merged_into: dict[uuid.UUID, uuid.UUID] = {}

    async def lock(self, connection, artist_id):  # type: ignore[no-untyped-def]
        self.calls.append("lock")
        self.locked.append(artist_id)
        return self.merged_into.get(artist_id, artist_id)

    async def resolve(self, connection, browse_ids):  # type: ignore[no-untyped-def]
        return {b: self.identities[b] for b in browse_ids if b in self.identities}

    async def channels_of(self, connection, artist_id):  # type: ignore[no-untyped-def]
        return list(self.channels.get(artist_id, []))

    async def list_ids(self, connection, user_id):  # type: ignore[no-untyped-def]
        return list(self.external)

    async def followed_among(self, connection, user_id, artist_ids):  # type: ignore[no-untyped-def]
        return {a for a in artist_ids if a in self.catalog}

    async def delete_external(self, connection, user_id, browse_ids):  # type: ignore[no-untyped-def]
        self.calls.append("external")
        for browse_id in browse_ids:
            self.external.pop(browse_id, None)

    async def delete_catalog(self, connection, user_id, artist_id):  # type: ignore[no-untyped-def]
        self.calls.append("catalog")
        self.catalog.pop(artist_id, None)

    async def catalog_date(self, connection, user_id, artist_id):  # type: ignore[no-untyped-def]
        return self.catalog.get(artist_id)

    async def earliest(self, connection, user_id, browse_ids):  # type: ignore[no-untyped-def]
        dates = [self.external[b] for b in browse_ids if b in self.external]
        return min(dates) if dates else None


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    w = _World()
    monkeypatch.setattr(module, "lock_live_artist_id", w.lock)
    monkeypatch.setattr(module, "resolve_catalog_artists", w.resolve)
    monkeypatch.setattr(module, "channels_of_artist", w.channels_of)
    monkeypatch.setattr(module, "list_followed_external_browse_ids", w.list_ids)
    monkeypatch.setattr(module, "followed_artist_ids_among", w.followed_among)
    monkeypatch.setattr(module, "delete_external_follows", w.delete_external)
    monkeypatch.setattr(module, "delete_follow", w.delete_catalog)
    monkeypatch.setattr(module, "followed_at_of_artist", w.catalog_date)
    monkeypatch.setattr(module, "earliest_followed_at_among", w.earliest)
    return w


def _identity(w: _World) -> None:
    """El artista tiene dos canales (id de YTM y por MBID), los dos seguidos, y el catálogo."""
    w.identities = {_YTM: _ARTIST, _MBID_CHANNEL: _ARTIST}
    w.channels = {_ARTIST: [_YTM, _MBID_CHANNEL]}
    w.external = {_YTM: _LATE, _MBID_CHANNEL: _LATE}
    w.catalog = {_ARTIST: _EARLY}


async def test_resumen_no_cuenta_el_externo_cuya_identidad_ya_se_sigue_en_el_catalogo(
    world: _World,
) -> None:
    _identity(world)
    world.external[_SOLO] = _LATE
    assert await module.count_external_follow_identities(object(), _USER) == 1  # type: ignore[arg-type]


async def test_resumen_cuenta_una_vez_dos_canales_de_la_misma_identidad(world: _World) -> None:
    _identity(world)
    world.catalog.clear()
    assert await module.count_external_follow_identities(object(), _USER) == 1  # type: ignore[arg-type]


async def test_resumen_sin_identidad_cuenta_cada_externo(world: _World) -> None:
    world.external = {_YTM: _LATE, _SOLO: _LATE}
    assert await module.count_external_follow_identities(object(), _USER) == 2  # type: ignore[arg-type]


async def test_dejar_de_seguir_el_externo_borra_tambien_el_catalogo_y_los_otros_canales(
    world: _World,
) -> None:
    _identity(world)
    await module.unfollow_external_identity(object(), _USER, _YTM)  # type: ignore[arg-type]
    assert world.external == {}
    assert world.catalog == {}


async def test_dejar_de_seguir_el_del_catalogo_borra_los_canales_externos(world: _World) -> None:
    _identity(world)
    world.external[_SOLO] = _LATE
    await module.unfollow_catalog_identity(object(), _USER, _ARTIST)  # type: ignore[arg-type]
    assert world.external == {_SOLO: _LATE}
    assert world.catalog == {}


async def test_dejar_de_seguir_el_del_catalogo_bloquea_antes_de_borrar(world: _World) -> None:
    _identity(world)
    await module.unfollow_catalog_identity(object(), _USER, _ARTIST)  # type: ignore[arg-type]
    assert world.locked == [_ARTIST]
    assert world.calls == ["lock", "external", "catalog"]


async def test_dejar_de_seguir_borra_y_busca_canales_con_el_id_vivo(world: _World) -> None:
    survivor = uuid.uuid4()
    world.merged_into[_ARTIST] = survivor
    world.channels = {_ARTIST: ["stale-channel"], survivor: [_YTM]}
    world.external = {_YTM: _LATE, "stale-channel": _LATE}
    world.catalog = {survivor: _EARLY}
    await module.unfollow_catalog_identity(object(), _USER, _ARTIST)  # type: ignore[arg-type]
    assert world.catalog == {}
    assert world.external == {"stale-channel": _LATE}


async def test_dejar_de_seguir_el_externo_con_identidad_pasa_por_el_bloqueo(world: _World) -> None:
    _identity(world)
    await module.unfollow_external_identity(object(), _USER, _YTM)  # type: ignore[arg-type]
    assert world.locked == [_ARTIST]
    assert world.calls[0] == "lock"


async def test_dejar_de_seguir_un_externo_sin_identidad_no_toca_el_catalogo(
    world: _World,
) -> None:
    world.catalog = {_OTHER_ARTIST: _EARLY}
    world.external = {_SOLO: _LATE}
    await module.unfollow_external_identity(object(), _USER, _SOLO)  # type: ignore[arg-type]
    assert world.external == {}
    assert world.catalog == {_OTHER_ARTIST: _EARLY}
    assert "catalog" not in world.calls


async def test_estado_es_la_union_y_toma_la_fecha_mas_antigua(world: _World) -> None:
    _identity(world)
    assert await module.followed_at_of_identity(object(), _USER, _ARTIST) == _EARLY  # type: ignore[arg-type]
    world.catalog.clear()
    assert await module.followed_at_of_identity(object(), _USER, _ARTIST) == _LATE  # type: ignore[arg-type]
    world.external.clear()
    assert await module.followed_at_of_identity(object(), _USER, _ARTIST) is None  # type: ignore[arg-type]
