"""M24a-6 S1a: `OwnerTransferService` sin base (motor doble que registra el orden de las operaciones).

La integración (índice único real, sesiones, diario) es una pieza aparte.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import pytest
from sqlalchemy.exc import OperationalError

from melora.audit.entry import AuditAction, AuditActor
from melora.identity import account_state_write
from melora.identity import owner_transfer as module
from melora.identity.permission_store import EffectivePermissions, UnknownUserError
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.security_journal.writer import JournalUnavailable as JournalFailure
from melora.platform.security_journal.writer import KindClass

OWNER_ID = uuid.UUID(int=9)  # mayor que el destino: el orden de bloqueo no coincide con actor/destino
ADMIN_ID = uuid.UUID(int=2)
LISTENER_ID = uuid.UUID(int=3)
UNKNOWN_ID = uuid.UUID(int=77)
SESSION_ID = uuid.UUID(int=99)
TARGET_SESSIONS = [uuid.UUID(int=200 + n) for n in range(2)]
DIGEST = "ab" * 32


def _row(user_id: uuid.UUID, role: Role, status: str = "active") -> dict:
    return {"id": user_id, "role": role.value, "status": status, "display_name": f"User{user_id.int}"}


class _Result:
    def __init__(self, row: dict | None = None, rows: list[dict] | None = None, scalar: object = None) -> None:
        self._row = row
        self._rows = rows or []
        self._scalar = scalar

    def mappings(self) -> "_Result":
        return self

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self._rows)

    def first(self) -> dict | None:
        return self._row

    def scalar_one(self) -> object:
        return self._scalar


class _Connection:
    def __init__(self, engine: "_Engine") -> None:
        self._engine = engine

    @asynccontextmanager
    async def begin(self):  # type: ignore[no-untyped-def]
        self._engine.order.append("begin")
        try:
            yield self
        except BaseException:
            self._engine.order.append("rollback")
            raise
        self._engine.order.append("commit")

    async def execute(self, statement, params=None):  # type: ignore[no-untyped-def]
        if self._engine.down:
            raise OperationalError("SELECT", {}, OSError("caida"))
        if statement is module._LOCK_USER_SQL:
            self._engine.order.append("lock")
            self._engine.locked.append(params["user_id"])
            return _Result(self._engine.rows.get(params["user_id"]))
        if statement is account_state_write.UPDATE_ROLE_SQL:
            self._engine.order.append(f"set_role:{params['role']}:{params['user_id'].int}")
            self._engine.rows[params["user_id"]]["role"] = params["role"]
            return _Result()
        if statement is module._REVOKE_SESSIONS_SQL:
            self._engine.order.append(f"revoke_sessions:{params['user_id'].int}:{params['reason']}")
            return _Result(rows=[{"id": sid} for sid in TARGET_SESSIONS])
        if statement is module._REVOKE_REFRESH_TOKENS_SQL:
            self._engine.order.append(f"revoke_refresh:{params['user_id'].int}")
            return _Result()
        if statement is module._READ_DIGEST_HEX_SQL:
            self._engine.order.append("read_digest")
            return _Result(scalar=self._engine.digest)
        raise AssertionError("sentencia inesperada")


class _Engine:
    def __init__(self) -> None:
        self.order: list[str] = []
        self.locked: list[uuid.UUID] = []
        self.down = False
        self.digest: str | None = DIGEST
        self.rows = {
            OWNER_ID: _row(OWNER_ID, Role.OWNER),
            ADMIN_ID: _row(ADMIN_ID, Role.ADMIN),
            LISTENER_ID: _row(LISTENER_ID, Role.LISTENER),
        }

    @asynccontextmanager
    async def connect(self):  # type: ignore[no-untyped-def]
        self.order.append("connect")
        yield _Connection(self)


class _Store:
    def __init__(self) -> None:
        self.unknown = False
        self.permissions: frozenset[Permission] | None = None

    async def load(self, user_id, role, *, connection=None):  # type: ignore[no-untyped-def]
        if self.unknown:
            raise UnknownUserError(user_id)
        permissions = ROLE_PACKAGES[role] if self.permissions is None else self.permissions
        return EffectivePermissions(permissions=permissions, version=1)


class _Harness:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.engine = _Engine()
        self.store = _Store()
        self.journal_down = False
        self.journal_raises = False
        self.flush_fails = False
        self.recorded: list = []
        self.staged: list[tuple] = []
        self.revoked_invitations: list[dict] = []
        self.permissions_notified: list[uuid.UUID] = []
        self.sessions_notified: tuple | None = None

        def preflight(klass: KindClass):  # type: ignore[no-untyped-def]
            self.engine.order.append(f"preflight:{klass.name}")
            if self.journal_raises:
                raise JournalFailure("llavero")
            return JournalFailure("diario") if self.journal_down else None

        async def flush() -> None:
            self.engine.order.append("flush")
            if self.flush_fails:
                raise RuntimeError("disco")

        async def fake_actor(connection, *, user_id, session_id):  # type: ignore[no-untyped-def]
            # Como la real: lee el rol que la base tiene en ese momento, que cambia con el UPDATE.
            current_role = Role(self.engine.rows[user_id]["role"])
            return AuditActor.user(user_id=user_id, display_name="Actor", role=current_role, session_id=session_id)

        async def fake_reset_revoke(connection, *, user_id, actor):  # type: ignore[no-untyped-def]
            self.engine.order.append(f"reset_revoke:{user_id.int}")
            return 0

        async def fake_invitation_revoke(connection, **kwargs):  # type: ignore[no-untyped-def]
            self.engine.order.append("invitation_revoke")
            self.revoked_invitations.append(kwargs)
            return 0

        async def fake_record(connection, entry):  # type: ignore[no-untyped-def]
            self.engine.order.append("record")
            self.recorded.append(entry)

        async def fake_permissions_notify(connection, user_id):  # type: ignore[no-untyped-def]
            self.engine.order.append(f"notify_permissions:{user_id.int}")
            self.permissions_notified.append(user_id)

        async def fake_sessions_notify(connection, user_id, session_ids, reason_code):  # type: ignore[no-untyped-def]
            self.engine.order.append("notify_sessions")
            self.sessions_notified = (user_id, list(session_ids), reason_code)

        async def fake_stage(connection, kind, payload, user_id=None, **_):  # type: ignore[no-untyped-def]
            self.engine.order.append("stage")
            self.staged.append((kind, dict(payload), user_id))
            return 1

        monkeypatch.setattr(module, "load_audit_actor", fake_actor)
        monkeypatch.setattr(module, "revoke_credential_resets_on_or_issued_by", fake_reset_revoke)
        monkeypatch.setattr(module, "revoke_invitations_issuer_cannot_offer", fake_invitation_revoke)
        monkeypatch.setattr(module, "record", fake_record)
        monkeypatch.setattr(module, "notify_permissions_changed", fake_permissions_notify)
        monkeypatch.setattr(module, "notify_sessions_revoked", fake_sessions_notify)
        monkeypatch.setattr(module, "stage", fake_stage)
        self.service = module.OwnerTransferService(
            engine=self.engine,  # type: ignore[arg-type]
            permission_store=self.store,  # type: ignore[arg-type]
            journal_preflight=preflight,
            journal_flush=flush,
        )

    async def transfer(self, actor_id: uuid.UUID, target_id: uuid.UUID):  # type: ignore[no-untyped-def]
        return await self.service.transfer(actor_id=actor_id, session_id=SESSION_ID, target_id=target_id)


async def test_traspasa_en_el_orden_de_la_spec_y_vacia_tras_el_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    result = await harness.transfer(OWNER_ID, ADMIN_ID)

    assert result == module.OwnerTransferred()
    assert harness.engine.order == [
        "preflight:EXPANSIVE", "connect", "begin", "lock", "lock",
        f"set_role:admin:{OWNER_ID.int}", f"set_role:owner:{ADMIN_ID.int}",
        f"revoke_sessions:{ADMIN_ID.int}:owner_transferred", f"revoke_refresh:{ADMIN_ID.int}",
        f"reset_revoke:{OWNER_ID.int}", f"reset_revoke:{ADMIN_ID.int}", "invitation_revoke",
        "record", "read_digest", "stage",
        f"notify_permissions:{OWNER_ID.int}", f"notify_permissions:{ADMIN_ID.int}", "notify_sessions",
        "commit", "flush",
    ]


async def test_el_actor_auditado_es_owner_aunque_el_traspaso_lo_degrade(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    await harness.transfer(OWNER_ID, ADMIN_ID)

    assert harness.recorded[0].actor.role is Role.OWNER
    assert harness.engine.rows[OWNER_ID]["role"] == Role.ADMIN.value  # el UPDATE sí se aplicó


async def test_un_destino_sin_digest_falla_y_no_deja_diario(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    harness.engine.digest = None

    with pytest.raises(ValueError):
        await harness.transfer(OWNER_ID, ADMIN_ID)
    assert harness.staged == []
    assert "rollback" in harness.engine.order
    assert "flush" not in harness.engine.order


async def test_degrada_al_owner_antes_de_promover_al_destino(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    await harness.transfer(OWNER_ID, ADMIN_ID)

    order = harness.engine.order
    demote = order.index(f"set_role:admin:{OWNER_ID.int}")
    promote = order.index(f"set_role:owner:{ADMIN_ID.int}")
    assert demote < promote


async def test_bloquea_las_dos_filas_en_orden_de_id(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    await harness.transfer(OWNER_ID, ADMIN_ID)
    assert harness.engine.locked == sorted([OWNER_ID, ADMIN_ID])
    assert harness.engine.locked[0] == ADMIN_ID  # el destino primero aunque el actor sea otro


async def test_audita_diario_y_avisos(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    await harness.transfer(OWNER_ID, ADMIN_ID)

    entry = harness.recorded[0]
    assert entry.action is AuditAction.OWNER_TRANSFER
    assert entry.actor.session_id == SESSION_ID
    assert entry.target_user.user_id == ADMIN_ID
    # Sujeto: el saliente; payload: el digest del entrante.
    assert harness.staged == [("owner_transferred", {"to_digest": DIGEST}, OWNER_ID)]
    assert harness.sessions_notified == (ADMIN_ID, TARGET_SESSIONS, module.REVOKE_REASON_OWNER_TRANSFERRED)
    assert harness.permissions_notified == [OWNER_ID, ADMIN_ID]


async def test_las_invitaciones_se_revisan_para_el_saliente_ya_degradado(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    await harness.transfer(OWNER_ID, ADMIN_ID)

    call = harness.revoked_invitations[0]
    assert call["issuer_id"] == OWNER_ID
    assert call["issuer_role"] is Role.ADMIN
    assert call["issuer_status"] == "active"


async def test_la_clase_del_motivo_de_sesion_esta_en_el_conjunto_cerrado() -> None:
    from melora.identity.account_events_notify import SESSION_REVOKED_REASON_CODES

    assert module.REVOKE_REASON_OWNER_TRANSFERRED in SESSION_REVOKED_REASON_CODES


@pytest.mark.parametrize("raises", [False, True])
async def test_diario_caido_no_abre_la_transaccion(monkeypatch: pytest.MonkeyPatch, raises: bool) -> None:
    harness = _Harness(monkeypatch)
    harness.journal_down = not raises
    harness.journal_raises = raises

    assert await harness.transfer(OWNER_ID, ADMIN_ID) == module.JournalUnavailable()
    assert harness.engine.order == ["preflight:EXPANSIVE"]


async def _assert_untouched(harness: _Harness) -> None:
    assert not any(step.startswith("set_role") for step in harness.engine.order)
    assert harness.recorded == [] and harness.staged == []
    assert "flush" not in harness.engine.order


async def test_solo_el_owner_puede(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    harness.engine.rows[OWNER_ID] = _row(OWNER_ID, Role.ADMIN)
    assert await harness.transfer(OWNER_ID, ADMIN_ID) == module.NotOwner()
    await _assert_untouched(harness)


async def test_un_owner_desactivado_o_inexistente_no_puede(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    harness.engine.rows[OWNER_ID] = _row(OWNER_ID, Role.OWNER, "disabled")
    assert await harness.transfer(OWNER_ID, ADMIN_ID) == module.NotOwner()
    assert await harness.transfer(UNKNOWN_ID, ADMIN_ID) == module.NotOwner()


async def test_owner_sin_el_permiso_o_desconocido_para_el_almacen(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    harness.store.permissions = frozenset()
    assert await harness.transfer(OWNER_ID, ADMIN_ID) == module.NotOwner()
    harness.store.permissions = None
    harness.store.unknown = True
    assert await harness.transfer(OWNER_ID, ADMIN_ID) == module.NotOwner()
    await _assert_untouched(harness)


async def test_destino_inexistente(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    assert await harness.transfer(OWNER_ID, UNKNOWN_ID) == module.TargetNotFound()
    await _assert_untouched(harness)


async def test_destino_es_el_propio_actor(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    assert await harness.transfer(OWNER_ID, OWNER_ID) == module.TargetIsSelf()
    await _assert_untouched(harness)


async def test_destino_listener(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    assert await harness.transfer(OWNER_ID, LISTENER_ID) == module.TargetNotActiveAdmin()
    await _assert_untouched(harness)


async def test_destino_admin_desactivado(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    harness.engine.rows[ADMIN_ID] = _row(ADMIN_ID, Role.ADMIN, "disabled")
    assert await harness.transfer(OWNER_ID, ADMIN_ID) == module.TargetNotActiveAdmin()
    await _assert_untouched(harness)


async def test_base_caida_se_traduce(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    harness.engine.down = True
    with pytest.raises(DatabaseUnavailableError):
        await harness.transfer(OWNER_ID, ADMIN_ID)


async def test_fallo_del_vaciado_no_deshace_el_traspaso(monkeypatch: pytest.MonkeyPatch) -> None:
    harness = _Harness(monkeypatch)
    harness.flush_fails = True
    assert await harness.transfer(OWNER_ID, ADMIN_ID) == module.OwnerTransferred()
    assert "commit" in harness.engine.order
