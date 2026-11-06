"""Encolar escuchas en `scrobble_outbox` desde `POST /me/listens` (M22 T-a), contra PostgreSQL real.

Las unitarias usan una conexión de pega: aquí se ejecuta por primera vez el SQL de
`lastfm/scrobble_enqueue.py`. Cubre spec m22 §8 y §10 (E-1, E-2, M-1).
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text

from melora.data.engine import create_app_engine
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.interfaces.http.local_track_metadata import load_local_track_metadata
from melora.lastfm.scrobble_enqueue import ScrobbleEnqueuer
from melora.platform.config import Settings
from melora.playback.models import IncomingListen, ListenOutcome, ListenStatus
from tests.integration.seed_playback import enlazar, insertar_asset, insertar_pista, motor_propietario
from tests.support.subject_digest import TEST_KEYRING

_PASSWORD = "correcaminos-azul-42"
_PATH = "/api/v1/me/listens"
_PREFIX = "scrobble-ta-"
_WINDOW_DAYS = 14


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def track_id(test_db_env: Settings):
    engine = motor_propietario(test_db_env)
    try:
        async with engine.begin() as connection:
            track = await insertar_pista(connection)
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
            await connection.execute(
                text("DELETE FROM album_track WHERE track_id = :t"), {"t": track}
            )
            await connection.execute(text("DELETE FROM album WHERE primary_artist_id = :a"), {"a": artist})
            await connection.execute(text("DELETE FROM track_asset WHERE track_id = :t"), {"t": track})
            await connection.execute(text("DELETE FROM audio_asset WHERE id = :a"), {"a": asset})
            await connection.execute(text("DELETE FROM track WHERE id = :t"), {"t": track})
            await connection.execute(text("DELETE FROM artist WHERE id = :a"), {"a": artist})
    finally:
        await engine.dispose()


@pytest.fixture
async def created_users(test_db_env: Settings):
    users: list[uuid.UUID] = []
    yield users
    engine = motor_propietario(test_db_env)
    try:
        async with engine.begin() as connection:
            for user_id in users:
                # El usuario queda (el `audit_event` de su alta impide borrarlo, como en las
                # demás pruebas); se retira lo que esta prueba le puso.
                for table in ("scrobble_outbox", "lastfm_link", "listen"):
                    await connection.execute(
                        text(f"DELETE FROM {table} WHERE user_id = :u"), {"u": user_id}
                    )
    finally:
        await engine.dispose()


def _client() -> httpx.AsyncClient:
    app = create_app(catalog_provider_factory=lambda: None)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def _login(settings: Settings, client: httpx.AsyncClient, users: list[uuid.UUID]):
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
    users.append(user_id)
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": nombre, "password": _PASSWORD, "remember_device": False},
    )
    assert response.status_code == 200
    return user_id, {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _link(
    settings: Settings,
    user_id: uuid.UUID,
    *,
    linked_at: datetime | None = None,
    status: str = "linked",
) -> datetime:
    linked_at = linked_at or datetime.now(timezone.utc) - timedelta(days=3)
    engine = motor_propietario(settings)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                    "session_key_ciphertext, session_key_key_version, status, linked_at) "
                    "VALUES (:u, :n, :n, :sk, 1, :status, :linked_at)"
                ),
                {
                    "u": user_id,
                    "n": f"lfm{uuid.uuid4().hex[:8]}",
                    "sk": b"cifrado-de-prueba",
                    "status": status,
                    "linked_at": linked_at,
                },
            )
    finally:
        await engine.dispose()
    return linked_at


async def _owner_rows(settings: Settings, sql: str, **params):
    engine = motor_propietario(settings)
    try:
        async with engine.connect() as connection:
            return (await connection.execute(text(sql), params)).mappings().all()
    finally:
        await engine.dispose()


async def _outbox(settings: Settings, user_id: uuid.UUID):
    return await _owner_rows(
        settings,
        "SELECT listen_id, artist, track, album, duration_s, timestamp_utc, next_attempt_at, "
        "state FROM scrobble_outbox WHERE user_id = :u ORDER BY timestamp_utc",
        u=user_id,
    )


async def _listen_count(settings: Settings, user_id: uuid.UUID) -> int:
    rows = await _owner_rows(
        settings, "SELECT count(*) AS n FROM listen WHERE user_id = :u", u=user_id
    )
    return rows[0]["n"]


def _item(track, *, started_at=None, client_listen_id=None, played=200000, duration=200000):
    start = started_at or datetime.now(timezone.utc) - timedelta(minutes=10)
    return {
        "client_listen_id": str(client_listen_id or uuid.uuid4()),
        "track_id": str(track),
        "started_at": start.isoformat(),
        "played_ms": played,
        "duration_ms": duration,
    }


async def _post(client, headers, *items):
    response = await client.post(_PATH, json={"items": list(items)}, headers=headers)
    assert response.status_code == 200, response.text
    return [result["status"] for result in response.json()["results"]]


async def _seed_pending(
    settings: Settings, user_id: uuid.UUID, next_attempt_at: datetime, *, state: str = "pending"
) -> None:
    engine = motor_propietario(settings)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO scrobble_outbox (id, user_id, listen_id, artist, track, "
                    "timestamp_utc, state, resolved_at, next_attempt_at) "
                    "VALUES (:id, :u, :l, :artist, :track, now(), :state, :resolved, :n)"
                ),
                {
                    "id": uuid.uuid4(),
                    "u": user_id,
                    "l": uuid.uuid4(),
                    # Un terminal no conserva nombres y lleva `resolved_at` (CHECKs de 0045).
                    "artist": "A" if state == "pending" else None,
                    "track": "T" if state == "pending" else None,
                    "state": state,
                    "resolved": None if state == "pending" else datetime.now(timezone.utc),
                    "n": next_attempt_at,
                },
            )
    finally:
        await engine.dispose()


# --- 1. Extremo a extremo -------------------------------------------------------------


async def test_recorded_encola_una_fila_con_los_nombres_y_el_reenvio_no_duplica(
    test_db_env, track_id, created_users
) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user_id)
        started = datetime.now(timezone.utc) - timedelta(minutes=10)
        item = _item(track_id, started_at=started)

        assert await _post(client, headers, item) == ["recorded"]
        rows = await _outbox(test_db_env, user_id)
        assert len(rows) == 1
        row = rows[0]
        assert (row["artist"], row["track"], row["album"]) == ("Artista", "Pista", None)
        assert row["duration_s"] == 200
        assert row["state"] == "pending"
        assert abs(row["timestamp_utc"] - started) < timedelta(seconds=1)

        assert await _post(client, headers, item) == ["duplicate"]
        assert len(await _outbox(test_db_env, user_id)) == 1
        assert await _listen_count(test_db_env, user_id) == 1


async def test_lote_con_dos_vueltas_de_la_misma_pista_deja_dos_filas(
    test_db_env, track_id, created_users
) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user_id)
        now = datetime.now(timezone.utc)
        first = _item(track_id, started_at=now - timedelta(minutes=30))
        second = _item(track_id, started_at=now - timedelta(minutes=10))
        assert await _post(client, headers, first, second) == ["recorded", "recorded"]
        assert len(await _outbox(test_db_env, user_id)) == 2


# --- 2. Reglas ------------------------------------------------------------------------


async def test_sin_vinculo_no_encola_pero_la_escucha_se_guarda(
    test_db_env, track_id, created_users
) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client, created_users)
        assert await _post(client, headers, _item(track_id)) == ["recorded"]
        assert await _outbox(test_db_env, user_id) == []
        assert await _listen_count(test_db_env, user_id) == 1


async def test_vinculo_en_auth_error_si_encola(test_db_env, track_id, created_users) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user_id, status="auth_error")
        assert await _post(client, headers, _item(track_id)) == ["recorded"]
        assert len(await _outbox(test_db_env, user_id)) == 1


async def test_escucha_anterior_al_vinculo_no_se_encola_y_el_borde_exacto_si(
    test_db_env, track_id, created_users
) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client, created_users)
        linked_at = await _link(
            test_db_env, user_id, linked_at=datetime.now(timezone.utc) - timedelta(hours=2)
        )
        before = _item(track_id, started_at=linked_at - timedelta(seconds=1))
        edge = _item(track_id, started_at=linked_at)
        after = _item(track_id, started_at=linked_at + timedelta(minutes=30))
        assert await _post(client, headers, before, edge, after) == ["recorded"] * 3
        rows = await _outbox(test_db_env, user_id)
        assert [row["timestamp_utc"] for row in rows] == [linked_at, linked_at + timedelta(minutes=30)]
        assert await _listen_count(test_db_env, user_id) == 3


async def test_fuera_de_la_ventana_de_encolado_no_se_encola_y_dentro_con_vinculo_antiguo_si(
    test_db_env, track_id, created_users
) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client, created_users)
        # Vínculo de hace 25 días: las escuchas de hace 20 días son posteriores al vínculo y
        # la escucha vale (< 30 días), pero superan los 14 días de la ventana de encolado.
        await _link(
            test_db_env, user_id, linked_at=datetime.now(timezone.utc) - timedelta(days=25)
        )
        now = datetime.now(timezone.utc)
        old = _item(track_id, started_at=now - timedelta(days=_WINDOW_DAYS + 6))
        inside = _item(track_id, started_at=now - timedelta(days=_WINDOW_DAYS - 2))
        assert await _post(client, headers, old, inside) == ["recorded", "recorded"]
        rows = await _outbox(test_db_env, user_id)
        assert len(rows) == 1
        assert abs(rows[0]["timestamp_utc"] - (now - timedelta(days=_WINDOW_DAYS - 2))) < timedelta(
            seconds=1
        )
        assert await _listen_count(test_db_env, user_id) == 2


# --- 3. Álbum -------------------------------------------------------------------------


async def _two_albums(settings: Settings, track: uuid.UUID) -> None:
    """«Zulu» (2010, pista 9) y «Alfa» (2020, pista 1): los dos criterios de orden discrepan."""
    engine = motor_propietario(settings)
    try:
        async with engine.begin() as connection:
            artist = (
                await connection.execute(
                    text("SELECT primary_artist_id FROM track WHERE id = :t"), {"t": track}
                )
            ).scalar_one()
            for title, released, number in (
                ("Zulu", date(2010, 1, 1), 9),
                ("Alfa", date(2020, 1, 1), 1),
            ):
                album = uuid.uuid4()
                await connection.execute(
                    text(
                        "INSERT INTO album (id, title, title_normalized, primary_artist_id, "
                        "release_date, release_type, edition, total_tracks, normalizer_version, "
                        "created_at) VALUES (:id, :t, :n, :a, :d, 'album', 'standard', 10, 1, now())"
                    ),
                    {"id": album, "t": title, "n": title.lower(), "a": artist, "d": released},
                )
                await connection.execute(
                    text(
                        "INSERT INTO album_track (album_id, track_id, disc_no, track_no) "
                        "VALUES (:al, :t, 1, :n)"
                    ),
                    {"al": album, "t": track, "n": number},
                )
    finally:
        await engine.dispose()


async def test_el_album_del_outbox_es_el_de_la_fila_de_historial(
    test_db_env, track_id, created_users
) -> None:
    await _two_albums(test_db_env, track_id)
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user_id)
        assert await _post(client, headers, _item(track_id)) == ["recorded"]
        outbox_album = (await _outbox(test_db_env, user_id))[0]["album"]

    engine = motor_propietario(test_db_env)
    try:
        async with engine.connect() as connection:
            metadata = await load_local_track_metadata(connection, [track_id])
    finally:
        await engine.dispose()
    row_album = metadata[track_id].album_title
    assert outbox_album in {"Zulu", "Alfa"}
    # D-293.15: el álbum de la fila que muestra /me/history.
    assert outbox_album == row_album


async def test_pista_sin_album_track_encola_con_album_nulo(
    test_db_env, track_id, created_users
) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user_id)
        assert await _post(client, headers, _item(track_id)) == ["recorded"]
        assert (await _outbox(test_db_env, user_id))[0]["album"] is None


# --- 4 y 8. Pausa (DM-5) y aislamiento -------------------------------------------------


async def test_la_fila_nueva_hereda_la_pausa_vigente_del_usuario(
    test_db_env, track_id, created_users
) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user_id)
        now = datetime.now(timezone.utc)
        sooner = now + timedelta(minutes=30)
        later = now + timedelta(hours=2)
        await _seed_pending(test_db_env, user_id, sooner)
        await _seed_pending(test_db_env, user_id, later)
        # Una vencida y una terminal con fecha futura no cuentan.
        await _seed_pending(test_db_env, user_id, now - timedelta(hours=5))
        await _seed_pending(test_db_env, user_id, now + timedelta(days=3), state="accepted")

        item = _item(track_id)
        assert await _post(client, headers, item) == ["recorded"]
        rows = await _owner_rows(
            test_db_env,
            "SELECT next_attempt_at FROM scrobble_outbox WHERE user_id = :u AND artist = 'Artista'",
            u=user_id,
        )
        assert len(rows) == 1
        assert abs(rows[0]["next_attempt_at"] - later) < timedelta(seconds=1)


async def test_sin_pausa_la_fila_nueva_es_exigible_ya_y_una_vencida_no_cuenta(
    test_db_env, track_id, created_users
) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user_id)
        await _seed_pending(test_db_env, user_id, datetime.now(timezone.utc) - timedelta(hours=5))
        assert await _post(client, headers, _item(track_id)) == ["recorded"]
        rows = await _owner_rows(
            test_db_env,
            "SELECT next_attempt_at, now() AS db_now FROM scrobble_outbox "
            "WHERE user_id = :u AND artist = 'Artista'",
            u=user_id,
        )
        assert abs(rows[0]["next_attempt_at"] - rows[0]["db_now"]) < timedelta(seconds=30)


async def test_la_pausa_de_otro_usuario_no_se_hereda(
    test_db_env, track_id, created_users
) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client, created_users)
        other_id, _ = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user_id)
        await _seed_pending(test_db_env, other_id, datetime.now(timezone.utc) + timedelta(days=1))
        assert await _post(client, headers, _item(track_id)) == ["recorded"]
        rows = await _owner_rows(
            test_db_env,
            "SELECT next_attempt_at, now() AS db_now FROM scrobble_outbox "
            "WHERE user_id = :u AND artist = 'Artista'",
            u=user_id,
        )
        assert abs(rows[0]["next_attempt_at"] - rows[0]["db_now"]) < timedelta(seconds=30)


# --- 5. Duración ----------------------------------------------------------------------


@pytest.mark.parametrize(("duration_ms", "expected"), [(200999, 200), (30001, 30)])
async def test_duration_s_se_trunca_por_la_ruta(
    test_db_env, track_id, created_users, duration_ms, expected
) -> None:
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user_id)
        # Lo reproducido se deja largo para que la escucha cuente; sólo varía la duración.
        item = _item(track_id, played=duration_ms // 2, duration=duration_ms)
        assert await _post(client, headers, item) == ["recorded"]
        assert [row["duration_s"] for row in await _outbox(test_db_env, user_id)] == [expected]


@pytest.mark.parametrize(("duration_ms", "expected"), [(1999, 1), (1000, 1), (999, None), (0, None)])
async def test_menos_de_un_segundo_es_nulo_en_el_encolador(
    test_db_env, track_id, created_users, duration_ms, expected
) -> None:
    # Por la ruta no se llega: `counts_as_listen` exige más de 30 s. Se llama al encolador
    # con una conexión real del rol `app`; el CHECK `duration_s > 0` es lo que lo obliga.
    async with _client() as client:
        user_id, _ = await _login(test_db_env, client, created_users)
    await _link(test_db_env, user_id)
    now = datetime.now(timezone.utc)
    listen = IncomingListen(
        client_listen_id=uuid.uuid4(),
        track_id=track_id,
        started_at=now - timedelta(minutes=10),
        played_ms=0,
        duration_ms=duration_ms,
        context_kind="other",
    )
    outcome = ListenOutcome(listen.client_listen_id, ListenStatus.RECORDED, listen_id=uuid.uuid4())
    engine = create_app_engine(test_db_env)
    try:
        async with engine.begin() as connection:
            assert await ScrobbleEnqueuer(connection, user_id, now, _WINDOW_DAYS).enqueue(
                listen, outcome
            )
    finally:
        await engine.dispose()
    assert [row["duration_s"] for row in await _outbox(test_db_env, user_id)] == [expected]


# --- 6. Atomicidad --------------------------------------------------------------------


async def test_si_el_insert_del_outbox_falla_la_escucha_tampoco_se_guarda(
    test_db_env, track_id, created_users
) -> None:
    owner = motor_propietario(test_db_env)
    async with _client() as client:
        user_id, headers = await _login(test_db_env, client, created_users)
        await _link(test_db_env, user_id)
        # Fallo real de la base, sin tocar `src`: un disparador que rechaza el INSERT.
        async with owner.begin() as connection:
            await connection.execute(
                text(
                    "CREATE FUNCTION t_a_outbox_falla() RETURNS trigger AS $$ "
                    "BEGIN RAISE EXCEPTION 'fallo provocado'; END $$ LANGUAGE plpgsql"
                )
            )
            await connection.execute(
                text(
                    "CREATE TRIGGER t_a_outbox_falla BEFORE INSERT ON scrobble_outbox "
                    "FOR EACH ROW EXECUTE FUNCTION t_a_outbox_falla()"
                )
            )
        try:
            response = await client.post(
                _PATH, json={"items": [_item(track_id)]}, headers=headers
            )
        finally:
            async with owner.begin() as connection:
                await connection.execute(text("DROP TRIGGER t_a_outbox_falla ON scrobble_outbox"))
                await connection.execute(text("DROP FUNCTION t_a_outbox_falla()"))
            await owner.dispose()
        assert response.status_code == 503, response.text
        assert await _listen_count(test_db_env, user_id) == 0
        assert await _outbox(test_db_env, user_id) == []


# --- 7. FOR SHARE con el rol `app` ----------------------------------------------------


async def test_for_share_serializa_el_delete_del_vinculo_hasta_el_commit(
    test_db_env, track_id, created_users
) -> None:
    async with _client() as client:
        user_id, _ = await _login(test_db_env, client, created_users)
    await _link(test_db_env, user_id)
    now = datetime.now(timezone.utc)
    listen = IncomingListen(
        client_listen_id=uuid.uuid4(),
        track_id=track_id,
        started_at=now - timedelta(minutes=10),
        played_ms=200000,
        duration_ms=200000,
        context_kind="other",
    )
    outcome = ListenOutcome(listen.client_listen_id, ListenStatus.RECORDED, listen_id=uuid.uuid4())

    engine = create_app_engine(test_db_env)
    holder = await engine.connect()
    transaction = await holder.begin()
    deleter: asyncio.Task | None = None
    try:
        enqueuer = ScrobbleEnqueuer(holder, user_id, now, _WINDOW_DAYS)
        assert await enqueuer.enqueue(listen, outcome) is True

        async def unlink() -> None:
            async with engine.begin() as connection:
                await connection.execute(
                    text("DELETE FROM lastfm_link WHERE user_id = :u"), {"u": user_id}
                )

        deleter = asyncio.create_task(unlink())
        done, _ = await asyncio.wait({deleter}, timeout=1.5)
        assert not done, "el DELETE del vínculo no esperó al COMMIT del encolado"
        await transaction.commit()
        await asyncio.wait_for(deleter, timeout=10)
    finally:
        if transaction.is_active:
            await transaction.rollback()
        await holder.close()
        if deleter is not None and not deleter.done():
            deleter.cancel()
        await engine.dispose()
    assert (await _owner_rows(test_db_env, "SELECT 1 FROM lastfm_link WHERE user_id = :u", u=user_id)) == []
    assert len(await _outbox(test_db_env, user_id)) == 1


async def test_for_share_que_despierta_tras_un_revincular_ve_el_vinculo_nuevo(
    test_db_env, track_id, created_users
) -> None:
    # `complete` borra el vínculo viejo e inserta el nuevo con el `FOR UPDATE` puesto. Un `FOR SHARE`
    # bloqueado despierta sin ver la fila nueva (READ COMMITTED): el encolador reintenta una vez.
    async with _client() as client:
        user_id, _ = await _login(test_db_env, client, created_users)
    await _link(test_db_env, user_id, status="auth_error")
    now = datetime.now(timezone.utc)
    listen = IncomingListen(
        client_listen_id=uuid.uuid4(),
        track_id=track_id,
        started_at=now - timedelta(minutes=10),
        played_ms=200000,
        duration_ms=200000,
        context_kind="other",
    )
    outcome = ListenOutcome(listen.client_listen_id, ListenStatus.RECORDED, listen_id=uuid.uuid4())

    owner = motor_propietario(test_db_env)
    engine = create_app_engine(test_db_env)
    holder = await owner.connect()
    transaction = await holder.begin()
    enqueuer_task: asyncio.Task | None = None
    try:
        await holder.execute(
            text("SELECT 1 FROM lastfm_link WHERE user_id = :u FOR UPDATE"), {"u": user_id}
        )
        await holder.execute(text("DELETE FROM lastfm_link WHERE user_id = :u"), {"u": user_id})
        await holder.execute(
            text(
                "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                "session_key_ciphertext, session_key_key_version, status, linked_at) "
                "VALUES (:u, :n, :n, :sk, 1, 'linked', :linked_at)"
            ),
            {
                "u": user_id,
                "n": f"lfm{uuid.uuid4().hex[:8]}",
                "sk": b"cifrado-de-prueba",
                "linked_at": now - timedelta(days=3),
            },
        )

        async def enqueue() -> bool:
            async with engine.begin() as connection:
                return await ScrobbleEnqueuer(connection, user_id, now, _WINDOW_DAYS).enqueue(
                    listen, outcome
                )

        enqueuer_task = asyncio.create_task(enqueue())
        done, _ = await asyncio.wait({enqueuer_task}, timeout=1.5)
        assert not done, "el FOR SHARE no esperó al revincular"
        await transaction.commit()
        assert await asyncio.wait_for(enqueuer_task, timeout=10) is True
    finally:
        if transaction.is_active:
            await transaction.rollback()
        await holder.close()
        if enqueuer_task is not None and not enqueuer_task.done():
            enqueuer_task.cancel()
            await asyncio.gather(enqueuer_task, return_exceptions=True)
        await engine.dispose()
        await owner.dispose()
    assert len(await _outbox(test_db_env, user_id)) == 1
