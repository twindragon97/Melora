"""La materializacion fija `track.artwork_id` (M27 S-bf1). Sin base de datos: conexion y almacen simulados."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from melora.catalog import search_result_materialization as module
from melora.catalog.materialization import plan_materialization
from melora.media.artwork_store import SourceRef
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.artwork_url import canonical_source_url
from melora.providers.catalog import ImageRef, SongDetails

_USER = uuid.uuid4()
_RECORDED_TRACK = uuid.uuid4()
_ARTWORK = uuid.uuid4()
_SMALL = ImageRef("https://yt3.googleusercontent.com/small_AAA-111=w60-h60-l90-rj", 60, 60)
_LARGE = ImageRef("https://yt3.googleusercontent.com/large_BBB-222=w544-h544-l90-rj", 544, 544)


def _details(images: tuple[ImageRef, ...]) -> SongDetails:
    return SongDetails(
        video_id="dQw4w9WgXcQ",
        title="Shallow",
        author="Lady Gaga",
        duration_s=215,
        video_type="MUSIC_VIDEO_TYPE_ATV",
        playability_status="OK",
        channel_id=None,
        images=images,
    )


class _FakeStore:
    def __init__(self, events: list[str], *, fail: bool = False) -> None:
        self._events = events
        self._fail = fail
        self.received: list[SourceRef] = []

    async def upsert_sources(self, refs: list[SourceRef]) -> dict[str, uuid.UUID]:
        self._events.append("upsert")
        if self._fail:
            raise DatabaseUnavailableError("simulado")
        self.received = list(refs)
        return {
            canonical: _ARTWORK
            for ref in refs
            if (canonical := canonical_source_url(ref.url, ref.kind)) is not None
        }


class _Savepoint:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_rest: Any) -> bool:
        return False


class _FakeConnection:
    """`scalar`: grabacion existente (o `None`) y luego `RETURNING` de la grabacion nueva."""

    def __init__(self, scalars: list[Any]) -> None:
        self._scalars = list(scalars)
        self.executed: list[tuple[str, dict[str, Any]]] = []

    async def scalar(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
        return self._scalars.pop(0)

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> None:
        self.executed.append((str(statement), params or {}))

    def begin_nested(self) -> _Savepoint:
        return _Savepoint()


@pytest.fixture(autouse=True)
def _stub_neighbours(monkeypatch: pytest.MonkeyPatch) -> None:
    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def artist(*_args: Any, **_kwargs: Any) -> uuid.UUID:
        return uuid.uuid4()

    async def live_track(_connection: Any, track_id: uuid.UUID) -> uuid.UUID:
        return track_id

    monkeypatch.setattr(module, "_ensure_under_cap", nothing)
    monkeypatch.setattr(module, "resolve_artist_for_insert", artist)
    monkeypatch.setattr(module, "record_search_result_confirmed", nothing)
    monkeypatch.setattr(module, "record_search_result_reused", nothing)
    monkeypatch.setattr(module, "resolve_live_track_id", live_track)


async def _plan_with(images: tuple[ImageRef, ...], store: _FakeStore | None) -> Any:
    return await module.prepare_materialization_plan(
        None,  # type: ignore[arg-type]  # sin canal no se abre ninguna conexion
        None,  # type: ignore[arg-type]
        _details(images),
        artwork_store=store,  # type: ignore[arg-type]
    )


async def _materialize(connection: _FakeConnection, plan: Any) -> Any:
    return await module.materialize_planned_on(
        connection,  # type: ignore[arg-type]
        plan,
        user_id=_USER,
        session_id=None,
        cap=100,
    )


def _insert_params(connection: _FakeConnection) -> dict[str, Any]:
    return next(params for sql, params in connection.executed if sql.startswith("INSERT INTO track "))


def _fill_calls(connection: _FakeConnection) -> list[dict[str, Any]]:
    return [params for sql, params in connection.executed if sql.startswith("UPDATE track SET artwork_id")]


async def test_el_plan_registra_la_mayor_imagen_como_cover(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _FakeStore([])
    plan = await _plan_with((_SMALL, _LARGE), store)
    assert store.received == [SourceRef(url=_LARGE.url, kind="cover")]
    assert plan.track_artwork_id == _ARTWORK


async def test_sin_imagenes_el_plan_no_llama_al_almacen_y_queda_nulo() -> None:
    events: list[str] = []
    plan = await _plan_with((), _FakeStore(events))
    assert events == []
    assert plan.track_artwork_id is None


async def test_si_el_almacen_falla_la_pista_se_da_de_alta_sin_caratula() -> None:
    plan = await _plan_with((_LARGE,), _FakeStore([], fail=True))
    assert plan.track_artwork_id is None


async def test_la_pista_nueva_se_inserta_con_el_artwork_id_del_plan() -> None:
    plan = await _plan_with((_LARGE,), _FakeStore([]))
    connection = _FakeConnection([None, uuid.uuid4()])
    result = await _materialize(connection, plan)  # camino compartido por el clic y el drenador
    assert result.kind == "created"
    assert _insert_params(connection)["artwork_id"] == _ARTWORK
    assert _fill_calls(connection) == []


async def test_la_pista_nueva_sin_imagenes_se_inserta_con_artwork_id_nulo() -> None:
    plan = await _plan_with((), _FakeStore([]))
    connection = _FakeConnection([None, uuid.uuid4()])
    await _materialize(connection, plan)
    assert _insert_params(connection)["artwork_id"] is None


async def test_la_pista_existente_se_rellena_solo_si_no_tenia_carátula() -> None:
    plan = await _plan_with((_LARGE,), _FakeStore([]))
    connection = _FakeConnection([_RECORDED_TRACK])
    result = await _materialize(connection, plan)
    assert result.kind == "reused"
    assert _fill_calls(connection) == [{"artwork_id": _ARTWORK, "track_id": _RECORDED_TRACK}]
    # La guarda de «nunca pisar» es la propia sentencia: sólo toca filas con `artwork_id` nulo.
    assert str(module._FILL_TRACK_ARTWORK_SQL).endswith("AND artwork_id IS NULL")


async def test_la_pista_existente_sin_imagenes_no_se_toca() -> None:
    plan = await _plan_with((), _FakeStore([]))
    connection = _FakeConnection([_RECORDED_TRACK])
    await _materialize(connection, plan)
    assert connection.executed == []


class _FakeEngine:
    def __init__(self, events: list[str]) -> None:
        self._events = events

    def begin(self) -> Any:
        events = self._events

        class _Transaction:
            async def __aenter__(self) -> object:
                events.append("begin")
                return object()

            async def __aexit__(self, *_rest: Any) -> bool:
                events.append("end")
                return False

        return _Transaction()


async def test_el_clic_registra_la_fuente_antes_de_abrir_la_transaccion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    seen_plans: list[Any] = []

    async def lock(*_args: Any, **_kwargs: Any) -> None:
        events.append("lock")

    async def materialize(_connection: Any, plan: Any, **_kwargs: Any) -> str:
        seen_plans.append(plan)
        events.append("materialize")
        return "ok"

    monkeypatch.setattr(module.store, "lock_active_request_quota", lock)
    monkeypatch.setattr(module, "materialize_planned_on", materialize)

    result = await module.materialize_search_result(
        _FakeEngine(events),  # type: ignore[arg-type]
        user_id=_USER,
        session_id=uuid.uuid4(),
        details=_details((_LARGE,)),
        cap=100,
        provider=None,  # type: ignore[arg-type]  # sin canal no se consulta
        artwork_store=_FakeStore(events),  # type: ignore[arg-type]
    )

    assert result == "ok"
    assert events == ["upsert", "begin", "lock", "materialize", "end"]
    assert seen_plans[0].track_artwork_id == _ARTWORK
