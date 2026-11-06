"""M21 T2 (spec `m21-lastfm-link.md` §5): vincular Last.fm por HTTP real contra `melora_ci`.

La aplicación es una `create_app` real; sólo se sustituye el borde de red: el cliente de Last.fm
(un doble que cuenta llamadas) y el cargador de credenciales (el real guarda el resultado en un global
del proceso y retira el secreto del entorno, así que `monkeypatch` del entorno no basta).
El SQL de `link_store` se ejecuta de verdad, con el rol de la aplicación.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import threading
import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from melora.data.engine import create_app_engine
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http import app as app_module
from melora.interfaces.http.app import create_app
from melora.lastfm.link_store import LastFmLinkStore, _violated_constraint
from melora.platform.config import LastFmCredentials, Settings
from melora.platform.field_encryption import FieldRef, encrypt_field
from melora.platform.keyring import Keyring, KeyPurpose
from tests.support.subject_digest import TEST_KEYRING
from melora.providers.lastfm_client import LastFmError, LastFmErrorKind, LastFmSession
from tests.integration.test_history_routes import World

PASSWORD = "correcaminos-azul-42"
BASE = "/api/v1/me/integrations/lastfm"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


class FakeGateway:
    """Doble del cliente de Last.fm: cuenta llamadas y puede retener `getSession`."""

    def __init__(self) -> None:
        self.issued_tokens: list[str] = []
        self.session_calls: list[str] = []
        self.session = LastFmSession(session_key="sk-doble", username="Doble")
        self.error: LastFmError | None = None
        self.hold = False
        self.entered = threading.Event()
        self.release = threading.Event()

    def get_token(self) -> str:
        token = f"tok{uuid.uuid4().hex}"
        self.issued_tokens.append(token)
        return token

    def authorize_url(self, token: str) -> str:
        return f"https://last.fm.test/auth?token={token}"

    def get_session(self, token: str) -> LastFmSession:
        self.session_calls.append(token)
        if self.hold:
            self.entered.set()
            assert self.release.wait(15), "la prueba no liberó getSession"
        if self.error is not None:
            raise self.error
        return self.session


class Stack:
    def __init__(self, client, settings, world, gateway, keyring) -> None:
        self.client = client
        self.settings = settings
        self.world = world
        self.gateway = gateway
        self.keyring = keyring
        self.engine = world.engine  # propietario: sembrar y leer
        self.store = LastFmLinkStore(create_app_engine(settings))  # rol de la aplicación

    async def login(self) -> tuple[uuid.UUID, dict[str, str]]:
        name = f"t21-{uuid.uuid4().hex[:10]}"
        user_id = await create_user(
            self.settings,
            NewUser(username=name, email=f"{name}@example.test", password=PASSWORD, role=Role.LISTENER),
            TEST_KEYRING,
        )
        self.world.user_ids.append(user_id)
        response = await self.client.post(
            "/api/v1/auth/login",
            json={"username": name, "password": PASSWORD, "remember_device": False},
        )
        assert response.status_code == 200, response.text
        return user_id, {"Authorization": f"Bearer {response.json()['access_token']}"}

    def start(self, header):
        return self.client.post(BASE + "/link", headers=header)

    def confirm(self, header):
        return self.client.post(BASE + "/link/confirm", headers=header)

    async def one(self, sql: str, **params):
        async with self.engine.connect() as connection:
            return (await connection.execute(text(sql), params)).mappings().first()

    async def count(self, sql: str, **params) -> int:
        async with self.engine.connect() as connection:
            return (await connection.execute(text(sql), params)).scalar_one()

    async def audit(self, user_id: uuid.UUID, action: str) -> list[str]:
        async with self.engine.connect() as connection:
            rows = await connection.execute(
                text("SELECT audit_event::text FROM audit_event WHERE actor_user_id = :u AND action = :a"),
                {"u": user_id, "a": action},
            )
            return [row[0] for row in rows]

    async def seed_link(self, user_id, username="Orig", status="linked") -> None:
        async with self.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                    "session_key_ciphertext, session_key_key_version, status) "
                    "VALUES (:u, :n, :k, :c, 1, :s)"
                ),
                {"u": user_id, "n": username, "k": username.lower(), "c": b"\x01sk-semilla", "s": status},
            )

    async def seed_pending(self, user_id, *, token="semillaTok1", cipher: bytes | None = None) -> None:
        if cipher is None:
            cipher, _ = encrypt_field(
                self.keyring,
                KeyPurpose.USER_SECRETS,
                FieldRef("lastfm_link_pending", "token_ciphertext", str(user_id)),
                token.encode(),
            )
        async with self.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link_pending (user_id, token_hash, token_ciphertext, "
                    "token_key_version, expires_at) "
                    "VALUES (:u, :h, :c, 1, now() + interval '1 hour')"
                ),
                {"u": user_id, "h": hashlib.sha256(token.encode()).digest(), "c": cipher},
            )


@pytest.fixture
async def stack(test_db_env: Settings, monkeypatch: pytest.MonkeyPatch):
    gateway = FakeGateway()
    keyring = Keyring(active_version=1, keys_by_version={1: os.urandom(32)})
    monkeypatch.setattr(
        app_module, "load_lastfm_credentials", lambda: LastFmCredentials("clave-test", "secreto-test")
    )
    monkeypatch.setenv("MELORA_PUBLIC_URL", "https://melora.test")
    monkeypatch.setattr(app_module, "LastFmClient", lambda credentials, http, public_url: gateway)
    app = create_app(catalog_provider_factory=lambda: None, keyring=keyring)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
    world = World(test_db_env)
    built = Stack(client, test_db_env, world, gateway, keyring)
    yield built
    gateway.release.set()
    await client.aclose()
    async with world.engine.begin() as connection:
        for table in ("lastfm_link", "lastfm_link_pending"):
            await connection.execute(
                text(f"DELETE FROM {table} WHERE user_id = ANY(:u)"), {"u": world.user_ids}
            )
    await world.cleanup()


# --- iniciar ---------------------------------------------------------------------------------


async def test_iniciar_sustituye_el_pendiente_anterior(stack: Stack) -> None:
    user_id, header = await stack.login()

    first = await stack.start(header)
    second = await stack.start(header)

    assert first.status_code == second.status_code == 201
    first_token, second_token = stack.gateway.issued_tokens
    assert first_token in first.json()["pending"]["authorize_url"]
    assert second_token in second.json()["pending"]["authorize_url"]
    assert await stack.count("SELECT count(*) FROM lastfm_link_pending WHERE user_id = :u", u=user_id) == 1
    row = await stack.one("SELECT token_hash, outcome FROM lastfm_link_pending WHERE user_id = :u", u=user_id)
    assert bytes(row["token_hash"]) == hashlib.sha256(second_token.encode()).digest()
    assert row["outcome"] is None


async def test_iniciar_sobre_un_fallo_previo_lo_revive_y_con_linked_no_inserta(stack: Stack) -> None:
    """`_REPLACE_PENDING` (CAST, ON CONFLICT, NOT EXISTS) ejecutado de verdad."""
    failed_user, header = await stack.login()
    await stack.seed_pending(failed_user)
    async with stack.engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE lastfm_link_pending SET token_hash = NULL, token_ciphertext = NULL, "
                "token_key_version = NULL, outcome = 'rejected', finished_at = now() WHERE user_id = :u"
            ),
            {"u": failed_user},
        )
    assert (await stack.start(header)).status_code == 201
    row = await stack.one(
        "SELECT outcome, finished_at, token_hash IS NOT NULL AS has_token, "
        "expires_at > now() + interval '59 minutes' AS full_ttl "
        "FROM lastfm_link_pending WHERE user_id = :u",
        u=failed_user,
    )
    assert row["outcome"] is None and row["finished_at"] is None
    assert row["has_token"] and row["full_ttl"]

    linked_user, _ = await stack.login()
    await stack.seed_link(linked_user)
    assert await stack.store.replace_pending(linked_user, b"h" * 32, b"c", 1) is False
    assert await stack.count("SELECT count(*) FROM lastfm_link_pending WHERE user_id = :u", u=linked_user) == 0

    broken_user, _ = await stack.login()
    await stack.seed_link(broken_user, username="Roto", status="auth_error")
    assert await stack.store.replace_pending(broken_user, b"g" * 32, b"c", 1) is True


# --- confirmar -------------------------------------------------------------------------------


async def test_confirmar_con_error_14_deja_pending_y_aplaza_5_s(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.start(header)
    stack.gateway.error = LastFmError(LastFmErrorKind.NOT_YET_AUTHORIZED, 14)

    response = await stack.confirm(header)

    assert response.status_code == 200
    assert response.json()["state"] == "pending"
    row = await stack.one(
        "SELECT outcome, EXTRACT(epoch FROM next_poll_at - now()) AS wait "
        "FROM lastfm_link_pending WHERE user_id = :u",
        u=user_id,
    )
    assert row["outcome"] is None
    assert 0 < float(row["wait"]) <= 5
    assert await stack.count("SELECT count(*) FROM lastfm_link WHERE user_id = :u", u=user_id) == 0


async def test_confirmar_con_error_14_y_pendiente_de_mas_de_5_min_aplaza_30_s(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.start(header)
    async with stack.engine.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_link_pending SET created_at = now() - interval '6 minutes', expires_at = now() + interval '59 minutes' WHERE user_id = :u"),
            {"u": user_id},
        )
    stack.gateway.error = LastFmError(LastFmErrorKind.NOT_YET_AUTHORIZED, 14)

    response = await stack.confirm(header)

    assert response.status_code == 200
    assert response.json()["state"] == "pending"
    row = await stack.one(
        "SELECT outcome, EXTRACT(epoch FROM next_poll_at - now()) AS wait "
        "FROM lastfm_link_pending WHERE user_id = :u",
        u=user_id,
    )
    assert row["outcome"] is None
    assert 20 < float(row["wait"]) <= 30


async def test_dos_confirmaciones_concurrentes_hacen_una_sola_getsession(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.start(header)
    stack.gateway.hold = True
    try:
        first = asyncio.create_task(stack.confirm(header))
        for _ in range(100):
            if stack.gateway.entered.is_set():
                break
            await asyncio.sleep(0.05)
        assert stack.gateway.entered.is_set(), "la primera confirmación no llegó a Last.fm"

        # Con la fila bloqueada por la primera, la segunda no espera ni llama (SKIP LOCKED).
        second = await asyncio.wait_for(stack.confirm(header), timeout=5)
        assert second.status_code == 200
        assert second.json()["state"] == "pending"
        assert len(stack.gateway.session_calls) == 1
    finally:
        stack.gateway.release.set()
    done = await first
    assert done.status_code == 200
    assert done.json()["state"] == "linked"
    assert len(stack.gateway.session_calls) == 1
    assert await stack.count("SELECT count(*) FROM lastfm_link WHERE user_id = :u", u=user_id) == 1


async def test_confirmar_sin_pendiente_es_404(stack: Stack) -> None:
    _, header = await stack.login()

    response = await stack.confirm(header)

    assert response.status_code == 404
    assert response.json()["code"] == "lastfm_no_pending"
    assert stack.gateway.session_calls == []


async def test_confirmar_vincula_cifra_la_sk_borra_el_pendiente_y_audita(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.start(header)

    response = await stack.confirm(header)

    assert response.json()["state"] == "linked"
    assert response.json()["username"] == "Doble"
    row = await stack.one("SELECT session_key_ciphertext FROM lastfm_link WHERE user_id = :u", u=user_id)
    assert b"sk-doble" not in bytes(row["session_key_ciphertext"])
    assert await stack.count("SELECT count(*) FROM lastfm_link_pending WHERE user_id = :u", u=user_id) == 0
    entries = await stack.audit(user_id, "lastfm.linked")
    assert len(entries) == 1
    assert "Doble" not in entries[0]


@pytest.mark.parametrize(
    ("kind", "outcome"),
    [
        (LastFmErrorKind.TOKEN_INVALID, "rejected"),
        (LastFmErrorKind.INSTANCE_REJECTED, "provider_error"),
    ],
)
async def test_fallo_terminal_cumple_los_check_y_borra_el_token(
    stack: Stack, kind: LastFmErrorKind, outcome: str
) -> None:
    """`_FAIL_PENDING` contra los CHECK de la 0044."""
    user_id, header = await stack.login()
    await stack.start(header)
    stack.gateway.error = LastFmError(kind)

    response = await stack.confirm(header)

    assert response.status_code == 200
    assert response.json()["state"] == "not_linked"
    assert response.json()["last_failure"] == outcome
    row = await stack.one(
        "SELECT outcome, token_hash, token_ciphertext, token_key_version, finished_at "
        "FROM lastfm_link_pending WHERE user_id = :u",
        u=user_id,
    )
    assert row["outcome"] == outcome
    assert row["token_hash"] is None and row["token_ciphertext"] is None
    assert row["token_key_version"] is None and row["finished_at"] is not None
    assert len(await stack.audit(user_id, "lastfm.link_failed")) == 1


async def test_last_fm_caido_aplaza_60_s_y_lo_confirma(stack: Stack) -> None:
    """SF1: el aplazamiento sobrevive aunque se propague el 502 (`make_interval` con float)."""
    user_id, header = await stack.login()
    await stack.start(header)
    stack.gateway.error = LastFmError(LastFmErrorKind.UNAVAILABLE)

    response = await stack.confirm(header)

    assert response.status_code == 502
    assert response.json()["code"] == "lastfm_unavailable"
    row = await stack.one(
        "SELECT outcome, EXTRACT(epoch FROM next_poll_at - now()) AS wait "
        "FROM lastfm_link_pending WHERE user_id = :u",
        u=user_id,
    )
    assert row["outcome"] is None
    assert 50 < float(row["wait"]) <= 60


# --- conflicto D-288.6 y carrera start/confirm ----------------------------------------------


async def test_cuenta_de_otro_usuario_no_guarda_sk_ni_revela_quien(stack: Stack) -> None:
    owner_id, _ = await stack.login()
    await stack.seed_link(owner_id, username="Compartida")
    intruder_id, header = await stack.login()
    await stack.start(header)
    stack.gateway.session = LastFmSession(session_key="sk-intruso", username="compartida")

    response = await stack.confirm(header)

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "not_linked"
    assert body["last_failure"] == "already_linked_elsewhere"
    assert body["username"] is None
    raw = response.text.lower()
    assert "compartida" not in raw and str(owner_id) not in raw
    assert await stack.count("SELECT count(*) FROM lastfm_link WHERE user_id = :u", u=intruder_id) == 0
    row = await stack.one(
        "SELECT outcome, token_ciphertext FROM lastfm_link_pending WHERE user_id = :u", u=intruder_id
    )
    assert row["outcome"] == "already_linked_elsewhere" and row["token_ciphertext"] is None
    entries = await stack.audit(intruder_id, "lastfm.link_failed")
    assert len(entries) == 1
    assert "ompartida" not in entries[0] and str(owner_id) not in entries[0]
    assert await stack.audit(intruder_id, "lastfm.linked") == []
    assert (await stack.one("SELECT lastfm_username FROM lastfm_link WHERE user_id = :u", u=owner_id))[
        "lastfm_username"
    ] == "Compartida"


async def test_nombres_de_restriccion_que_supone_sf2(stack: Stack) -> None:
    """SF2 decide por `constraint_name`: si PostgreSQL los llamase distinto, todo conflicto sería un 500."""
    first_id, _ = await stack.login()
    second_id, _ = await stack.login()
    await stack.seed_link(first_id, username="Nombre")

    with pytest.raises(IntegrityError) as same_account:
        await stack.seed_link(second_id, username="NOMBRE")
    with pytest.raises(IntegrityError) as same_user:
        await stack.seed_link(first_id, username="Otro")

    assert _violated_constraint(same_account.value) == "uq_lastfm_link_username_key"
    assert _violated_constraint(same_user.value) == "lastfm_link_pkey"


async def test_carrera_start_confirm_choque_de_pk_es_ya_vinculado_sin_500(stack: Stack) -> None:
    """Estado sembrado: vínculo `linked` y un pendiente vivo a la vez. Gana el vínculo, sin perder nada."""
    user_id, header = await stack.login()
    await stack.seed_link(user_id, username="Original")
    await stack.seed_pending(user_id)
    stack.gateway.session = LastFmSession(session_key="sk-perdida", username="Nueva")

    response = await stack.confirm(header)

    assert response.status_code == 200
    assert response.json()["state"] == "linked"
    assert response.json()["username"] == "Original"
    assert len(stack.gateway.session_calls) == 1
    assert await stack.count("SELECT count(*) FROM lastfm_link_pending WHERE user_id = :u", u=user_id) == 0
    row = await stack.one(
        "SELECT lastfm_username, session_key_ciphertext FROM lastfm_link WHERE user_id = :u", u=user_id
    )
    assert row["lastfm_username"] == "Original"
    assert bytes(row["session_key_ciphertext"]) == b"\x01sk-semilla"
    assert await stack.audit(user_id, "lastfm.linked") == []


async def test_vinculo_en_auth_error_se_sustituye_al_confirmar(stack: Stack) -> None:
    """El savepoint de `complete`: DELETE de `auth_error` + INSERT en una sola unidad."""
    user_id, header = await stack.login()
    await stack.seed_link(user_id, username="Caducada", status="auth_error")
    await stack.seed_pending(user_id)

    response = await stack.confirm(header)

    assert response.json()["state"] == "linked"
    assert response.json()["username"] == "Doble"
    assert await stack.count("SELECT count(*) FROM lastfm_link WHERE user_id = :u", u=user_id) == 1


# --- desvincular, cancelar, estado -----------------------------------------------------------


async def test_desvincular_es_idempotente_y_se_audita_sin_identidad_de_lastfm(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.start(header)
    await stack.confirm(header)

    first = await stack.client.delete(BASE + "/link", headers=header)
    second = await stack.client.delete(BASE + "/link", headers=header)

    assert first.status_code == second.status_code == 204
    assert await stack.count("SELECT count(*) FROM lastfm_link WHERE user_id = :u", u=user_id) == 0
    entries = await stack.audit(user_id, "lastfm.unlinked")
    assert len(entries) == 1
    assert "Doble" not in entries[0] and "sk-doble" not in entries[0]


async def test_unlink_y_delete_pending_sin_filas_devuelven_false_sin_aviso(stack: Stack) -> None:
    user_id, _ = await stack.login()

    assert await stack.store.unlink(user_id, None) is False
    assert await stack.store.delete_pending(user_id) is False
    assert await stack.audit(user_id, "lastfm.unlinked") == []

    await stack.seed_pending(user_id)
    assert await stack.store.delete_pending(user_id) is True
    assert await stack.store.delete_pending(user_id) is False


async def test_estado_con_pendiente_indescifrable_es_no_vinculado_con_last_failure(stack: Stack) -> None:
    user_id, header = await stack.login()
    await stack.seed_pending(user_id, cipher=b"\x01no-descifra-nada-de-esto-0123456789")

    response = await stack.client.get(BASE, headers=header)

    assert response.status_code == 200
    assert response.json()["state"] == "not_linked"
    assert response.json()["last_failure"] == "provider_error"
    assert response.json()["pending"] is None
    # `start` sustituye la fila rota y vuelve a funcionar.
    assert (await stack.start(header)).json()["state"] == "pending"
