"""`interfaces/http/external_track_filter.py`: lo que se fija sin base (M7 S13)."""

from __future__ import annotations

import uuid

import pytest

from melora.interfaces.http import external_track_filter
from melora.interfaces.http.external_track_filter import split_external_tracks
from melora.providers.catalog import ArtistRef, CandidateTrack

_USER = uuid.uuid4()
_SQL = str(external_track_filter._CONFIRMED_VISIBLE_TRACKS_SQL)


class _Row:
    def __init__(self, video_id: str, track_id: uuid.UUID) -> None:
        self.video_id = video_id
        self.track_id = track_id


class _Result:
    def __init__(self, rows: list[_Row]) -> None:
        self._rows = rows

    def all(self) -> list[_Row]:
        return self._rows


class _Connection:
    def __init__(self, rows: list[_Row]) -> None:
        self._rows = rows
        self.calls: list[dict[str, object]] = []

    async def execute(self, _statement: object, params: dict[str, object]) -> _Result:
        self.calls.append(params)
        return _Result(self._rows)


def _candidate(video_id: str, video_type: str | None = "MUSIC_VIDEO_TYPE_ATV", **kw: object) -> CandidateTrack:
    return CandidateTrack(video_id=video_id, title=f"t-{video_id}", video_type=video_type, **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "video_type",
    ["MUSIC_VIDEO_TYPE_UGC", "MUSIC_VIDEO_TYPE_OFFICIAL_SOURCE_MUSIC", "FUTURE_TYPE", "", None],
)
async def test_un_video_type_no_permitido_ausente_o_desconocido_queda_fuera(
    video_type: str | None,
) -> None:
    connection = _Connection([])

    result = await split_external_tracks(
        connection, user_id=_USER, candidates=[_candidate("aaaaaaaaaaa", video_type)]  # type: ignore[arg-type]
    )

    assert result.catalog == () and result.external == ()
    assert connection.calls == []


async def test_atv_y_omv_pasan_y_el_orden_del_proveedor_se_conserva() -> None:
    local_id = uuid.uuid4()
    connection = _Connection([_Row("ccccccccccc", local_id)])
    candidates = [
        _candidate("bbbbbbbbbbb", "MUSIC_VIDEO_TYPE_OMV"),
        _candidate("xxxxxxxxxxx", "MUSIC_VIDEO_TYPE_UGC"),
        _candidate("ccccccccccc"),
        _candidate("ddddddddddd"),
        _candidate("aaaaaaaaaaa", "MUSIC_VIDEO_TYPE_OMV"),
    ]

    result = await split_external_tracks(connection, user_id=_USER, candidates=candidates)

    assert [r.video_id for r in result.external] == ["bbbbbbbbbbb", "ddddddddddd", "aaaaaaaaaaa"]
    assert [(m.video_id, m.track_id) for m in result.catalog] == [("ccccccccccc", local_id)]


async def test_una_sola_consulta_para_todos_los_video_id_permitidos() -> None:
    connection = _Connection([])
    candidates = [_candidate(f"{i:011d}") for i in range(30)]

    await split_external_tracks(connection, user_id=_USER, candidates=candidates)

    assert len(connection.calls) == 1
    assert connection.calls[0]["video_ids"] == [c.video_id for c in candidates]
    assert connection.calls[0]["user_id"] == _USER


async def test_fila_externa_con_nombres_milisegundos_y_explicit_falso_por_defecto() -> None:
    candidate = _candidate(
        "aaaaaaaaaaa",
        artists=(ArtistRef(name="A"), ArtistRef(name="B")),
        album_title="Disco",
        duration_s=215,
    )

    result = await split_external_tracks(_Connection([]), user_id=_USER, candidates=[candidate])

    row = result.external[0]
    assert (row.artists, row.album_title, row.duration_ms, row.explicit) == (("A", "B"), "Disco", 215000, False)


def test_la_consulta_exige_la_misma_definicion_que_on_your_server() -> None:
    assert "aas.state = 'available'" in _SQL
    assert "jr.user_id = :user_id" in _SQL
    assert "jr.state IN ('active', 'paused')" in _SQL
    assert "tr.video_id = ANY(:video_ids)" in _SQL
