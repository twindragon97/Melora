"""`POST /api/v1/me/listens` contra PostgreSQL real.

El CHECK `ck_listen_counts` y los permisos de `app` sobre `listen` (sin UPDATE
ni DELETE) ya los cubre `test_migrations.py::test_0023_...`; no se duplican.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.advisory_lock import personalization_user_lock_objid
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import (
    SQL_SUBJECT_DIGEST_FROM_ID_PARAM,
    TEST_DIGEST_VERSION,
    TEST_KEYRING,
)
from melora.playback.listen_store import record_listen
from melora.playback.models import IncomingListen, ListenContext, ListenContextKind, ListenStatus
from tests.integration.seed_playback import enlazar, insertar_asset, insertar_pista, motor_propietario

_PASSWORD = "correcaminos-azul-42"
_PATH = "/api/v1/me/listens"
_PREFIX = "listens-t1-"


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def track_id(test_db_env: Settings):
    engine = motor_propietario(test_db_env)
    try:
        async with engine.begin() as connection:
            track = await insertar_pista(connection)
            # Sin audio la pista no es visible y la ruta la rechaza.
            asset = await insertar_asset(connection)
            await enlazar(
                connection, track, asset, is_primary=True, bound_at=datetime.now(timezone.utc)
            )
            artist = (
                await connection.execute(
                    text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": track}
                )
            ).scalar_one()
        yield track
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM listen WHERE track_id = :t"), {"t": track})
            await connection.execute(text("DELETE FROM track_asset WHERE track_id = :t"), {"t": track})
            await connection.execute(text("DELETE FROM audio_asset WHERE id = :a"), {"a": asset})
            await connection.execute(text("DELETE FROM track WHERE id = :t"), {"t": track})
            await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist})
    finally:
        await engine.dispose()


async def _login(settings: Settings, client: httpx.AsyncClient):
    nombre = f"{_PREFIX}{uuid.uuid4().hex[:10]}"
    user_id = await create_user(
        settings,
        NewUser(
            username=nombre,
            email=f"{nombre}@example.test",
            password=_PASSWORD,
            role=Role.LISTENER,
        ),
        TEST_KEYRING,
    )
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": nombre, "password": _PASSWORD, "remember_device": False},
    )
    assert response.status_code == 200
    return user_id, {"Authorization": f"Bearer {response.json()['access_token']}"}


def _item(track, *, client_listen_id=None, started_at=None, context=None, played=200000):
    start = started_at or datetime.now(timezone.utc) - timedelta(minutes=10)
    item = {
        "client_listen_id": str(client_listen_id or uuid.uuid4()),
        "track_id": str(track),
        "started_at": start.isoformat(),
        "played_ms": played,
        "duration_ms": 200000,
    }
    if context is not None:
        item["context"] = context
    return item


async def _count(settings: Settings, user_id: uuid.UUID) -> int:
    engine = motor_propietario(settings)
    try:
        async with engine.connect() as connection:
            return (
                await connection.execute(
                    text("SELECT count(*) FROM listen WHERE user_id = :u"), {"u": user_id}
                )
            ).scalar_one()
    finally:
        await engine.dispose()


def _client() -> httpx.AsyncClient:
    app = create_app(catalog_provider_factory=lambda: None)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def test_envios_concurrentes_del_mismo_id_dejan_una_fila(test_db_env, track_id) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client)
        body = {"items": [_item(track_id, client_listen_id=uuid.uuid4())]}
        responses = await asyncio.gather(
            *(client.post(_PATH, json=body, headers=headers) for _ in range(8))
        )
    assert all(r.status_code == 200 for r in responses)
    statuses = sorted(r.json()["results"][0]["status"] for r in responses)
    assert statuses == ["duplicate"] * 7 + ["recorded"]
    assert await _count(test_db_env, user_id) == 1


async def test_mismo_client_listen_id_en_dos_usuarios_son_dos_recorded_y_aislados(
    test_db_env, track_id
) -> None:
    async with _client() as client:
        a_id, a = await _login(test_db_env, client)
        b_id, b = await _login(test_db_env, client)
        same_id = uuid.uuid4()
        body = {"items": [_item(track_id, client_listen_id=same_id)]}
        ra = await client.post(_PATH, json=body, headers=a)
        rb = await client.post(_PATH, json=body, headers=b)
        rb_again = await client.post(_PATH, json=body, headers=b)
    assert ra.json() == {"results": [{"client_listen_id": str(same_id), "status": "recorded"}]}
    assert rb.json() == ra.json()
    assert rb_again.json()["results"][0]["status"] == "duplicate"
    assert await _count(test_db_env, a_id) == 1
    assert await _count(test_db_env, b_id) == 1


async def test_future_too_old_unknown_track_y_contexto_inexistente(test_db_env, track_id) -> None:
    now = datetime.now(timezone.utc)
    items = [
        _item(track_id, started_at=now + timedelta(hours=1)),
        _item(track_id, started_at=now - timedelta(days=31)),
        _item(uuid.uuid4()),
        _item(track_id, context={"kind": "album", "id": str(uuid.uuid4())}),
        _item(track_id, context={"kind": "artist", "id": str(uuid.uuid4())}),
    ]
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client)
        response = await client.post(_PATH, json={"items": items}, headers=headers)
    assert response.status_code == 200
    results = response.json()["results"]
    assert [(r["status"], r.get("reason")) for r in results] == [
        ("rejected", "future"),
        ("rejected", "too_old"),
        ("rejected", "unknown_track"),
        ("recorded", None),
        ("recorded", None),
    ]
    engine = motor_propietario(test_db_env)
    try:
        async with engine.connect() as connection:
            rows = (
                await connection.execute(
                    text(
                        "SELECT context_kind, context_album_id, context_artist_id "
                        "FROM listen WHERE user_id = :u"
                    ),
                    {"u": user_id},
                )
            ).all()
    finally:
        await engine.dispose()
    assert [tuple(r) for r in rows] == [("other", None, None)] * 2


async def _seed_readiness(
    settings: Settings,
    user_id: uuid.UUID,
    state: str,
    *,
    evaluated_minutes_ago: int | None = None,
    next_eval_hours: int = 6,
) -> None:
    engine = motor_propietario(settings)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO personalization_readiness (user_id, engine_state, published_state, "
                    "reason_code, dimensions, next_eval_at, evaluated_at) VALUES (:u, :s, :s, :r, "
                    "CAST('{}' AS jsonb), now() + CAST(:hours AS integer) * interval '1 hour', "
                    "CASE WHEN CAST(:ago AS integer) IS NULL THEN NULL "
                    "ELSE now() - CAST(:ago AS integer) * interval '1 minute' END)"
                ),
                {
                    "u": user_id,
                    "s": state,
                    "r": "insufficient_signals" if state == "insufficient" else "warming",
                    "ago": evaluated_minutes_ago,
                    "hours": next_eval_hours,
                },
            )
    finally:
        await engine.dispose()


async def _seconds_until_next_eval(settings: Settings, user_id: uuid.UUID) -> float | None:
    engine = motor_propietario(settings)
    try:
        async with engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT extract(epoch FROM next_eval_at - now()) AS seconds "
                        "FROM personalization_readiness WHERE user_id = :u"
                    ),
                    {"u": user_id},
                )
            ).first()
    finally:
        await engine.dispose()
    return None if row is None else float(row.seconds)


async def _post_one(client: httpx.AsyncClient, headers, item) -> str:
    response = await client.post(_PATH, json={"items": [item]}, headers=headers)
    assert response.status_code == 200
    return response.json()["results"][0]["status"]


async def test_escucha_nueva_adelanta_la_evaluacion_de_un_usuario_insufficient(
    test_db_env, track_id
) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client)
        await _seed_readiness(test_db_env, user_id, "insufficient")
        assert await _post_one(client, headers, _item(track_id)) == "recorded"
    seconds = await _seconds_until_next_eval(test_db_env, user_id)
    assert seconds is not None and seconds < 60


async def test_escucha_nueva_no_acelera_a_un_usuario_warming(test_db_env, track_id) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client)
        await _seed_readiness(test_db_env, user_id, "warming")
        assert await _post_one(client, headers, _item(track_id)) == "recorded"
    seconds = await _seconds_until_next_eval(test_db_env, user_id)
    assert seconds is not None and seconds > 5 * 3600


async def test_un_lote_con_evaluacion_reciente_no_adelanta_por_el_suelo_de_15_minutos(
    test_db_env, track_id
) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client)
        await _seed_readiness(test_db_env, user_id, "insufficient", evaluated_minutes_ago=2)
        items = [_item(track_id) for _ in range(5)]
        response = await client.post(_PATH, json={"items": items}, headers=headers)
        assert response.status_code == 200
        assert [r["status"] for r in response.json()["results"]] == ["recorded"] * 5
    seconds = await _seconds_until_next_eval(test_db_env, user_id)
    assert seconds is not None and seconds > 5 * 3600


async def test_un_lote_con_evaluacion_de_hace_20_minutos_adelanta_a_ahora(
    test_db_env, track_id
) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client)
        await _seed_readiness(test_db_env, user_id, "insufficient", evaluated_minutes_ago=20)
        items = [_item(track_id) for _ in range(5)]
        response = await client.post(_PATH, json={"items": items}, headers=headers)
        assert response.status_code == 200
        assert [r["status"] for r in response.json()["results"]] == ["recorded"] * 5
    seconds = await _seconds_until_next_eval(test_db_env, user_id)
    assert seconds is not None and abs(seconds) < 60


async def test_una_escucha_no_aplaza_una_evaluacion_ya_adelantada(test_db_env, track_id) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client)
        await _seed_readiness(
            test_db_env, user_id, "insufficient", evaluated_minutes_ago=2, next_eval_hours=0
        )
        assert await _post_one(client, headers, _item(track_id)) == "recorded"
    seconds = await _seconds_until_next_eval(test_db_env, user_id)
    assert seconds is not None and seconds < 60


async def test_con_la_clave_del_usuario_retenida_graba_rapido_y_no_adelanta(
    test_db_env, track_id
) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client)
        await _seed_readiness(test_db_env, user_id, "insufficient")
        holder = motor_propietario(test_db_env)
        try:
            async with holder.begin() as connection:
                await connection.execute(
                    text("SELECT pg_advisory_xact_lock(:c, :o)"),
                    {"c": 16, "o": personalization_user_lock_objid(user_id)},
                )
                started = time.monotonic()
                items = [_item(track_id) for _ in range(5)]
                response = await client.post(_PATH, json={"items": items}, headers=headers)
                elapsed = time.monotonic() - started
        finally:
            await holder.dispose()
        assert response.status_code == 200
        assert [r["status"] for r in response.json()["results"]] == ["recorded"] * 5
    assert elapsed < 1
    assert await _count(test_db_env, user_id) == 5
    seconds = await _seconds_until_next_eval(test_db_env, user_id)
    assert seconds is not None and seconds > 5 * 3600


async def test_escucha_nueva_no_toca_a_un_usuario_ready(test_db_env, track_id) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client)
        await _seed_readiness(test_db_env, user_id, "ready")
        assert await _post_one(client, headers, _item(track_id)) == "recorded"
    seconds = await _seconds_until_next_eval(test_db_env, user_id)
    assert seconds is not None and seconds > 5 * 3600


async def test_reintento_idempotente_no_vuelve_a_adelantar_la_evaluacion(test_db_env, track_id) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client)
        item = _item(track_id)
        assert await _post_one(client, headers, item) == "recorded"
        await _seed_readiness(test_db_env, user_id, "insufficient")
        assert await _post_one(client, headers, item) == "duplicate"
    seconds = await _seconds_until_next_eval(test_db_env, user_id)
    assert seconds is not None and seconds > 5 * 3600


async def test_escucha_nueva_sin_fila_de_readiness_no_la_crea(test_db_env, track_id) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client)
        assert await _post_one(client, headers, _item(track_id)) == "recorded"
    assert await _seconds_until_next_eval(test_db_env, user_id) is None


async def test_borrar_usuario_con_el_rol_app_se_lleva_sus_escuchas(test_db_env, track_id) -> None:
    # Usuarios sembrados con el propietario y sin `audit_event`: `create_user`
    # deja auditoria append-only que hace al usuario imborrable con `app`.
    owner = motor_propietario(test_db_env)
    users = [uuid.uuid4(), uuid.uuid4()]
    try:
        async with owner.begin() as connection:
            for user_id in users:
                await connection.execute(
                    text(
                        "INSERT INTO app_user (id, username, email, display_name, password_hash, "
                        "role, created_at, updated_at, subject_digest, digest_key_version) "
                        "VALUES (:id, :n, :n, :n, 'x', 'listener', now(), now(), "
                        f"{SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, {TEST_DIGEST_VERSION})"
                    ),
                    {"id": user_id, "n": f"{_PREFIX}{user_id.hex[:10]}"},
                )
        app_engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
        try:
            async with app_engine.begin() as connection:
                for user_id in users:
                    listen = IncomingListen(
                        uuid.uuid4(), track_id, datetime.now(timezone.utc), 200000, 200000, "other"
                    )
                    outcome = await record_listen(
                        connection, user_id, listen, ListenContext(ListenContextKind.OTHER)
                    )
                    assert outcome.status is ListenStatus.RECORDED
            assert await _count(test_db_env, users[0]) == 1
            async with app_engine.begin() as connection:
                await connection.execute(
                    text("DELETE FROM app_user WHERE id = :u"), {"u": users[0]}
                )
        finally:
            await app_engine.dispose()
        assert await _count(test_db_env, users[0]) == 0
        assert await _count(test_db_env, users[1]) == 1
    finally:
        async with owner.begin() as connection:
            await connection.execute(
                text("DELETE FROM listen WHERE user_id = ANY(:u)"), {"u": users}
            )
            await connection.execute(text("DELETE FROM app_user WHERE id = ANY(:u)"), {"u": users})
        await owner.dispose()
