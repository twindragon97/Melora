"""`interfaces/http/artist_on_server.py` (M10 v2 S4): topes y reglas de visibilidad, sin base.

El SQL real contra PostgreSQL es la integración (I2).
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from melora.interfaces.http import artist_on_server as module

_ARTIST = uuid.uuid4()
_USER = uuid.uuid4()


class _Connection:
    def __init__(self) -> None:
        self.statements: list[tuple[str, dict[str, object]]] = []

    async def execute(self, statement, parameters):  # type: ignore[no-untyped-def]
        self.statements.append((str(statement), parameters))
        if "FROM track t" in str(statement) and "SELECT t.id" in str(statement):
            return [SimpleNamespace(track_id=uuid.uuid4())]
        return []

    async def scalar(self, statement, parameters):  # type: ignore[no-untyped-def]
        self.statements.append((str(statement), parameters))
        return 42


async def test_sin_artistas_no_consulta_nada() -> None:
    connection = _Connection()
    found = await module.load_artist_on_server(connection, user_id=_USER, artist_ids=[])  # type: ignore[arg-type]
    assert (found.track_ids, found.albums, found.total_tracks) == ([], [], 0)
    assert connection.statements == []


async def test_los_topes_son_5_pistas_y_10_albumes_y_el_total_no_los_aplica() -> None:
    connection = _Connection()
    found = await module.load_artist_on_server(connection, user_id=_USER, artist_ids=[_ARTIST])  # type: ignore[arg-type]

    limits = [p["limit"] for _, p in connection.statements if "limit" in p]
    assert limits == [5, 10]
    count_params = [p for sql, p in connection.statements if "count(*)" in sql]
    assert count_params and "limit" not in count_params[0]
    assert found.total_tracks == 42


def test_la_condicion_de_pistas_excluye_fundidas_y_exige_artista_visible_y_principal() -> None:
    condition = module._VISIBLE_TRACK_CONDITION
    assert "t.merged_into_id IS NULL" in condition
    assert "t.primary_artist_id = ANY(:artist_ids)" in condition
    assert "vta.artist_id" in condition  # artist_visible_sql('a')
    assert "acquisition_job" in condition  # solicitud propia viva (D-150)
    assert "album_track" in condition  # fila en alguna página de álbum
    assert "vta.artist_id" in module._ALBUMS_SQL.text  # artista visible también en álbumes
