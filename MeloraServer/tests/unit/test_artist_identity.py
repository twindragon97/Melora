"""`resolve_artist_for_insert` (M10 S23): id exacto, nunca el nombre. Conexión simulada."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from melora.catalog.artist_identity import resolve_artist_for_insert
from melora.platform.errors import DatabaseUnavailableError

_CHANNEL = "UC" + "a" * 22
_KNOWN = uuid.uuid4()
_WINNER = uuid.uuid4()


class _Savepoint:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    async def __aenter__(self) -> None:
        self._connection.events.append("savepoint")

    async def __aexit__(self, exc_type: Any, *_rest: Any) -> bool:
        self._connection.events.append("rollback" if exc_type else "release")
        return False


class _FakeConnection:
    """Responde a `scalar` en orden: lecturas de la referencia y `RETURNING` de la inserción."""

    def __init__(self, scalars: list[Any]) -> None:
        self._scalars = list(scalars)
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self.events: list[str] = []

    async def scalar(self, statement: Any, params: dict[str, Any]) -> Any:
        self.executed.append((str(statement), params))
        return self._scalars.pop(0)

    async def execute(self, statement: Any, params: dict[str, Any]) -> None:
        self.executed.append((str(statement), params))

    def begin_nested(self) -> _Savepoint:
        return _Savepoint(self)

    def sql(self) -> str:
        return "\n".join(statement for statement, _ in self.executed)


_LIVE = uuid.uuid4()


@pytest.fixture(autouse=True)
def locked(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Sustituye el bloqueo (que necesita base de datos): anota lo pedido y devuelve `live_of[id]` o el mismo id."""
    state: dict[str, Any] = {"asked": [], "live_of": {}}

    async def fake_lock(connection: Any, artist_id: uuid.UUID) -> uuid.UUID:
        state["asked"].append(artist_id)
        return state["live_of"].get(artist_id, artist_id)

    monkeypatch.setattr("melora.catalog.artist_identity.lock_live_artist_id", fake_lock)
    return state


async def test_canal_conocido_bloquea_y_devuelve_el_artista_vivo(locked: dict[str, Any]) -> None:
    locked["live_of"][_KNOWN] = _LIVE
    connection = _FakeConnection([_KNOWN])

    assert await _resolve(connection, _CHANNEL) == _LIVE
    assert locked["asked"] == [_KNOWN]


async def test_el_ganador_de_la_carrera_se_bloquea_y_se_devuelve_vivo(
    locked: dict[str, Any],
) -> None:
    locked["live_of"][_WINNER] = _LIVE
    connection = _FakeConnection([None, None, _WINNER])

    assert await _resolve(connection, _CHANNEL) == _LIVE
    assert locked["asked"] == [_WINNER]


async def test_el_artista_nuevo_no_se_bloquea(locked: dict[str, Any]) -> None:
    await _resolve(_FakeConnection([]), None)
    await _resolve(_FakeConnection([None, "inserted"]), _CHANNEL)

    assert locked["asked"] == []


async def _resolve(connection: _FakeConnection, youtube_music_id: str | None) -> uuid.UUID:
    return await resolve_artist_for_insert(
        connection,  # type: ignore[arg-type]
        youtube_music_id=youtube_music_id,
        artist_name="AC/DC",
        artist_name_normalized="ac dc",
        normalizer_version=1,
    )


async def test_con_canal_conocido_reutiliza_su_artista_sin_crear_nada() -> None:
    connection = _FakeConnection([_KNOWN])

    assert await _resolve(connection, _CHANNEL) == _KNOWN

    assert "INSERT" not in connection.sql()
    assert connection.executed[0][1] == {"provider": "youtube_music", "external_id": _CHANNEL}


async def test_con_canal_desconocido_crea_artista_referencia_y_encola() -> None:
    connection = _FakeConnection([None, "inserted"])

    artist_id = await _resolve(connection, _CHANNEL)

    statements = [s for s, _ in connection.executed]
    assert "INSERT INTO artist (" in statements[1]
    assert "INSERT INTO artist_provider_ref" in statements[2]
    assert "INSERT INTO musicbrainz_lookup" in statements[3]
    insert_ref, enqueue = connection.executed[2][1], connection.executed[3][1]
    assert insert_ref["artist_id"] == artist_id
    assert insert_ref["confidence"] == "provider_declared"
    assert enqueue == {"channel_id": _CHANNEL, "status": "pending"}
    assert connection.events == ["savepoint", "release"]


async def test_sin_canal_crea_artista_nuevo_sin_leer_ni_referencia_ni_encolar() -> None:
    connection = _FakeConnection([])

    await _resolve(connection, None)

    sql = connection.sql()
    assert "INSERT INTO artist (" in sql
    assert "artist_provider_ref" not in sql
    assert "musicbrainz_lookup" not in sql
    assert "name_normalized =" not in sql


async def test_nunca_reutiliza_por_nombre_aunque_exista_otro_con_el_mismo() -> None:
    # Dos llamadas sin canal con el mismo nombre dan dos artistas distintos.
    first, second = _FakeConnection([]), _FakeConnection([])

    assert await _resolve(first, None) != await _resolve(second, None)


async def test_si_pierde_la_carrera_deshace_el_artista_y_usa_al_ganador() -> None:
    connection = _FakeConnection([None, None, _WINNER])

    assert await _resolve(connection, _CHANNEL) == _WINNER

    assert connection.events == ["savepoint", "rollback"]
    assert "musicbrainz_lookup" not in connection.sql()


async def test_si_el_ganador_no_se_encuentra_es_error_de_base_de_datos() -> None:
    connection = _FakeConnection([None, None, None])

    with pytest.raises(DatabaseUnavailableError):
        await _resolve(connection, _CHANNEL)
