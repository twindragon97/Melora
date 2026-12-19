"""Borrado de señales al desvincular, al cambiar de cuenta y al vencer la gracia.

El SQL real (los `DELETE`, los permisos, el `NOTIFY`) lo ejerce la integración contra `melora_ci`.
Aquí, con una conexión de doble, se fija lo que no es SQL: qué se ejecuta, en qué orden de bloqueos, qué
no se toca nunca y cuándo se respeta la gracia.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest

from melora.lastfm import link_store
from melora.lastfm.link_store import AttendStatus, LastFmLinkStore, PendingTurn
from melora.lastfm.signal_purge import (
    PURGE_INTERVAL,
    RELINK_GRACE_PERIOD,
    PostgresSignalPurger,
    delete_generated_data,
)

NOW = datetime(2026, 10, 31, 12, 0, 0, tzinfo=UTC)
CUTOFF = NOW - RELINK_GRACE_PERIOD
USER = uuid.UUID(int=7)


class _Row(dict):
    def __getattr__(self, name: str):  # noqa: ANN204
        return self[name]


class _Result:
    # `scalar` por omision es 0 y NO None: los `scalar_one()` de estos caminos son `COUNT(*)`, que en produccion
    # es siempre un entero. Con None el doble emitia una forma que produccion no puede producir, y las cuatro
    # pruebas de `unlink` solo pasaban porque pytest no formatea los registros INFO: con el logging activo,
    # `link_store.py:663` reventaba con «%d format: a real number is required, not NoneType». Medido
    # con `--log-level=INFO`, que es el barrido que lo encontro.
    def __init__(self, rows: list | None = None, scalar: object = 0, rowcount: int = 0) -> None:
        self._rows = rows or []
        self._scalar = scalar
        self.rowcount = rowcount

    def __iter__(self):  # noqa: ANN204
        return iter(self._rows)

    def first(self):  # noqa: ANN201
        return self._rows[0] if self._rows else None

    def one(self):  # noqa: ANN201
        return self._rows[0]

    def mappings(self):  # noqa: ANN201
        return self

    def scalar_one(self):  # noqa: ANN201
        return self._scalar


class _Connection:
    """Responde por fragmento de SQL; lo que no se programa devuelve un resultado vacío."""

    def __init__(self, answers: dict[str, _Result]) -> None:
        # `lastfm_loved_purge_user` devuelve (items, syncs, cases); por defecto, algo que borrar.
        self.answers = {"lastfm_loved_purge_user": _Result([(3, 1, 2)]), **answers}
        self.executed: list[tuple[str, dict | None]] = []

    @asynccontextmanager
    async def begin_nested(self):  # noqa: ANN201
        yield

    async def execute(self, statement, params=None):  # noqa: ANN001, ANN201
        sql = str(statement)
        self.executed.append((sql, params))
        for fragment, result in self.answers.items():
            if fragment in sql:
                return result
        return _Result()

    def statements(self) -> list[str]:
        return [sql for sql, _ in self.executed]

    def index_of(self, fragment: str) -> int:
        return next(i for i, sql in enumerate(self.statements()) if fragment in sql)

    def notifications(self) -> list[dict]:
        return [params for sql, params in self.executed if "pg_notify" in sql and params["channel"] == "melora_personalization"]

    def loved_notifications(self) -> list[dict]:
        return [params for sql, params in self.executed if "pg_notify" in sql and params["channel"] == "melora_loved_sync"]

    def invalidations(self) -> list[dict]:
        return [
            params
            for sql, params in self.executed
            if "pg_notify" in sql and params["channel"] == "melora_personalization_mixes"
        ]


class _Engine:
    def __init__(self, *connections: _Connection) -> None:
        self._pending = list(connections)
        self.used: list[_Connection] = []

    def _next(self) -> _Connection:
        connection = self._pending.pop(0)
        self.used.append(connection)
        return connection

    @asynccontextmanager
    async def begin(self):  # noqa: ANN201
        yield self._next()

    @asynccontextmanager
    async def connect(self):  # noqa: ANN201
        yield self._next()


def _candidates(auth_error: list[uuid.UUID], unknown: list[uuid.UUID]) -> _Connection:
    return _Connection(
        {
            "l.status = 'auth_error' AND l.status_changed_at <=": _Result([(user,) for user in auth_error]),
            "SELECT DISTINCT s.user_id FROM lastfm_signal_sync": _Result([(user,) for user in unknown]),
        }
    )


def _per_user(
    status: str,
    *,
    changed_at: datetime = CUTOFF,
    still_unknown: bool = True,
    published: tuple[str, str] | None = ("ready", "ok"),
) -> _Connection:
    readiness = [] if published is None else [_Row(published_state=published[0], reason_code=published[1])]
    return _Connection(
        {
            "FOR SHARE": _Result([_Row(status=status, status_changed_at=changed_at)]),
            "SELECT EXISTS": _Result(scalar=still_unknown),
            "DELETE FROM personalization_readiness": _Result(readiness),
            "DELETE FROM personalization_signal": _Result(rowcount=12),
            "DELETE FROM lastfm_signal_sync": _Result(rowcount=8),
        }
    )


def _purge(*connections: _Connection) -> tuple[int, _Engine]:
    engine = _Engine(*connections)
    return asyncio.run(PostgresSignalPurger(engine).purge_expired(NOW)), engine  # type: ignore[arg-type]


def test_la_gracia_es_de_siete_dias() -> None:
    assert RELINK_GRACE_PERIOD == timedelta(days=7)


def test_auth_error_vencido_se_purga_con_el_vinculo_bloqueado_antes_que_readiness() -> None:
    per_user = _per_user("auth_error")
    purged, _ = _purge(_candidates([USER], []), per_user)
    assert purged == 1
    assert per_user.index_of("FOR SHARE") < per_user.index_of("DELETE FROM personalization_readiness")
    assert per_user.notifications() == [
        {"channel": "melora_personalization", "user_id": str(USER), "state": "insufficient", "reason_code": "insufficient_signals"}
    ]
    assert per_user.invalidations() == [
        {"channel": "melora_personalization_mixes", "user_id": str(USER), "scope": "all"}
    ]
    assert "DELETE FROM mix " in " ".join(per_user.statements())


_SHARED_GATE = "pg_advisory_xact_lock_shared"
_USER_LOCK = "pg_advisory_xact_lock("


def test_la_purga_por_gracia_toma_la_puerta_compartida_y_la_clave_de_usuario_antes_del_vinculo() -> None:
    per_user = _per_user("auth_error")
    _purge(_candidates([USER], []), per_user)
    assert per_user.index_of(_SHARED_GATE) < per_user.index_of(_USER_LOCK) < per_user.index_of("FOR SHARE")


def test_delete_generated_data_sube_la_epoca_en_vez_de_borrar_el_estado_de_generacion() -> None:
    connection = _Connection({})
    asyncio.run(delete_generated_data(connection, USER))  # type: ignore[arg-type]
    statements = " ".join(connection.statements())
    assert "DELETE FROM mix_generation_state" not in statements
    assert "purge_epoch = purge_epoch + 1" in statements
    assert "demand = 'none'" in statements
    assert "cycle_turns = 0" in statements
    # Los mixes y las recomendaciones sí se siguen borrando.
    assert "DELETE FROM mix " in statements
    assert "DELETE FROM recommendation_set" in statements


def test_auth_error_dentro_de_la_gracia_no_se_toca_aunque_la_busqueda_lo_viera_vencido() -> None:
    """Entre la búsqueda y el bloqueo pudo cambiar `status_changed_at` (revincular y volver a fallar)."""
    per_user = _per_user("auth_error", changed_at=CUTOFF + timedelta(seconds=1))
    purged, _ = _purge(_candidates([USER], []), per_user)
    assert purged == 0
    assert not any(sql.startswith("DELETE") for sql in per_user.statements())


def test_revinculado_entre_la_busqueda_y_el_bloqueo_no_se_purga() -> None:
    per_user = _per_user("linked")
    purged, _ = _purge(_candidates([USER], []), per_user)
    assert purged == 0
    assert not any(sql.startswith("DELETE") for sql in per_user.statements())


def test_unknown_user_vencido_purga_sin_tocar_el_vinculo() -> None:
    per_user = _per_user("linked")
    purged, _ = _purge(_candidates([], [USER]), per_user)
    assert purged == 1
    touched_link = [sql for sql in per_user.statements() if "lastfm_link" in sql and not sql.startswith("SELECT")]
    assert touched_link == []
    assert per_user.invalidations() == [] and "DELETE FROM mix " not in " ".join(per_user.statements())


def test_unknown_user_que_ya_leyo_bien_no_se_purga() -> None:
    per_user = _per_user("linked", still_unknown=False)
    purged, _ = _purge(_candidates([], [USER]), per_user)
    assert purged == 0
    assert not any(sql.startswith("DELETE") for sql in per_user.statements())


def test_unknown_user_sobre_un_vinculo_en_auth_error_se_cuenta_una_sola_vez() -> None:
    first = _per_user("auth_error")
    purged, engine = _purge(_candidates([USER], [USER]), first)
    assert purged == 1
    assert len(engine.used) == 2  # la búsqueda y un único borrado


def test_no_se_avisa_si_lo_publicado_ya_era_insufficient_signals() -> None:
    per_user = _per_user("auth_error", published=("insufficient", "insufficient_signals"))
    _purge(_candidates([USER], []), per_user)
    assert per_user.notifications() == []


def test_nunca_se_toca_settings_ni_la_cache_compartida() -> None:
    per_user = _per_user("auth_error")
    _purge(_candidates([USER], []), per_user)
    everything = " ".join(per_user.statements())
    assert "personalization_settings" not in everything
    assert "graph_artist" not in everything and "graph_similar_artist" not in everything


def test_auth_error_vencido_purga_loved_despues_de_los_mixes_y_avisa() -> None:
    per_user = _per_user("auth_error")
    _purge(_candidates([USER], []), per_user)
    assert per_user.index_of("DELETE FROM recommendation_set") < per_user.index_of("lastfm_loved_purge_user")
    assert per_user.loved_notifications() == [{"channel": "melora_loved_sync", "payload": f'{{"user_id":"{USER}"}}'}]


def test_loved_sin_nada_que_borrar_no_avisa() -> None:
    per_user = _per_user("auth_error")
    per_user.answers["lastfm_loved_purge_user"] = _Result([(0, 0, 0)])
    _purge(_candidates([USER], []), per_user)
    assert per_user.loved_notifications() == []


def test_unknown_user_no_purga_loved() -> None:
    per_user = _per_user("linked")
    _purge(_candidates([], [USER]), per_user)
    assert "lastfm_loved_purge_user" not in " ".join(per_user.statements())


def test_la_deteccion_de_la_gracia_ve_a_quien_solo_tiene_loved() -> None:
    from melora.lastfm.signal_purge import _EXPIRED_AUTH_ERROR_USERS

    sql = str(_EXPIRED_AUTH_ERROR_USERS)
    assert "FROM lastfm_loved_sync WHERE user_id = l.user_id" in sql
    assert "FROM lastfm_loved_item WHERE user_id = l.user_id" in sql


def test_la_deteccion_de_la_gracia_no_cuenta_lo_que_el_barrido_recrea() -> None:
    from melora.lastfm.signal_purge import _EXPIRED_AUTH_ERROR_USERS

    sql = str(_EXPIRED_AUTH_ERROR_USERS)
    for recreated in ("personalization_readiness", "FROM mix ", "recommendation_set"):
        assert recreated not in sql


def test_un_fallo_con_un_usuario_no_corta_la_pasada_de_los_demas(caplog: pytest.LogCaptureFixture) -> None:
    from melora.platform.errors import PersonalizationLockTimeoutError

    other = uuid.UUID(int=8)

    class _Busy(_Connection):
        async def execute(self, statement, params=None):  # noqa: ANN001, ANN201
            if _SHARED_GATE in str(statement):
                raise PersonalizationLockTimeoutError("busy")
            return await super().execute(statement, params)

    purged, engine = _purge(_candidates([USER, other], []), _Busy({}), _per_user("auth_error"))
    assert purged == 1
    assert len(engine.used) == 3
    assert "grace_purge_lock_busy" in caplog.text
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]


def test_un_fallo_distinto_del_cerrojo_se_registra_como_error_con_su_tipo(caplog: pytest.LogCaptureFixture) -> None:
    class _Broken(_Connection):
        async def execute(self, statement, params=None):  # noqa: ANN001, ANN201
            if _SHARED_GATE in str(statement):
                raise RuntimeError("roto")
            return await super().execute(statement, params)

    purged, _engine = _purge(_candidates([USER], []), _Broken({}), _per_user("auth_error"))

    assert purged == 0
    errors = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert len(errors) == 1 and "RuntimeError" in errors[0].getMessage()


# --- unlink -----------------------------------------------------------------------------------------------


@pytest.fixture
def _no_audit(monkeypatch: pytest.MonkeyPatch) -> None:
    async def actor(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return None

    monkeypatch.setattr(link_store, "load_audit_actor", actor)
    monkeypatch.setattr(link_store.audit_store, "record", actor)
    monkeypatch.setattr(link_store, "unlinked_entry", lambda actor: None)
    # El diario lee el digest de `app_user`, que esta conexion falsa no tiene; su linea se prueba en
    # `test_lastfm_unlink_journal.py`.
    monkeypatch.setattr(link_store, "stage", actor)


def _unlink_connection(*, has_link: bool) -> _Connection:
    return _Connection(
        {
            "FOR UPDATE": _Result([_Row(lastfm_username_key="x", status="linked")] if has_link else []),
            "DELETE FROM lastfm_link ": _Result([(USER,)] if has_link else []),
            "FOR SHARE": _Result([]),
            "DELETE FROM personalization_readiness": _Result([_Row(published_state="warming", reason_code="warming")]),
        }
    )


def _unlink(connection: _Connection) -> bool:
    store = LastFmLinkStore(_Engine(connection))  # type: ignore[arg-type]
    return asyncio.run(store.unlink(USER, None))


def test_unlink_borra_las_senales_con_el_vinculo_bloqueado_y_antes_de_borrarlo(_no_audit: None) -> None:
    connection = _unlink_connection(has_link=True)
    assert _unlink(connection) is True
    lock = connection.index_of("FOR UPDATE")
    assert lock < connection.index_of("DELETE FROM personalization_signal")
    assert lock < connection.index_of("DELETE FROM lastfm_signal_sync")
    assert connection.index_of("DELETE FROM personalization_signal") < connection.index_of("DELETE FROM lastfm_link ")
    # La readiness se conserva y sólo se adelanta su evaluación; nada se publica como `not_linked`.
    assert "DELETE FROM personalization_readiness" not in " ".join(connection.statements())
    assert connection.index_of("UPDATE personalization_readiness SET next_eval_at") < connection.index_of(
        "DELETE FROM lastfm_link "
    )
    assert connection.notifications() == []


def test_unlink_toma_la_puerta_compartida_y_la_clave_de_usuario_antes_de_bloquear_el_vinculo(_no_audit: None) -> None:
    connection = _unlink_connection(has_link=True)
    _unlink(connection)
    assert connection.index_of(_SHARED_GATE) < connection.index_of(_USER_LOCK) < connection.index_of("FOR UPDATE")


def test_unlink_conserva_mixes_y_recomendaciones_y_purga_loved_antes_de_borrar_el_vinculo(_no_audit: None) -> None:
    connection = _unlink_connection(has_link=True)
    _unlink(connection)
    statements = " ".join(connection.statements())
    for kept in ("DELETE FROM mix ", "DELETE FROM mix_generation_state", "DELETE FROM recommendation_set"):
        assert kept not in statements
    assert connection.index_of("lastfm_loved_purge_user") < connection.index_of("DELETE FROM lastfm_link ")
    assert connection.loved_notifications()


def test_unlink_sin_vinculo_no_purga_loved(_no_audit: None) -> None:
    connection = _unlink_connection(has_link=False)
    _unlink(connection)
    assert "lastfm_loved_purge_user" not in " ".join(connection.statements())


def test_unlink_no_toca_settings(_no_audit: None) -> None:
    connection = _unlink_connection(has_link=True)
    _unlink(connection)
    assert "personalization_settings" not in " ".join(connection.statements())


def test_unlink_sin_vinculo_no_borra_senales_ni_avisa(_no_audit: None) -> None:
    connection = _unlink_connection(has_link=False)
    _unlink(connection)
    assert not any("personalization" in sql or "lastfm_signal_sync" in sql for sql in connection.statements())


# --- revincular otra cuenta -------------------------------------------------------------------------------


async def _take_locks_and_complete(turn: PendingTurn) -> None:
    assert await turn.take_user_locks()
    await turn.complete("Otra", b"sk", 1)


def _relink(previous: _Row | None) -> _Connection:
    connection = _Connection(
        {
            "FOR UPDATE": _Result([previous] if previous is not None else []),
            "DELETE FROM personalization_readiness": _Result([_Row(published_state="warming", reason_code="warming")]),
        }
    )

    async def actor(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return None

    link_store.load_audit_actor, saved = actor, link_store.load_audit_actor
    link_store.audit_store.record, saved_record = actor, link_store.audit_store.record
    link_store.linked_entry, saved_entry = (lambda actor: None), link_store.linked_entry

    async def acquired(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return True

    # `take_user_locks` las toma sin esperar; el SQL real de tomarlas lo cubre la integración.
    link_store.try_acquire_personalization_locks, saved_locks = acquired, link_store.try_acquire_personalization_locks
    try:
        turn = PendingTurn(connection, USER, None, AttendStatus.LOCKED, b"ct", 1)  # type: ignore[arg-type]
        asyncio.run(_take_locks_and_complete(turn))
    finally:
        link_store.try_acquire_personalization_locks = saved_locks
        link_store.load_audit_actor = saved
        link_store.audit_store.record = saved_record
        link_store.linked_entry = saved_entry
    return connection


def test_otra_cuenta_tras_auth_error_borra_las_senales_antes_de_insertar_el_vinculo() -> None:
    connection = _relink(_Row(lastfm_username_key="anterior", status="auth_error"))
    assert connection.index_of("DELETE FROM personalization_readiness") < connection.index_of("INSERT INTO lastfm_link ")
    assert connection.index_of("DELETE FROM personalization_signal") < connection.index_of("INSERT INTO lastfm_link ")
    assert connection.index_of("DELETE FROM lastfm_signal_sync") < connection.index_of("INSERT INTO lastfm_link ")
    assert "personalization_settings" not in " ".join(connection.statements())
    assert connection.notifications()[0]["reason_code"] == "insufficient_signals"


def test_otra_cuenta_tras_auth_error_purga_loved_despues_de_los_mixes() -> None:
    connection = _relink(_Row(lastfm_username_key="anterior", status="auth_error"))
    assert connection.index_of("DELETE FROM recommendation_set") < connection.index_of("lastfm_loved_purge_user")


def test_la_misma_cuenta_tras_auth_error_conserva_todo() -> None:
    connection = _relink(_Row(lastfm_username_key="otra", status="auth_error"))
    assert "lastfm_loved_purge_user" not in " ".join(connection.statements())
    # Vincular sólo adelanta la próxima evaluación; no borra ni toca nada más de las señales.
    touched = [
        sql
        for sql in connection.statements()
        if "personalization" in sql or "lastfm_signal_sync" in sql
    ]
    assert touched == ["UPDATE personalization_readiness SET next_eval_at = now() WHERE user_id = :user_id"]
    assert connection.notifications() == []


# --- el bucle del worker ----------------------------------------------------------------------------------


class _Purger:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[datetime] = []
        self._error = error

    async def purge_expired(self, now: datetime) -> int:
        self.calls.append(now)
        if self._error is not None:
            raise self._error
        return 0


def _reader(purger: _Purger, clock: list[datetime]):  # noqa: ANN202
    from melora.worker.signal_reader import SignalReader

    class _ClosedGate:
        async def state(self):  # noqa: ANN202
            from melora.lastfm.gate import GateState, StopReason

            return GateState(StopReason.SUSPENDED, None, 0)

    return SignalReader(
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        _ClosedGate(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        calls_per_turn=1,
        idle_seconds=1,
        clock=lambda: clock[0],
        purger=purger,
    )


def test_el_bucle_purga_aunque_la_puerta_este_cerrada_y_una_vez_por_intervalo() -> None:
    purger = _Purger()
    clock = [NOW]
    reader = _reader(purger, clock)
    asyncio.run(reader.run_turn())
    asyncio.run(reader.run_turn())
    assert purger.calls == [NOW]
    clock[0] = NOW + PURGE_INTERVAL
    asyncio.run(reader.run_turn())
    assert purger.calls == [NOW, NOW + PURGE_INTERVAL]


def test_un_fallo_de_la_purga_no_detiene_el_turno(caplog: pytest.LogCaptureFixture) -> None:
    purger = _Purger(RuntimeError("secretaccount"))
    reader = _reader(purger, [NOW])
    assert asyncio.run(reader.run_turn()) is False
    assert "secretaccount" not in caplog.text
