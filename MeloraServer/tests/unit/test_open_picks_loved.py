"""M22b S4e: `list_own_open_picks` suma los `loved_sync` abiertos. Conexión simulada."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from typing import Any

from melora.matching import store as matching_store
from melora.matching.models import RequestKind, ResolutionState

_USER = uuid.uuid4()
_LOVED_RESOLUTION = uuid.uuid4()
_IMPORT_RESOLUTION = uuid.uuid4()
_TRACK_RESOLUTION = uuid.uuid4()
_TRACK = uuid.uuid4()


class _FakeConnection:
    """Sirve las filas de cada una de las tres consultas, reconocida por su SQL."""

    def __init__(self, *, with_track=(), imports=(), loved=()) -> None:
        self._with_track = list(with_track)
        self._imports = list(imports)
        self._loved = list(loved)
        self.executed: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, statement: Any, params: dict[str, Any]) -> list[Any]:
        sql = str(statement)
        self.executed.append((sql, params))
        if "lastfm_loved_item" in sql:
            return self._loved
        if "request_kind = 'import'" in sql:
            return self._imports
        return self._with_track

    def loved_query(self) -> tuple[str, dict[str, Any]]:
        return next(call for call in self.executed if "lastfm_loved_item" in call[0])


def _row(resolution_id: uuid.UUID, *, duration_s: int | None = 200) -> Any:
    return SimpleNamespace(
        resolution_id=resolution_id,
        target_title="Song",
        target_artists=json.dumps(["Queen", "Bowie"]),
        target_duration_s=duration_s,
    )


async def _list(connection: _FakeConnection) -> list[matching_store.OpenPick]:
    return await matching_store.list_own_open_picks(
        connection,  # type: ignore[arg-type]
        user_id=_USER,
    )


async def test_un_loved_abierto_sale_con_su_display_snapshot() -> None:
    picks = await _list(_FakeConnection(loved=[_row(_LOVED_RESOLUTION)]))

    assert picks == [
        matching_store.OpenPick(
            track_id=None,
            variant_key=None,
            resolution_id=_LOVED_RESOLUTION,
            display_snapshot={
                "title": "Song",
                "artists": ["Queen", "Bowie"],
                "duration": 200_000,
                "thumbnail": None,
            },
        )
    ]


async def test_un_loved_sin_duracion_sale_con_duracion_nula() -> None:
    picks = await _list(_FakeConnection(loved=[_row(_LOVED_RESOLUTION, duration_s=None)]))

    assert picks[0].display_snapshot is not None
    assert picks[0].display_snapshot["duration"] is None


async def test_la_consulta_de_loved_filtra_por_usuario_estado_y_tipo() -> None:
    connection = _FakeConnection()
    await _list(connection)

    sql, params = connection.loved_query()
    assert params == {
        "user_id": _USER,
        "pending": ResolutionState.NEEDS_CHOICE.value,
        "loved_kind": RequestKind.LOVED_SYNC.value,
    }
    assert "r.requested_by_user_id = :user_id" in sql
    assert "r.state = :pending" in sql
    assert "r.track_id IS NULL" in sql
    assert "r.request_kind = :loved_kind" in sql


async def test_la_consulta_de_loved_exige_un_item_del_propio_usuario() -> None:
    connection = _FakeConnection()
    await _list(connection)

    sql, _ = connection.loved_query()
    assert "EXISTS (SELECT 1 FROM lastfm_loved_item li" in sql
    assert "li.user_id = :user_id" in sql
    assert "li.resolution_id = r.id" in sql


async def test_los_picks_existentes_no_cambian_y_los_loved_van_al_final() -> None:
    with_track = SimpleNamespace(
        resolution_id=_TRACK_RESOLUTION, track_id=_TRACK, variant_key="studio"
    )
    picks = await _list(
        _FakeConnection(
            with_track=[with_track],
            imports=[_row(_IMPORT_RESOLUTION)],
            loved=[_row(_LOVED_RESOLUTION)],
        )
    )

    assert [pick.resolution_id for pick in picks] == [
        _TRACK_RESOLUTION,
        _IMPORT_RESOLUTION,
        _LOVED_RESOLUTION,
    ]
    assert picks[0] == matching_store.OpenPick(
        track_id=_TRACK, variant_key="studio", resolution_id=_TRACK_RESOLUTION
    )
    assert picks[1].track_id is None
    assert picks[1].display_snapshot is not None


async def test_las_dos_consultas_existentes_no_reciben_el_tipo_loved() -> None:
    connection = _FakeConnection()
    await _list(connection)

    other_params = [params for sql, params in connection.executed if "lastfm_loved_item" not in sql]
    assert len(other_params) == 2
    assert all("loved_kind" not in params for params in other_params)
