"""`browse_ids_of_artists` (M10 v2 S2) y el campo del detalle de artista, sin base."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

from melora.catalog.artist_identity import browse_ids_of_artists
from melora.catalog.queries import ArtistDetail
from melora.identity.permissions import Permission
from melora.interfaces.http.routes.catalog import _artist_detail_body

_A = uuid.uuid4()
_B = uuid.uuid4()
_NO_CHANNEL = uuid.uuid4()
_EARLY = datetime(2026, 1, 1, tzinfo=UTC)
_LATE = datetime(2026, 6, 1, tzinfo=UTC)


class _Connection:
    def __init__(self, rows: list[SimpleNamespace]) -> None:
        self._rows = rows
        self.executed = 0

    async def execute(self, statement, parameters):  # type: ignore[no-untyped-def]
        self.executed += 1
        wanted = set(parameters["artist_ids"])
        return [row for row in self._rows if row.artist_id in wanted]


def _ref(artist_id: uuid.UUID, browse_id: str, seen_at: datetime | None) -> SimpleNamespace:
    return SimpleNamespace(artist_id=artist_id, browse_id=browse_id, seen_at=seen_at, tier=1)


def _via_musicbrainz(
    artist_id: uuid.UUID, browse_id: str, seen_at: datetime | None
) -> SimpleNamespace:
    return SimpleNamespace(artist_id=artist_id, browse_id=browse_id, seen_at=seen_at, tier=2)


async def test_lista_vacia_no_consulta() -> None:
    connection = _Connection([])
    assert await browse_ids_of_artists(connection, []) == {}  # type: ignore[arg-type]
    assert connection.executed == 0


async def test_artista_sin_canal_no_aparece_y_el_lote_es_una_consulta() -> None:
    connection = _Connection([_ref(_A, "UCaaa", _EARLY)])
    result = await browse_ids_of_artists(connection, [_A, _NO_CHANNEL])  # type: ignore[arg-type]
    assert result == {_A: "UCaaa"}
    assert connection.executed == 1


async def test_gana_el_canal_visto_antes() -> None:
    connection = _Connection([_ref(_A, "UCaaa", _LATE), _ref(_A, "UCzzz", _EARLY)])
    assert await browse_ids_of_artists(connection, [_A]) == {_A: "UCzzz"}  # type: ignore[arg-type]


async def test_a_igualdad_de_fecha_gana_el_external_id_menor() -> None:
    connection = _Connection(
        [_ref(_A, "UCmmm", _EARLY), _ref(_A, "UCbbb", _EARLY), _ref(_B, "UCccc", _EARLY)]
    )
    result = await browse_ids_of_artists(connection, [_A, _B])  # type: ignore[arg-type]
    assert result == {_A: "UCbbb", _B: "UCccc"}


async def test_artista_solo_con_musicbrainz_recibe_el_canal_resuelto() -> None:
    connection = _Connection([_via_musicbrainz(_A, "UCmb", _EARLY)])
    assert await browse_ids_of_artists(connection, [_A]) == {_A: "UCmb"}  # type: ignore[arg-type]


async def test_la_referencia_propia_gana_a_musicbrainz_aunque_sea_mas_tardia() -> None:
    connection = _Connection([_via_musicbrainz(_A, "UCmb", _EARLY), _ref(_A, "UCown", _LATE)])
    assert await browse_ids_of_artists(connection, [_A]) == {_A: "UCown"}  # type: ignore[arg-type]


async def test_entre_canales_de_musicbrainz_gana_el_comprobado_antes() -> None:
    connection = _Connection(
        [_via_musicbrainz(_A, "UCaaa", _LATE), _via_musicbrainz(_A, "UCzzz", _EARLY)]
    )
    assert await browse_ids_of_artists(connection, [_A]) == {_A: "UCzzz"}  # type: ignore[arg-type]


async def test_entre_canales_de_musicbrainz_a_igualdad_gana_el_id_menor_y_el_nulo_va_ultimo() -> None:
    connection = _Connection(
        [
            _via_musicbrainz(_A, "UCmmm", _EARLY),
            _via_musicbrainz(_A, "UCbbb", _EARLY),
            _via_musicbrainz(_B, "UCaaa", None),
            _via_musicbrainz(_B, "UCzzz", _LATE),
        ]
    )
    result = await browse_ids_of_artists(connection, [_A, _B])  # type: ignore[arg-type]
    assert result == {_A: "UCbbb", _B: "UCzzz"}


def _detail() -> ArtistDetail:
    return ArtistDetail(id=_A, name="AC/DC", disambiguation=None, albums=())


def test_el_detalle_lleva_el_campo_con_el_canal() -> None:
    body = _artist_detail_body(
        _detail(), permissions=frozenset({Permission.LIBRARY_MANAGE_OWN}),
        followed_at=None, youtube_music_browse_id="UCaaa", on_your_server={},
    )
    assert body["youtube_music_browse_id"] == "UCaaa"


def test_el_detalle_sin_canal_lleva_null_y_no_omite_la_clave() -> None:
    body = _artist_detail_body(
        _detail(), permissions=frozenset(), followed_at=None, youtube_music_browse_id=None, on_your_server={}
    )
    assert "youtube_music_browse_id" in body
    assert body["youtube_music_browse_id"] is None
