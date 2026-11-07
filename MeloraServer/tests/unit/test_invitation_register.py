"""S5a: `InvitationRegisterService` con dobles (M24a-3, ADR-0039 §2, N2/N4/N5)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

from melora.audit.entry import (
    ActorKind,
    AuditAction,
    AuditResourceType,
    ChangeSummary,
    InvitationRevokeCause,
)
from melora.identity import invitation_register
from melora.identity.invitation_register import (
    InvitationInvalid,
    InvitationRegisterService,
    JournalUnavailableForRegister,
    PasswordPolicyRejected,
    RateLimited,
    Registered,
    UsernameInvalid,
    UsernameTaken,
)
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.platform.errors import DatabaseUnavailableError

NOW = datetime(2026, 11, 7, 12, 0, tzinfo=timezone.utc)
CODE = "0123456789ABCDEFGHJKMNPQRS"
PASSWORD = "correcto caballo bateria grapa 91"
ADMIN_PERMISSIONS = ROLE_PACKAGES[Role.ADMIN]


class _Result:
    def __init__(self, row: dict[str, object] | None) -> None:
        self._row = row

    def mappings(self) -> "_Result":
        return self

    def first(self) -> dict[str, object] | None:
        return self._row


class _Engine:
    """Despacha por el texto de la sentencia; anota el orden y cómo acabó la transacción."""

    def __init__(self, invitation: dict | None, redeem_rows: int = 1, insert_error: bool = False) -> None:
        self.invitation = invitation
        self.redeem_rows = redeem_rows
        self.insert_error = insert_error
        self.issuer = {"status": "active", "role": "admin"}
        self.statements: list[str] = []
        self.connected = 0
        self.outcome: str | None = None
        self.insert_params: dict | None = None
        self.redeem_params: dict | None = None
        self.fail_connect: Exception | None = None
        self.outcomes: list[str] = []
        self.failed_attempts = 0
        self.fail_count_statement = False
        self.revoke_params: dict | None = None
        self.reserve_params: dict | None = None
        self.reserve_rows = 1  # 0 = la reserva no devuelve fila
        self.reserve_error = False
        self.fail_revoke_statement = False
        self.revoked = False  # `revoked_at` ya puesto por la autorrevocación (o antes)
        self.already_redeemed = False  # `uses >= max_uses` en la fila real
        # Cambios que ocurren entre la lectura sin bloqueo y el bloqueo (otro canje, revocación, caducidad).
        self.locked_changes: dict[str, object] = {}

    @asynccontextmanager
    async def connect(self):
        if self.fail_connect is not None:
            raise self.fail_connect
        self.connected += 1
        engine = self

        class _Begin:
            async def __aenter__(self) -> None:
                return None

            async def __aexit__(self, exc_type, exc, tb) -> None:
                engine.outcome = "rollback" if exc_type else "commit"
                engine.outcomes.append(engine.outcome)

        class _Connection:
            def begin(self) -> _Begin:
                return _Begin()

            async def execute(self, statement: object, params: dict | None = None) -> _Result:
                sql = str(statement)
                engine.statements.append(sql)
                if sql.startswith("SELECT id, created_by_user_id, offered_role"):
                    return _Result(engine.invitation)
                if "FROM app_user" in sql:
                    return _Result(engine.issuer)
                if "FOR UPDATE" in sql:
                    if engine.invitation is None:
                        return _Result(None)
                    # `live` lo calcula la base (`expires_at > now()`); aquí, contra el reloj del doble.
                    locked = {**engine.invitation, **engine.locked_changes}
                    locked["live"] = locked["expires_at"] > NOW
                    return _Result(locked)
                if sql.startswith("INSERT INTO app_user"):
                    if engine.insert_error:
                        raise IntegrityError("INSERT", {}, Exception("ux_app_user_username"))
                    engine.insert_params = params
                    return _Result(None)
                if sql.startswith("UPDATE invitation SET failed_attempts") and "failed_attempts <" in sql:
                    # R1a: la reserva; como PostgreSQL, sin fila cuando el contador ya está en el tope.
                    if engine.reserve_error:
                        raise OperationalError("UPDATE", {"code_hash": "x"}, Exception("caida"))
                    engine.reserve_params = params
                    if engine.reserve_rows == 0 or engine.failed_attempts >= params["max_failed_attempts"]:
                        return _Result(None)
                    engine.failed_attempts += 1
                    return _Result(
                        {"failed_attempts": engine.failed_attempts, "offered_role": "listener"}
                    )
                if sql.startswith("UPDATE invitation SET failed_attempts"):
                    if engine.fail_count_statement:
                        raise OperationalError("UPDATE", {"code_hash": "x"}, Exception("caida"))
                    engine.failed_attempts += 1
                    return _Result(
                        {"failed_attempts": engine.failed_attempts, "offered_role": "listener"}
                    )
                if sql.startswith("UPDATE invitation SET revoked_at"):
                    if engine.fail_revoke_statement:
                        raise OperationalError("UPDATE", {"code_hash": "x"}, Exception("caida"))
                    engine.revoke_params = params
                    # Como PostgreSQL: la fila sólo sale si la sentencia lo permite y el estado lo cumple.
                    if engine.revoked:
                        return _Result(None)
                    if "uses < max_uses" in sql and engine.already_redeemed:
                        return _Result(None)
                    if (
                        "failed_attempts >= :max_failed_attempts" in sql
                        and engine.failed_attempts < params["max_failed_attempts"]
                    ):
                        return _Result(None)
                    engine.revoked = True
                    return _Result({"offered_role": "listener"})
                if sql.startswith("UPDATE invitation"):
                    engine.redeem_params = params
                    if engine.redeem_rows and "failed_attempts = failed_attempts - 1" in sql:
                        engine.failed_attempts -= 1
                    return _Result({"offered_role": "listener"} if engine.redeem_rows else None)
                raise AssertionError(sql)

        yield _Connection()


class _PermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: object, role: Role, *, connection: object = None) -> SimpleNamespace:
        return SimpleNamespace(permissions=self._permissions)


class _Hasher:
    def __init__(self) -> None:
        self.calls = 0

    async def hash(self, password: str) -> str:
        self.calls += 1
        return "$argon2id$fake"


def _invitation(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "id": uuid4(),
        "created_by_user_id": uuid4(),
        "offered_role": "listener",
        "max_uses": 1,
        "uses": 0,
        "revoked_at": None,
        "expires_at": NOW + timedelta(days=1),
    }
    row.update(overrides)
    return row


@pytest.fixture
def audit_entries(monkeypatch: pytest.MonkeyPatch) -> list:
    entries: list = []

    async def fake_record(connection: object, entry: object) -> None:
        entries.append(entry)

    monkeypatch.setattr(invitation_register, "record", fake_record)
    monkeypatch.setattr(invitation_register, "compute_subject_digest", lambda keyring, user_id: b"d" * 32)
    return entries


def _service(
    engine: _Engine,
    *,
    permissions: frozenset[Permission] = ADMIN_PERMISSIONS,
    journal_failure: Exception | None = None,
    hasher: _Hasher | None = None,
    limiter: RefreshSessionRateLimiter | None = None,
    max_failed_attempts: int = 10,
) -> tuple[InvitationRegisterService, _Hasher, list]:
    hasher = hasher or _Hasher()
    # Cupo holgado por defecto: las pruebas que no hablan del cupo no lo tocan.
    limiter = limiter or RefreshSessionRateLimiter(limit_per_minute=1000, window_seconds=3600.0)
    preflights: list = []

    def preflight(klass: object) -> Exception | None:
        preflights.append(klass)
        return journal_failure

    service = InvitationRegisterService(
        engine=engine,  # type: ignore[arg-type]
        permission_store=_PermissionStore(permissions),  # type: ignore[arg-type]
        journal_preflight=preflight,  # type: ignore[arg-type]
        keyring_provider=lambda: SimpleNamespace(active_version=3),  # type: ignore[arg-type,return-value]
        hasher=hasher,  # type: ignore[arg-type]
        instance_name="Casa",
        unredeemable_hit=limiter.hit,
        max_failed_attempts=max_failed_attempts,
        clock=lambda: NOW,
    )
    return service, hasher, preflights


async def _register(
    service: InvitationRegisterService,
    *,
    code: str = CODE,
    username: str = "nuevo",
    password: str = PASSWORD,
    client_key: str = "10.0.0.1",
):
    return await service.register(raw_code=code, username=username, password=password, client_key=client_key)


# --- diario ---------------------------------------------------------------------------------------------------


async def test_diario_caido_no_toca_la_base(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    service, hasher, preflights = _service(engine, journal_failure=RuntimeError("sin diario"))
    assert await _register(service) == JournalUnavailableForRegister()
    assert engine.connected == 0
    assert hasher.calls == 0
    assert len(preflights) == 1


async def test_diario_que_lanza_cuenta_como_caido(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    service, _, _ = _service(engine)

    def boom(klass: object) -> None:
        raise RuntimeError("llavero")

    service._journal_preflight = boom  # type: ignore[assignment]
    assert await _register(service) == JournalUnavailableForRegister()
    assert engine.connected == 0


# --- código no canjeable: sin Argon2 (N2) ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "invitation",
    [
        None,
        _invitation(expires_at=NOW),
        _invitation(expires_at=NOW - timedelta(seconds=1)),
        _invitation(revoked_at=NOW - timedelta(hours=1)),
        _invitation(uses=1),
    ],
)
async def test_codigo_no_canjeable_es_invalido_sin_argon2(invitation, audit_entries: list) -> None:
    engine = _Engine(invitation)
    service, hasher, _ = _service(engine)
    assert await _register(service) == InvitationInvalid()
    assert hasher.calls == 0
    assert engine.insert_params is None


@pytest.mark.parametrize("garbage", ["", "abc", "U" * 26, "é" * 26, "A" * 600])
async def test_codigo_basura_no_consulta_ni_hashea(garbage: str, audit_entries: list) -> None:
    engine = _Engine(_invitation())
    service, hasher, _ = _service(engine)
    assert await _register(service, code=garbage) == InvitationInvalid()
    assert engine.connected == 0
    assert hasher.calls == 0


# --- validación sólo con código canjeable, sin Argon2 --------------------------------------------------------


async def test_usuario_invalido_sin_argon2(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    service, hasher, _ = _service(engine)
    result = await _register(service, username="con espacio")
    assert isinstance(result, UsernameInvalid)
    assert hasher.calls == 0
    assert engine.insert_params is None


async def test_politica_rechazada_sin_argon2(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    service, hasher, _ = _service(engine)
    result = await _register(service, password="corta")
    assert isinstance(result, PasswordPolicyRejected)
    assert result.reason
    assert "corta" not in result.reason
    assert hasher.calls == 0
    assert engine.insert_params is None


async def test_validacion_no_se_ejecuta_con_codigo_invalido(audit_entries: list) -> None:
    engine = _Engine(None)
    service, hasher, _ = _service(engine)
    assert await _register(service, username="con espacio", password="corta") == InvitationInvalid()
    assert hasher.calls == 0


# --- transacción -------------------------------------------------------------------------------------------


async def test_a4_falso_bajo_bloqueo_no_inserta(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    service, hasher, _ = _service(engine)
    # El emisor pierde el permiso entre la lectura sin bloqueo y el bloqueo.
    loads = {"n": 0}

    async def load(user_id: object, role: Role, *, connection: object = None) -> SimpleNamespace:
        loads["n"] += 1
        permissions = ADMIN_PERMISSIONS if loads["n"] == 1 else ADMIN_PERMISSIONS - {Permission.INVITATIONS_MANAGE}
        return SimpleNamespace(permissions=permissions)

    service._permission_store.load = load  # type: ignore[method-assign,attr-defined]
    assert await _register(service) == InvitationInvalid()
    assert loads["n"] == 2
    assert engine.insert_params is None
    assert engine.outcome == "rollback"
    assert audit_entries == []


async def test_emisor_desactivado_bajo_bloqueo(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    engine.issuer = {"status": "disabled", "role": "admin"}
    service, _, _ = _service(engine)
    assert await _register(service) == InvitationInvalid()
    assert engine.insert_params is None


async def test_emisor_cambiado_bajo_bloqueo(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    service, _, _ = _service(engine)
    original = engine.invitation
    assert original is not None
    # La fila bloqueada ya no es del emisor leído antes del bloqueo.
    calls = {"n": 0}
    real_connect = engine.connect

    @asynccontextmanager
    async def connect():
        calls["n"] += 1
        if calls["n"] == 2:
            engine.invitation = {**original, "created_by_user_id": uuid4()}
        async with real_connect() as connection:
            yield connection

    engine.connect = connect  # type: ignore[method-assign]
    assert await _register(service) == InvitationInvalid()
    assert engine.insert_params is None


@pytest.mark.parametrize(
    "change",
    [
        {"uses": 1},
        {"revoked_at": NOW - timedelta(seconds=1)},
        {"expires_at": NOW - timedelta(seconds=1)},
    ],
    ids=["usada", "revocada", "caducada"],
)
async def test_invitacion_ya_no_canjeable_bajo_bloqueo_no_inserta_ni_revela_el_nombre(
    change: dict, audit_entries: list
) -> None:
    # El INSERT chocaría con un nombre existente; aun así no debe llegar a ejecutarse (oráculo de nombres).
    engine = _Engine(_invitation(), insert_error=True)
    engine.locked_changes = change
    service, _, _ = _service(engine)
    assert await _register(service) == InvitationInvalid()
    assert engine.insert_params is None
    assert not any(sql.startswith("INSERT INTO app_user") for sql in engine.statements)
    assert engine.redeem_params is None
    assert engine.outcome == "rollback"
    assert audit_entries == []


def test_las_sentencias_de_vigencia_usan_el_reloj_de_la_base() -> None:
    for statement in (
        invitation_register._REDEEM_SQL,
        invitation_register._RESERVE_ATTEMPT_SQL,
        invitation_register._COUNT_FAILURE_SQL,
    ):
        sql = str(statement)
        assert "expires_at > now()" in sql
        assert "expires_at > :now" not in sql
    assert "expires_at > now() AS live" in str(invitation_register._LOCK_INVITATION_SQL)


async def test_update_sin_filas_es_carrera_perdida_y_deshace_el_alta(audit_entries: list) -> None:
    engine = _Engine(_invitation(), redeem_rows=0)
    service, _, _ = _service(engine)
    assert await _register(service) == InvitationInvalid()
    assert engine.insert_params is not None  # el alta iba antes del UPDATE (FK no diferible)
    assert engine.outcome == "rollback"
    assert audit_entries == []


async def test_nombre_repetido_no_consume_la_invitacion(audit_entries: list) -> None:
    engine = _Engine(_invitation(), insert_error=True)
    service, _, _ = _service(engine)
    assert await _register(service) == UsernameTaken()
    assert engine.redeem_params is None
    # la reserva, la del canje deshecho y el intento de autorrevocación (R5), que no encuentra fila
    assert engine.outcomes == ["commit", "rollback", "commit"]
    assert audit_entries == []


async def test_exito_crea_con_rol_ofrecido_digest_y_auditoria(audit_entries: list) -> None:
    invitation = _invitation(offered_role="listener")
    engine = _Engine(invitation)
    service, hasher, _ = _service(engine)

    result = await _register(service)

    assert isinstance(result, Registered)
    assert result.username == "nuevo"
    assert result.role is Role.LISTENER
    assert hasher.calls == 1
    assert engine.outcome == "commit"
    # Orden de bloqueo N5: emisor primero, invitación después; alta antes del UPDATE.
    # Los dos primeros son la lectura sin bloqueo (invitación y emisor para A4); el tercero, la reserva R1a.
    assert "FOR UPDATE" not in engine.statements[1]
    assert engine.statements[2].startswith("UPDATE invitation SET failed_attempts = failed_attempts + 1")
    assert "app_user" in engine.statements[3] and "FOR UPDATE" in engine.statements[3]
    assert "FROM invitation WHERE id" in engine.statements[4]
    assert engine.statements[5].startswith("INSERT INTO app_user")
    assert engine.statements[6].startswith("UPDATE invitation")
    # R1a: el canje devuelve la reserva en la misma sentencia que lo consume.
    assert "failed_attempts = failed_attempts - 1" in engine.statements[6]
    assert engine.failed_attempts == 0
    assert engine.outcomes == ["commit", "commit"]  # reserva, canje

    params = engine.insert_params
    assert params is not None
    assert params["id"] == result.user_id
    assert params["role"] == "listener"
    assert params["status"] == "active"
    assert params["email"] is None
    assert params["display_name"] == "nuevo"
    assert params["password_hash"] == "$argon2id$fake"
    assert params["subject_digest"] == b"d" * 32
    assert params["digest_key_version"] == 3
    assert engine.redeem_params is not None
    assert engine.redeem_params["user_id"] == result.user_id

    assert len(audit_entries) == 1
    entry = audit_entries[0]
    assert entry.action is AuditAction.INVITATIONS_REDEEM
    assert entry.actor.user_id == result.user_id
    assert entry.target_user.user_id == result.user_id
    assert entry.resource.type is AuditResourceType.INVITE
    assert entry.resource.id == invitation["id"]
    rendered = repr(entry)
    assert CODE not in rendered
    assert PASSWORD not in rendered
    assert "argon2" not in rendered


async def test_exito_con_invitacion_admin_de_owner(audit_entries: list) -> None:
    engine = _Engine(_invitation(offered_role="admin"))
    engine.issuer = {"status": "active", "role": "owner"}
    service, _, _ = _service(engine, permissions=ROLE_PACKAGES[Role.OWNER])
    result = await _register(service)
    assert isinstance(result, Registered)
    assert result.role is Role.ADMIN
    assert engine.insert_params is not None
    assert engine.insert_params["role"] == "admin"


async def test_codigo_con_guiones_y_minusculas_vale(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    service, _, _ = _service(engine)
    result = await _register(service, code="0123-4567-89ab-cdef-ghjk-mnpq-rs")
    assert isinstance(result, Registered)


# --- cupo por IP (N2, S6a) ---------------------------------------------------------------------------------


def _limiter(limit: int) -> RefreshSessionRateLimiter:
    return RefreshSessionRateLimiter(limit_per_minute=limit, window_seconds=3600.0)


async def test_sexto_intento_con_codigo_inexistente_es_rate_limited(audit_entries: list) -> None:
    service, hasher, _ = _service(_Engine(None), limiter=_limiter(5))

    for _ in range(5):
        assert await _register(service) == InvitationInvalid()
    result = await _register(service)

    assert isinstance(result, RateLimited)
    assert 0 < result.retry_after_seconds <= 3600
    assert hasher.calls == 0


async def test_codigo_basura_tambien_cuenta(audit_entries: list) -> None:
    service, _, _ = _service(_Engine(None), limiter=_limiter(1))

    assert await _register(service, code="abc") == InvitationInvalid()
    assert isinstance(await _register(service, code="abc"), RateLimited)


@pytest.mark.parametrize(
    "case",
    ["caducado", "revocado", "usado", "emisor_sin_a4", "emisor_desactivado"],
)
async def test_codigo_no_canjeable_no_exime_y_cuenta(case: str, audit_entries: list) -> None:
    invitation = {
        "caducado": _invitation(expires_at=NOW - timedelta(seconds=1)),
        "revocado": _invitation(revoked_at=NOW - timedelta(hours=1)),
        "usado": _invitation(uses=1),
    }.get(case, _invitation())
    engine = _Engine(invitation)
    permissions = ADMIN_PERMISSIONS
    if case == "emisor_sin_a4":
        permissions = ADMIN_PERMISSIONS - {Permission.INVITATIONS_MANAGE}
    if case == "emisor_desactivado":
        engine.issuer = {"status": "disabled", "role": "admin"}
    service, hasher, _ = _service(engine, permissions=permissions, limiter=_limiter(1))

    assert await _register(service) == InvitationInvalid()
    assert isinstance(await _register(service), RateLimited)
    assert hasher.calls == 0
    assert engine.insert_params is None


async def test_con_el_cupo_agotado_un_codigo_canjeable_pasa_y_no_consume(audit_entries: list) -> None:
    engine = _Engine(None)
    limiter = _limiter(1)
    service, _, _ = _service(engine, limiter=limiter)
    assert await _register(service) == InvitationInvalid()
    assert isinstance(await _register(service), RateLimited)

    engine.invitation = _invitation()
    result = await _register(service)

    assert isinstance(result, Registered)
    # No tocó el cupo: el siguiente intento no canjeable sigue limitado, con la misma cuenta.
    engine.invitation = None
    assert isinstance(await _register(service), RateLimited)


async def test_otra_ip_no_se_ve_afectada(audit_entries: list) -> None:
    service, _, _ = _service(_Engine(None), limiter=_limiter(1))
    assert await _register(service, client_key="10.0.0.1") == InvitationInvalid()
    assert isinstance(await _register(service, client_key="10.0.0.1"), RateLimited)

    assert await _register(service, client_key="10.0.0.2") == InvitationInvalid()


async def test_el_diario_caido_va_antes_del_cupo(audit_entries: list) -> None:
    limiter = _limiter(1)
    service, _, _ = _service(_Engine(None), journal_failure=RuntimeError("x"), limiter=limiter)
    for _ in range(3):
        assert await _register(service) == JournalUnavailableForRegister()
    assert limiter.hit("10.0.0.1")[0] is True  # el cupo sigue intacto


# --- tope de fallos por código (N2, S6b) ---------------------------------------------------------------------


async def test_politica_rechazada_incrementa_en_transaccion_propia(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    service, _, _ = _service(engine)
    assert isinstance(await _register(service, password="corta"), PasswordPolicyRejected)
    assert engine.failed_attempts == 1
    assert engine.outcomes == ["commit"]
    assert audit_entries == []


async def test_nombre_repetido_incrementa_despues_del_rollback(audit_entries: list) -> None:
    engine = _Engine(_invitation(), insert_error=True)
    service, _, _ = _service(engine)
    assert await _register(service) == UsernameTaken()
    assert engine.failed_attempts == 1  # sólo el de la reserva: no se suma un segundo
    # reserva, canje deshecho y el intento de autorrevocación (R5: relee el contador real, sin fila: no llega al tope)
    assert engine.outcomes == ["commit", "rollback", "commit"]
    assert engine.revoked is False
    assert sum("failed_attempts + 1" in s for s in engine.statements) == 1


async def test_nombre_invalido_no_incrementa(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    service, _, _ = _service(engine)
    assert isinstance(await _register(service, username="con espacio"), UsernameInvalid)
    assert engine.failed_attempts == 0
    assert engine.outcomes == []


async def test_codigo_no_canjeable_no_toca_la_fila(audit_entries: list) -> None:
    engine = _Engine(_invitation(revoked_at=NOW - timedelta(hours=1)))
    service, _, _ = _service(engine)
    assert await _register(service, password="corta") == InvitationInvalid()
    assert engine.failed_attempts == 0


async def test_decimo_fallo_revoca_y_audita_con_actor_system(audit_entries: list) -> None:
    invitation = _invitation()
    engine = _Engine(invitation)
    service, _, _ = _service(engine)

    for _ in range(9):
        assert isinstance(await _register(service, password="corta"), PasswordPolicyRejected)
    assert engine.revoke_params is None
    assert audit_entries == []

    assert isinstance(await _register(service, password="corta"), PasswordPolicyRejected)
    assert engine.revoke_params == {"invitation_id": invitation["id"], "max_failed_attempts": 10}
    assert len(audit_entries) == 1
    entry = audit_entries[0]
    assert entry.action is AuditAction.INVITATIONS_REVOKE
    assert entry.actor.kind is ActorKind.SYSTEM
    assert entry.resource.type is AuditResourceType.INVITE
    assert entry.resource.id == invitation["id"]
    assert entry.change_summary == ChangeSummary.invitation_revoked(
        Role.LISTENER, InvitationRevokeCause.FAILED_ATTEMPTS
    )


async def test_tope_configurado_a_tres_revoca_al_tercero(audit_entries: list) -> None:
    engine = _Engine(_invitation(), insert_error=True)
    service, _, _ = _service(engine, max_failed_attempts=3)
    for _ in range(2):
        assert await _register(service) == UsernameTaken()
    assert audit_entries == []
    assert await _register(service) == UsernameTaken()
    assert len(audit_entries) == 1
    assert audit_entries[0].action is AuditAction.INVITATIONS_REVOKE


async def test_fallo_de_la_base_al_contar_devuelve_el_resultado_original(
    audit_entries: list, caplog: pytest.LogCaptureFixture
) -> None:
    engine = _Engine(_invitation())
    engine.fail_count_statement = True
    service, _, _ = _service(engine)
    with caplog.at_level("WARNING"):
        assert isinstance(await _register(service, password="corta"), PasswordPolicyRejected)
    assert "password" not in caplog.text and "code_hash" not in caplog.text
    assert any(record.levelname == "WARNING" for record in caplog.records)


async def test_fallo_de_la_base_al_revocar_devuelve_nombre_repetido(
    audit_entries: list, caplog: pytest.LogCaptureFixture
) -> None:
    engine = _Engine(_invitation(), insert_error=True)
    engine.fail_revoke_statement = True
    service, _, _ = _service(engine, max_failed_attempts=1)
    with caplog.at_level("WARNING"):
        assert await _register(service) == UsernameTaken()
    assert "password" not in caplog.text and "code_hash" not in caplog.text
    assert any(record.levelname == "WARNING" for record in caplog.records)
    assert audit_entries == []


# --- reserva antes de Argon2 (R1a) ---------------------------------------------------------------------------


class _OrderedHasher(_Hasher):
    """Anota en el motor en qué punto de las sentencias se calculó el hash."""

    def __init__(self, engine: _Engine) -> None:
        super().__init__()
        self._engine = engine
        self.statements_before_hash: int | None = None

    async def hash(self, password: str) -> str:
        self.statements_before_hash = len(self._engine.statements)
        return await super().hash(password)


async def test_la_reserva_va_antes_del_hash(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    hasher = _OrderedHasher(engine)
    service, _, _ = _service(engine, hasher=hasher)
    assert isinstance(await _register(service), Registered)
    assert hasher.statements_before_hash == 3  # lectura, emisor y reserva ya ejecutadas
    assert engine.statements[2].startswith("UPDATE invitation SET failed_attempts = failed_attempts + 1")
    assert engine.reserve_params is not None
    assert engine.reserve_params["max_failed_attempts"] == 10


async def test_reserva_sin_fila_es_no_canjeable_y_no_hashea(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    engine.reserve_rows = 0
    service, hasher, _ = _service(engine)
    assert await _register(service) == InvitationInvalid()
    assert hasher.calls == 0
    assert engine.insert_params is None
    assert audit_entries == []


async def test_reserva_sin_fila_consume_cupo_de_no_canjeables(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    engine.reserve_rows = 0
    limiter = _limiter(2)
    service, hasher, _ = _service(engine, limiter=limiter)
    assert await _register(service) == InvitationInvalid()
    assert await _register(service) == InvitationInvalid()
    assert isinstance(await _register(service), RateLimited)
    assert hasher.calls == 0


async def test_fallo_de_la_base_al_reservar_no_hashea(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    engine.reserve_error = True
    service, hasher, _ = _service(engine)
    with pytest.raises(DatabaseUnavailableError) as raised:
        await _register(service)
    assert "password" not in str(raised.value)
    assert hasher.calls == 0
    assert engine.insert_params is None


async def test_nombre_repetido_con_reserva_en_el_tope_revoca_y_audita_system(audit_entries: list) -> None:
    invitation = _invitation()
    engine = _Engine(invitation, insert_error=True)
    engine.failed_attempts = 2  # la reserva devuelve 3 = tope
    service, _, _ = _service(engine, max_failed_attempts=3)
    assert await _register(service) == UsernameTaken()
    assert engine.failed_attempts == 3  # no hay segundo incremento
    assert sum("failed_attempts + 1" in s for s in engine.statements) == 1
    assert engine.revoke_params == {"invitation_id": invitation["id"], "max_failed_attempts": 3}
    assert len(audit_entries) == 1
    assert audit_entries[0].action is AuditAction.INVITATIONS_REVOKE
    assert audit_entries[0].actor.kind is ActorKind.SYSTEM


def test_la_autorrevocacion_relee_el_contador_no_toca_canjeadas_y_usa_el_reloj_de_la_base() -> None:
    sql = str(invitation_register._AUTO_REVOKE_SQL)
    assert "revoked_at = now()" in sql
    assert "revoked_at IS NULL" in sql
    assert "uses < max_uses" in sql
    assert "failed_attempts >= :max_failed_attempts" in sql
    assert "RETURNING offered_role" in sql


async def test_autorrevocacion_no_toca_una_invitacion_ya_canjeada_ni_audita(audit_entries: list) -> None:
    # La reserva devolvió el tope, pero otra petición canjeó la invitación entre medias.
    engine = _Engine(_invitation(), insert_error=True)
    engine.failed_attempts = 2
    engine.already_redeemed = True
    service, _, _ = _service(engine, max_failed_attempts=3)
    assert await _register(service) == UsernameTaken()
    assert engine.revoke_params is not None  # se intentó...
    assert engine.revoked is False  # ...y la sentencia no tocó la fila
    assert audit_entries == []


async def test_reserva_sin_fila_con_contador_en_el_tope_revoca_y_audita_system(audit_entries: list) -> None:
    invitation = _invitation()
    engine = _Engine(invitation)
    engine.failed_attempts = 3  # reservas no devueltas lo dejaron en el tope sin autorrevocar
    service, hasher, _ = _service(engine, max_failed_attempts=3)
    assert await _register(service) == InvitationInvalid()
    assert hasher.calls == 0
    assert engine.revoked is True
    assert engine.revoke_params == {"invitation_id": invitation["id"], "max_failed_attempts": 3}
    assert len(audit_entries) == 1
    assert audit_entries[0].action is AuditAction.INVITATIONS_REVOKE
    assert audit_entries[0].actor.kind is ActorKind.SYSTEM
    assert audit_entries[0].change_summary == ChangeSummary.invitation_revoked(
        Role.LISTENER, InvitationRevokeCause.FAILED_ATTEMPTS
    )


async def test_reserva_sin_fila_por_otra_causa_no_audita_de_nuevo(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    engine.failed_attempts = 3
    engine.revoked = True  # ya revocada por otra petición
    service, _, _ = _service(engine, max_failed_attempts=3)
    assert await _register(service) == InvitationInvalid()
    assert audit_entries == []


async def test_reserva_sin_fila_con_la_invitacion_canjeada_no_la_revoca(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    engine.failed_attempts = 3
    engine.already_redeemed = True
    service, _, _ = _service(engine, max_failed_attempts=3)
    assert await _register(service) == InvitationInvalid()
    assert engine.revoked is False
    assert audit_entries == []


async def test_revalidacion_bajo_bloqueo_fallida_gasta_cupo_de_no_canjeables(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    engine.locked_changes = {"revoked_at": NOW - timedelta(seconds=1)}
    limiter = _limiter(2)
    service, _, _ = _service(engine, limiter=limiter)
    assert await _register(service) == InvitationInvalid()
    assert await _register(service) == InvitationInvalid()
    assert isinstance(await _register(service), RateLimited)


async def test_politica_rechazada_no_reserva_ni_hashea(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    service, hasher, _ = _service(engine)
    assert isinstance(await _register(service, password="corta"), PasswordPolicyRejected)
    assert hasher.calls == 0
    assert engine.reserve_params is None
    assert engine.failed_attempts == 1  # el de `_count_failure`, como antes


async def test_carrera_perdida_en_el_canje_deja_la_reserva(audit_entries: list) -> None:
    engine = _Engine(_invitation(), redeem_rows=0)
    service, _, _ = _service(engine)
    assert await _register(service) == InvitationInvalid()
    assert engine.failed_attempts == 1


async def test_rafaga_de_quince_en_paralelo_hashea_como_mucho_diez(audit_entries: list) -> None:
    # Todas las lecturas ven el código canjeable (no miran el contador); la reserva sólo da fila a 10.
    engine = _Engine(_invitation(), insert_error=True)
    service, hasher, _ = _service(engine, max_failed_attempts=10)
    results = await asyncio.gather(*[_register(service) for _ in range(15)])
    assert hasher.calls == 10
    assert results.count(UsernameTaken()) == 10
    assert results.count(InvitationInvalid()) == 5


async def test_error_de_base_se_traduce_sin_parametros(audit_entries: list) -> None:
    engine = _Engine(_invitation())
    engine.fail_connect = OperationalError("SELECT", {"password_hash": "x"}, Exception("caida"))
    service, hasher, _ = _service(engine)
    with pytest.raises(DatabaseUnavailableError) as raised:
        await _register(service)
    assert "password" not in str(raised.value)
    assert hasher.calls == 0
