"""`materialize_search_result` (M7 S17b) contra PostgreSQL real y con el rol de la aplicación.

Las filas ajenas (pistas, mapeos, eventos antiguos) se siembran con el
propietario; la transacción bajo prueba corre con `melora_app`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

import melora.catalog.search_result_materialization as materialization
from melora.audit.entry import AuditAction
from melora.audit.search_result_audit import SearchResultDailyCapReachedError
from melora.catalog.search_result_materialization import materialize_search_result
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.errors import DatabaseUnavailableError
from melora.providers.catalog import ArtistRef, SongDetails
from tests.integration.seed_playback import TABLAS_DE_CATALOGO, insertar_pista
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

_USERNAME_PREFIX = "s17b-"
_VIDEO_ID = "dQw4w9WgXcQ"
_CONFIRMED = AuditAction.CATALOG_SEARCH_RESULT_CONFIRMED.value
_REUSED = AuditAction.CATALOG_SEARCH_RESULT_REUSED.value
_LOW_ARTIST_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")
_HIGH_ARTIST_ID = uuid.UUID("ffffffff-0000-4000-8000-000000000001")
_SESSION_ID = uuid.uuid4()

_INSERT_USER_SQL = text(
    "INSERT INTO app_user "
    "(id, username, email, display_name, password_hash, role, status, created_at, updated_at, "
    "subject_digest, digest_key_version) "
    "VALUES (:id, :username, :email, :username, "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
    f"'listener', 'active', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
)
_INSERT_EVENT_SQL = text(
    "INSERT INTO audit_event ("
    "id, occurred_at, action, outcome, actor_kind, actor_user_id, actor_display_name, "
    "actor_role_at_time, change_summary, retention_days_at_insert"
    ") VALUES (:id, :occurred_at, :action, 'succeeded', 'user', :user_id, 'x', 'listener', "
    "CAST('{}' AS jsonb), 730)"
)


class _CreditProvider:
    """Sólo `get_first_artist_credit`: lo único del proveedor que usa la alta."""

    def __init__(self, credit: ArtistRef | None) -> None:
        self.credit = credit
        self.calls: list[str] = []

    async def get_first_artist_credit(self, video_id: str) -> ArtistRef | None:
        self.calls.append(video_id)
        return self.credit


def _details(**overrides: Any) -> SongDetails:
    fields: dict[str, Any] = {
        "video_id": _VIDEO_ID,
        "title": "Never Gonna Give You Up",
        "author": "Rick Astley",
        "duration_s": 213,
        "video_type": "MUSIC_VIDEO_TYPE_ATV",
        "playability_status": "OK",
    }
    fields.update(overrides)
    return SongDetails(**fields)


async def _owner_run(
    settings: Settings, sql: Any, params: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                result = await connection.execute(
                    text(sql) if isinstance(sql, str) else sql, params or {}
                )
                return [dict(row) for row in result.mappings()] if result.returns_rows else []
    finally:
        await engine.dispose()


async def _clean(settings: Settings) -> None:
    await _owner_run(settings, f"TRUNCATE audit_event, user_tombstone, security_journal_entry, {TABLAS_DE_CATALOGO}")
    await _owner_run(
        settings,
        "DELETE FROM app_user WHERE username LIKE :prefix",
        {"prefix": f"{_USERNAME_PREFIX}%"},
    )


@pytest.fixture(autouse=True)
async def _clean_database(test_db_env: Settings):
    await apply_migrations()
    await _clean(test_db_env)
    yield
    await _clean(test_db_env)


@pytest.fixture
async def app_engine(test_db_env: Settings):
    engine = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    yield engine
    await engine.dispose()


async def _make_user(settings: Settings) -> uuid.UUID:
    user_id = uuid.uuid4()
    username = f"{_USERNAME_PREFIX}{user_id.hex[:12]}"
    await _owner_run(
        settings,
        _INSERT_USER_SQL,
        {"id": user_id, "username": username, "email": f"{username}@example.test"},
    )
    return user_id


async def _seed_audit_event(settings: Settings, user_id: uuid.UUID, action: str) -> None:
    await _owner_run(
        settings,
        _INSERT_EVENT_SQL,
        {
            "id": uuid.uuid4(),
            "occurred_at": datetime.now(timezone.utc),
            "action": action,
            "user_id": user_id,
        },
    )


async def _seed_foreign_recording(settings: Settings, video_id: str = _VIDEO_ID) -> uuid.UUID:
    """Una pista ajena con su mapeo, con una confianza y una `resolution_id` reconocibles."""
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                track_id = await insertar_pista(connection)
                await connection.execute(
                    text(
                        "INSERT INTO track_recording (id, track_id, video_id, confidence) "
                        "VALUES (:id, :track_id, :video_id, 'asserted')"
                    ),
                    {"id": uuid.uuid4(), "track_id": track_id, "video_id": video_id},
                )
                return track_id
    finally:
        await engine.dispose()


async def _count(settings: Settings, table: str) -> int:
    rows = await _owner_run(settings, f"SELECT count(*) AS n FROM {table}")
    return int(rows[0]["n"])


async def _audit_actions(settings: Settings) -> list[str]:
    rows = await _owner_run(
        settings,
        "SELECT action FROM audit_event WHERE action IN (:confirmed, :reused) ORDER BY action",
        {"confirmed": _CONFIRMED, "reused": _REUSED},
    )
    return [row["action"] for row in rows]


async def _recordings(settings: Settings) -> list[dict[str, Any]]:
    return await _owner_run(settings, "SELECT * FROM track_recording ORDER BY id")


async def _materialize(
    engine: AsyncEngine, user_id: uuid.UUID, *, cap: int = 100, details: SongDetails | None = None
):
    return await materialize_search_result(
        engine,
        user_id=user_id,
        session_id=_SESSION_ID,
        details=details or _details(),
        cap=cap,
        provider=_CreditProvider(None),  # type: ignore[arg-type]
    )


async def test_rs_crea_artista_pista_track_artist_mapeo_y_auditoria_de_alta(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user = await _make_user(test_db_env)

    result = await _materialize(app_engine, user)

    assert result.kind == "created"
    tracks = await _owner_run(test_db_env, "SELECT * FROM track")
    artists = await _owner_run(test_db_env, "SELECT * FROM artist")
    links = await _owner_run(test_db_env, "SELECT * FROM track_artist")
    recordings = await _recordings(test_db_env)
    assert [t["id"] for t in tracks] == [result.track_id]
    assert tracks[0]["title"] == "Never Gonna Give You Up"
    assert tracks[0]["duration_ms_canonical"] == 213_000
    assert [a["name"] for a in artists] == ["Rick Astley"]
    assert tracks[0]["primary_artist_id"] == artists[0]["id"]
    assert [(l["track_id"], l["artist_id"], l["role"], l["position"]) for l in links] == [
        (result.track_id, artists[0]["id"], "primary", 1)
    ]
    assert len(recordings) == 1
    assert recordings[0]["track_id"] == result.track_id
    assert recordings[0]["video_id"] == _VIDEO_ID
    assert recordings[0]["confidence"] == "matched_manual"
    assert recordings[0]["resolution_id"] is None
    assert await _audit_actions(test_db_env) == [_CONFIRMED]
    event = (await _owner_run(test_db_env, "SELECT * FROM audit_event WHERE action = :a",
                              {"a": _CONFIRMED}))[0]
    assert event["actor_user_id"] == user
    assert event["resource_id"] == str(result.track_id)


async def test_rs_sin_canal_no_reutiliza_el_homonimo_y_crea_un_artista_nuevo(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user = await _make_user(test_db_env)
    for artist_id in (_HIGH_ARTIST_ID, _LOW_ARTIST_ID):
        await _owner_run(
            test_db_env,
            "INSERT INTO artist (id, name, name_normalized, disambiguation, normalizer_version, "
            "created_at) VALUES (:id, 'Rick Astley', 'rick astley', NULL, 1, now())",
            {"id": artist_id},
        )

    result = await _materialize(app_engine, user)

    tracks = await _owner_run(test_db_env, "SELECT * FROM track")
    assert [t["id"] for t in tracks] == [result.track_id]
    # D-206: nunca se reutiliza por nombre; los homónimos sembrados quedan como estaban.
    assert tracks[0]["primary_artist_id"] not in (_HIGH_ARTIST_ID, _LOW_ARTIST_ID)
    assert await _count(test_db_env, "artist") == 3
    assert await _count(test_db_env, "artist_provider_ref") == 0
    assert await _count(test_db_env, "musicbrainz_lookup") == 0


async def test_r0_devuelve_la_pista_existente_sin_tocar_su_mapeo(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user = await _make_user(test_db_env)
    existing_track = await _seed_foreign_recording(test_db_env)
    before = await _recordings(test_db_env)

    result = await _materialize(app_engine, user)

    assert (result.track_id, result.kind) == (existing_track, "reused")
    assert await _recordings(test_db_env) == before
    assert before[0]["confidence"] == "asserted"
    assert await _count(test_db_env, "track") == 1
    assert await _count(test_db_env, "artist") == 1
    assert await _audit_actions(test_db_env) == [_REUSED]


async def test_r0_sigue_merged_into_hasta_la_pista_vigente(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user = await _make_user(test_db_env)
    retired = await _seed_foreign_recording(test_db_env)
    survivor = await _seed_foreign_recording(test_db_env, video_id="otroVideo123")
    await _owner_run(
        test_db_env,
        "UPDATE track SET merged_into_id = :survivor WHERE id = :retired",
        {"survivor": survivor, "retired": retired},
    )

    result = await _materialize(app_engine, user)

    assert (result.track_id, result.kind) == (survivor, "reused")


async def test_el_tope_alcanzado_rechaza_antes_de_r0_y_no_escribe_nada(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user = await _make_user(test_db_env)
    await _seed_foreign_recording(test_db_env)
    await _seed_audit_event(test_db_env, user, _REUSED)
    before = await _audit_actions(test_db_env)

    with pytest.raises(SearchResultDailyCapReachedError):
        await _materialize(app_engine, user, cap=1)

    assert await _audit_actions(test_db_env) == before == [_REUSED]
    assert await _count(test_db_env, "track") == 1


async def test_el_tope_alcanzado_tambien_rechaza_el_alta(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user = await _make_user(test_db_env)
    await _seed_audit_event(test_db_env, user, _CONFIRMED)

    with pytest.raises(SearchResultDailyCapReachedError):
        await _materialize(app_engine, user, cap=1)

    assert await _count(test_db_env, "track") == 0
    assert await _count(test_db_env, "artist") == 0


async def test_si_la_auditoria_falla_la_identidad_se_deshace(
    test_db_env: Settings, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await _make_user(test_db_env)

    async def failing_audit(*_args: Any, **_kwargs: Any) -> None:
        raise OperationalError("INSERT audit_event", {}, Exception("fallo forzado"))

    monkeypatch.setattr(materialization, "record_search_result_confirmed", failing_audit)

    with pytest.raises(DatabaseUnavailableError):
        await _materialize(app_engine, user)

    for table in ("artist", "track", "track_artist", "track_recording"):
        assert await _count(test_db_env, table) == 0, table
    assert await _audit_actions(test_db_env) == []


def _inject_foreign_recording_before_step_5(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, *, also_seed_event_for: uuid.UUID | None
) -> dict[str, uuid.UUID]:
    """Entre R0 y el paso 5 aparece el mapeo de otra petición (el espía va en el paso 3)."""
    winner: dict[str, uuid.UUID] = {}
    original = materialization.resolve_artist_for_insert

    async def spy(*args: Any, **kwargs: Any):
        if "track_id" not in winner:
            winner["track_id"] = await _seed_foreign_recording(settings)
            if also_seed_event_for is not None:
                await _seed_audit_event(settings, also_seed_event_for, _REUSED)
        return await original(*args, **kwargs)

    monkeypatch.setattr(materialization, "resolve_artist_for_insert", spy)
    return winner


async def test_la_carrera_no_deja_huerfanos_y_cuenta_una_sola_reutilizacion(
    test_db_env: Settings, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await _make_user(test_db_env)
    winner = _inject_foreign_recording_before_step_5(
        monkeypatch, test_db_env, also_seed_event_for=None
    )

    result = await _materialize(app_engine, user)

    assert (result.track_id, result.kind) == (winner["track_id"], "reused")
    # Solo la pista y el artista del ganador (sembrados aparte): la del perdedor se deshizo.
    assert await _count(test_db_env, "track") == 1
    assert await _count(test_db_env, "artist") == 1
    assert await _count(test_db_env, "track_artist") == 0
    recordings = await _recordings(test_db_env)
    assert [r["track_id"] for r in recordings] == [winner["track_id"]]
    assert recordings[0]["confidence"] == "asserted"
    assert await _audit_actions(test_db_env) == [_REUSED]


async def test_el_clic_que_pierde_la_carrera_es_rechazado_por_el_tope_repetido(
    test_db_env: Settings, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await _make_user(test_db_env)
    # Con 0 eventos el paso 1 pasa; durante la carrera otra petición del mismo
    # usuario escribe el suyo, y el tope repetido lo ve.
    _inject_foreign_recording_before_step_5(
        monkeypatch, test_db_env, also_seed_event_for=user
    )

    with pytest.raises(SearchResultDailyCapReachedError):
        await _materialize(app_engine, user, cap=1)

    assert await _count(test_db_env, "track") == 1
    assert await _count(test_db_env, "artist") == 1
    assert await _audit_actions(test_db_env) == [_REUSED]  # solo el sembrado
