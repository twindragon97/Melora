"""`import_and_save` / `find_imported_album` / `save_existing` sin base de datos (D-257 S3a).

La conexión es un doble: lo que importa aquí es el orden (bloqueo, conteo, escritura),
el tope, la auditoría y el guardado. Lo que necesita PostgreSQL de verdad (la consulta
del tope sobre `audit_event`, la carrera) queda para T2.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from melora.audit.entry import AuditAction, AuditActor, AuditResourceType
from melora.catalog.album_import import AlbumImportResult
from melora.identity.permissions import Role
from melora.library import external_album_save as module
from melora.platform.errors import DatabaseUnavailableError

_USER = uuid.uuid4()
_SESSION = uuid.uuid4()
_ALBUM = uuid.uuid4()
_SAVED_AT = datetime(2026, 10, 27, tzinfo=timezone.utc)
_BROWSE_ID = "MPREb_abc123DEF45"


class _Result:
    def __init__(self, value: object) -> None:
        self._value = value

    def scalar_one(self) -> object:
        return self._value

    def scalar_one_or_none(self) -> object:
        return self._value


class _Connection:
    def __init__(self, events: list[str], count: int, imported_album: object = None) -> None:
        self._events = events
        self._count = count
        self._imported_album = imported_album

    async def execute(self, statement: object, params: dict[str, Any]) -> _Result:
        if statement is module._COUNT_CREATED_SQL:
            self._events.append("count")
            assert params["user_id"] == _USER
            assert params["action"] == "catalog.album_import.created"
            return _Result(self._count)
        assert statement is module._SELECT_IMPORTED_ALBUM_SQL
        assert params == {"provider": "youtube_music", "external_id": _BROWSE_ID}
        self._events.append("find")
        return _Result(self._imported_album)


class _Begin:
    def __init__(self, connection: _Connection) -> None:
        self._connection = connection

    async def __aenter__(self) -> _Connection:
        return self._connection

    async def __aexit__(self, *_exc: object) -> bool:
        return False


class _Engine:
    def __init__(self, connection: _Connection) -> None:
        self._connection = connection

    def begin(self) -> _Begin:
        return _Begin(self._connection)


def _rig(
    monkeypatch: pytest.MonkeyPatch,
    *,
    count: int,
    created: bool = True,
    lock_error: Exception | None = None,
    imported_album: object = None,
    legacy_saved_at: datetime | None = None,
) -> tuple[_Engine, list[str], list[Any]]:
    events: list[str] = []
    recorded: list[Any] = []
    connection = _Connection(events, count, imported_album)

    async def lock(conn: object, *, objid: int, lock_timeout_ms: int) -> None:
        assert conn is connection
        assert lock_timeout_ms == 5000
        assert objid == module._lock_objid(_USER)
        events.append("lock")
        if lock_error is not None:
            raise lock_error

    async def write(conn: object, plan: object, *, artwork_id: object) -> AlbumImportResult:
        events.append("write")
        assert artwork_id is None
        return AlbumImportResult(
            album_id=_ALBUM, created=created, tracks_created=7, tracks_reused=3
        )

    async def actor(conn: object, *, user_id: uuid.UUID, session_id: uuid.UUID | None) -> AuditActor:
        return AuditActor.user(
            user_id=user_id, display_name="Ana", role=Role.LISTENER, session_id=session_id
        )

    async def record(conn: object, entry: Any) -> None:
        events.append("audit")
        recorded.append(entry)

    async def save(conn: object, user_id: uuid.UUID, album_id: uuid.UUID) -> datetime:
        events.append("save")
        assert (user_id, album_id) == (_USER, _ALBUM)
        return _SAVED_AT

    async def legacy_date(conn: object, user_id: uuid.UUID, browse_id: str) -> datetime | None:
        assert (user_id, browse_id) == (_USER, _BROWSE_ID)
        return legacy_saved_at

    async def save_at(
        conn: object, user_id: uuid.UUID, album_id: uuid.UUID, saved_at: datetime
    ) -> None:
        events.append(f"save_at:{saved_at.isoformat()}")

    async def delete_legacy(conn: object, user_id: uuid.UUID, browse_id: str) -> None:
        events.append("delete_legacy")

    monkeypatch.setattr(module, "saved_at_of_external_album", legacy_date)
    monkeypatch.setattr(module, "put_saved_album_at", save_at)
    monkeypatch.setattr(module, "delete_external_save", delete_legacy)
    monkeypatch.setattr(module, "acquire_album_import_lock", lock)
    monkeypatch.setattr(module, "write_album_import", write)
    monkeypatch.setattr(module, "load_audit_actor", actor)
    monkeypatch.setattr(module, "audit_store", SimpleNamespace(record=record))
    monkeypatch.setattr(module, "put_saved_album", save)
    return _Engine(connection), events, recorded


async def _import(engine: _Engine, *, cap: int = 20) -> module.SaveResult:
    return await module.import_and_save(
        engine,  # type: ignore[arg-type]
        user_id=_USER,
        session_id=_SESSION,
        plan=SimpleNamespace(browse_id=_BROWSE_ID),  # type: ignore[arg-type]
        artwork_id=None,
        daily_cap=cap,
        lock_timeout_ms=5000,
    )


async def test_el_bloqueo_se_toma_antes_de_contar_el_tope(monkeypatch: pytest.MonkeyPatch) -> None:
    engine, events, _ = _rig(monkeypatch, count=0)

    await _import(engine)

    assert events == ["lock", "find", "count", "write", "audit", "save"]


async def test_copia_aparecida_tras_el_bloqueo_no_cuenta_tope_ni_importa_ni_audita(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, events, recorded = _rig(monkeypatch, count=20, imported_album=_ALBUM)

    result = await _import(engine, cap=20)

    assert result == module.SaveResult(album_id=_ALBUM, saved_at=_SAVED_AT)
    assert events == ["lock", "find", "save"]
    assert recorded == []


async def test_en_el_tope_falla_sin_importar_ni_guardar(monkeypatch: pytest.MonkeyPatch) -> None:
    engine, events, recorded = _rig(monkeypatch, count=20)

    with pytest.raises(module.AlbumImportDailyCapReachedError) as raised:
        await _import(engine, cap=20)

    assert raised.value.limit == 20
    assert raised.value.code == "catalog.album_import_daily_cap"
    assert raised.value.http_status == 429
    assert events == ["lock", "find", "count"]
    assert recorded == []


async def test_por_debajo_del_tope_importa(monkeypatch: pytest.MonkeyPatch) -> None:
    engine, events, _ = _rig(monkeypatch, count=19)

    await _import(engine, cap=20)

    assert "write" in events


async def test_creada_audita_una_vez_con_actor_objetivo_y_detalles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, _, recorded = _rig(monkeypatch, count=0)

    result = await _import(engine)

    assert result == module.SaveResult(album_id=_ALBUM, saved_at=_SAVED_AT)
    (entry,) = recorded
    assert entry.action is AuditAction.CATALOG_ALBUM_IMPORT_CREATED
    assert entry.actor.user_id == _USER
    assert entry.actor.session_id == _SESSION
    assert entry.resource.type is AuditResourceType.ALBUM
    assert entry.resource.id == _ALBUM
    assert entry.change_summary.as_json() == {
        "browse_id": _BROWSE_ID,
        "tracks_created": 7,
        "tracks_reused": 3,
    }


async def test_carrera_perdida_reutiliza_el_ganador_sin_auditar_pero_guarda(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, events, recorded = _rig(monkeypatch, count=0, created=False)

    result = await _import(engine)

    assert result == module.SaveResult(album_id=_ALBUM, saved_at=_SAVED_AT)
    assert recorded == []
    assert events == ["lock", "find", "count", "write", "save"]


async def test_lock_timeout_sale_como_database_unavailable_sin_contar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, events, _ = _rig(
        monkeypatch, count=0, lock_error=DatabaseUnavailableError("lock_timeout")
    )

    with pytest.raises(DatabaseUnavailableError):
        await _import(engine)

    assert events == ["lock"]


async def test_find_imported_album_devuelve_el_id() -> None:
    connection = _Connection([], count=0, imported_album=_ALBUM)

    assert await module.find_imported_album(connection, _BROWSE_ID) == _ALBUM  # type: ignore[arg-type]


async def test_find_imported_album_devuelve_none_sin_copia() -> None:
    connection = _Connection([], count=0, imported_album=None)

    assert await module.find_imported_album(connection, _BROWSE_ID) is None  # type: ignore[arg-type]


async def test_save_existing_guarda_y_devuelve_la_fecha(monkeypatch: pytest.MonkeyPatch) -> None:
    engine, events, recorded = _rig(monkeypatch, count=0)

    result = await module.save_existing(
        engine, user_id=_USER, album_id=_ALBUM, browse_id=_BROWSE_ID
    )  # type: ignore[arg-type]

    assert result == module.SaveResult(album_id=_ALBUM, saved_at=_SAVED_AT)
    assert events == ["save"]
    assert recorded == []


_LEGACY = datetime(2026, 1, 1, tzinfo=timezone.utc)


async def test_save_existing_absorbe_la_fila_antigua_antes_de_guardar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, events, _ = _rig(monkeypatch, count=0, legacy_saved_at=_LEGACY)

    await module.save_existing(engine, user_id=_USER, album_id=_ALBUM, browse_id=_BROWSE_ID)  # type: ignore[arg-type]

    assert events == [f"save_at:{_LEGACY.isoformat()}", "delete_legacy", "save"]


async def test_import_and_save_absorbe_la_fila_antigua_en_la_ruta_normal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, events, _ = _rig(monkeypatch, count=0, legacy_saved_at=_LEGACY)

    await _import(engine)

    assert events[-3:] == [f"save_at:{_LEGACY.isoformat()}", "delete_legacy", "save"]


async def test_import_and_save_absorbe_la_fila_antigua_en_la_rama_ganadora(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, events, _ = _rig(monkeypatch, count=0, imported_album=_ALBUM, legacy_saved_at=_LEGACY)

    await _import(engine)

    assert events == ["lock", "find", f"save_at:{_LEGACY.isoformat()}", "delete_legacy", "save"]


@pytest.mark.parametrize("bad", ["", "MPREb_", "OLAK5uy_abc", "MPREb_a b", "a@b.c", "MPREb_" + "x" * 33])
def test_el_browse_id_de_auditoria_solo_admite_la_forma_de_un_album(bad: str) -> None:
    from melora.audit.entry import AlbumBrowseId

    with pytest.raises(ValueError):
        AlbumBrowseId(bad)


def test_el_lock_objid_es_un_int4_con_signo() -> None:
    for _ in range(50):
        assert -(2**31) <= module._lock_objid(uuid.uuid4()) < 2**31
