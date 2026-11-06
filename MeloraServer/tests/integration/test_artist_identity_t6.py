"""Identidad de artista (M10 S21-S24 + S28) contra PostgreSQL real, T6.

Tres bloques: el relleno `backfill_provider_ids` con el motor de `melora_app`
(como lo hace la CLI), la referencia que escribe una coincidencia confirmada por
la ruta HTTP real (S28) y la reutilización del artista al materializar un
resultado de búsqueda por clic (S23). Lo que ya cubren
`test_search_result_materialization*.py` no se repite aquí.

Las filas ajenas se siembran con el propietario; lo que se prueba corre con la
aplicación.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from melora.catalog.artist_backfill import BackfillSummary, backfill_provider_ids
from melora.catalog.artist_identity import channels_of_artist, resolve_catalog_artists
from melora.catalog.search_result_materialization import materialize_search_result
from melora.data.migrate import apply_migrations
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from melora.providers.catalog import ArtistRef, CandidateTrack, SongDetails
from melora.providers.errors import ProviderError
from tests.integration.seed_playback import TABLAS_DE_CATALOGO, insertar_pista
from tests.integration.test_matching_routes import (
    _FakeProvider,
    _client,
    _cuenta,
    _entrar,
    _insertar_pista,
)

_ATV = "MUSIC_VIDEO_TYPE_ATV"
_OMV = "MUSIC_VIDEO_TYPE_OMV"
_SESSION_ID = uuid.uuid4()
_USERNAME_PREFIX = "t6-"


def _channel(letter: str) -> str:
    """Un id de artista con la forma que acepta `is_artist_browse_id`: `UC` + 22."""
    return "UC" + letter * 22


class _FakeBackfillProvider:
    """`get_song_details` por `video_id`; cuenta las llamadas."""

    def __init__(
        self, details: dict[str, SongDetails | ProviderError], *, credit_name: str = "Artista"
    ) -> None:
        self._details = details
        self._credit_name = credit_name
        self.calls: list[str] = []

    async def get_first_artist_credit(self, video_id: str) -> ArtistRef | None:
        outcome = self._details[video_id]
        if isinstance(outcome, ProviderError) or outcome.channel_id is None:
            return None
        return ArtistRef(self._credit_name, outcome.channel_id)

    async def get_song_details(self, video_id: str) -> SongDetails:
        self.calls.append(video_id)
        outcome = self._details[video_id]
        if isinstance(outcome, ProviderError):
            raise outcome
        return outcome


def _song(video_id: str, video_type: str, channel_id: str | None) -> SongDetails:
    return SongDetails(
        video_id=video_id, title="t", author="a", duration_s=100,
        video_type=video_type, playability_status="OK", channel_id=channel_id,
    )



class _NoCreditExpected:
    """Proveedor de la alta: un canal ya referenciado no debe pedir el crédito."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def get_first_artist_credit(self, video_id: str) -> ArtistRef | None:
        self.calls.append(video_id)
        return None


async def _owner_run(
    settings: Settings, sql: str, params: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(text(sql), params or {})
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


async def _seed_artist(
    settings: Settings, *, video_id: str | None = None, channel: str | None = None
) -> uuid.UUID:
    """Un artista con una pista; con `video_id`, la pista tiene grabación; con `channel`, ref."""
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            track_id = await insertar_pista(connection)
            artist_id = await connection.scalar(
                text("SELECT primary_artist_id FROM track WHERE id = :id"), {"id": track_id}
            )
            if video_id is not None:
                await connection.execute(
                    text(
                        "INSERT INTO track_recording (id, track_id, video_id, confidence) "
                        "VALUES (:id, :track_id, :video_id, 'asserted')"
                    ),
                    {"id": uuid.uuid4(), "track_id": track_id, "video_id": video_id},
                )
            if channel is not None:
                await connection.execute(
                    text(
                        "INSERT INTO artist_provider_ref (artist_id, provider, external_id, "
                        "confidence) VALUES (:a, 'youtube_music', :c, 'provider_declared')"
                    ),
                    {"a": artist_id, "c": channel},
                )
            return artist_id
    finally:
        await engine.dispose()


async def _refs(settings: Settings) -> list[tuple[uuid.UUID, str]]:
    rows = await _owner_run(
        settings, "SELECT artist_id, external_id FROM artist_provider_ref ORDER BY external_id"
    )
    return [(r["artist_id"], r["external_id"]) for r in rows]


async def _lookups(settings: Settings) -> list[tuple[str, str]]:
    rows = await _owner_run(
        settings, "SELECT channel_id, status FROM musicbrainz_lookup ORDER BY channel_id"
    )
    return [(r["channel_id"], r["status"]) for r in rows]


async def _run(
    engine: AsyncEngine, provider: _FakeBackfillProvider, *, dry_run: bool = False
) -> BackfillSummary:
    return await backfill_provider_ids(engine, provider, limit=None, dry_run=dry_run)


# --- 1. El relleno contra SQL real --------------------------------------------


async def test_backfill_atv_escribe_ref_y_encola_la_consulta_con_el_rol_de_la_aplicacion(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    artist_a = await _seed_artist(test_db_env, video_id="vidAAAAAAAA")
    provider = _FakeBackfillProvider({"vidAAAAAAAA": _song("vidAAAAAAAA", _ATV, _channel("a"))})

    summary = await _run(app_engine, provider)

    async with app_engine.connect() as connection:
        role = await connection.scalar(text("SELECT current_user"))
    assert role == test_db_env.db_app.user
    assert role != test_db_env.db_owner.user
    assert (summary.examined, summary.filled, summary.conflicts) == (1, 1, 0)
    assert await _refs(test_db_env) == [(artist_a, _channel("a"))]
    assert await _lookups(test_db_env) == [(_channel("a"), "pending")]
    ref = (await _owner_run(test_db_env, "SELECT confidence FROM artist_provider_ref"))[0]
    assert ref["confidence"] == "provider_declared"


async def test_backfill_credito_con_otro_nombre_no_escribe_y_se_cuenta(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    await _seed_artist(test_db_env, video_id="vidAAAAAAAA")
    provider = _FakeBackfillProvider(
        {"vidAAAAAAAA": _song("vidAAAAAAAA", _ATV, _channel("a"))}, credit_name="Lady Gaga"
    )

    summary = await _run(app_engine, provider)

    assert (summary.examined, summary.name_mismatch, summary.filled) == (1, 1, 0)
    assert await _refs(test_db_env) == []
    assert await _lookups(test_db_env) == []


async def test_backfill_un_videoclip_no_escribe_nada_y_se_cuenta(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    await _seed_artist(test_db_env, video_id="vidBBBBBBBB")
    provider = _FakeBackfillProvider({"vidBBBBBBBB": _song("vidBBBBBBBB", _OMV, _channel("b"))})

    summary = await _run(app_engine, provider)

    assert provider.calls == ["vidBBBBBBBB"]
    assert (summary.examined, summary.not_official_audio, summary.filled) == (1, 1, 0)
    assert await _refs(test_db_env) == []
    assert await _lookups(test_db_env) == []


async def test_backfill_artista_sin_grabacion_se_cuenta_y_no_se_llama_al_proveedor(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    await _owner_run(
        test_db_env,
        "INSERT INTO artist (id, name, name_normalized, disambiguation, normalizer_version, "
        "created_at) VALUES (:id, 'Sin grabacion', 'sin grabacion', NULL, 1, now())",
        {"id": uuid.uuid4()},
    )
    provider = _FakeBackfillProvider({})

    summary = await _run(app_engine, provider)

    assert provider.calls == []
    assert (summary.examined, summary.without_recording) == (0, 1)
    assert await _refs(test_db_env) == []
    assert await _lookups(test_db_env) == []


async def test_backfill_canal_de_otro_artista_es_conflicto_y_no_escribe(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    owner_artist = await _seed_artist(test_db_env, video_id="vidEEEEEEEE", channel=_channel("d"))
    await _seed_artist(test_db_env, video_id="vidDDDDDDDD")
    provider = _FakeBackfillProvider({"vidDDDDDDDD": _song("vidDDDDDDDD", _ATV, _channel("d"))})

    summary = await _run(app_engine, provider)

    assert provider.calls == ["vidDDDDDDDD"]
    assert (summary.examined, summary.conflicts, summary.filled) == (1, 1, 0)
    assert await _refs(test_db_env) == [(owner_artist, _channel("d"))]
    assert await _lookups(test_db_env) == []


async def test_backfill_dry_run_no_escribe_y_cuenta_lo_que_haria(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    owner_artist = await _seed_artist(test_db_env, video_id="vidEEEEEEEE", channel=_channel("d"))
    await _seed_artist(test_db_env, video_id="vidAAAAAAAA")
    await _seed_artist(test_db_env, video_id="vidDDDDDDDD")
    provider = _FakeBackfillProvider(
        {
            "vidAAAAAAAA": _song("vidAAAAAAAA", _ATV, _channel("a")),
            "vidDDDDDDDD": _song("vidDDDDDDDD", _ATV, _channel("d")),
        }
    )

    summary = await _run(app_engine, provider, dry_run=True)

    assert (summary.examined, summary.would_fill, summary.conflicts, summary.filled) == (
        2, 1, 1, 0,
    )
    assert await _refs(test_db_env) == [(owner_artist, _channel("d"))]
    assert await _lookups(test_db_env) == []


async def test_backfill_segunda_pasada_es_idempotente(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    artist_a = await _seed_artist(test_db_env, video_id="vidAAAAAAAA")
    await _seed_artist(test_db_env, video_id="vidBBBBBBBB")
    provider = _FakeBackfillProvider(
        {
            "vidAAAAAAAA": _song("vidAAAAAAAA", _ATV, _channel("a")),
            "vidBBBBBBBB": _song("vidBBBBBBBB", _OMV, _channel("b")),
        }
    )
    first = await _run(app_engine, provider)
    refs_after_first = await _refs(test_db_env)
    lookups_after_first = await _lookups(test_db_env)
    provider.calls.clear()

    second = await _run(app_engine, provider)

    assert (first.examined, first.filled) == (2, 1)
    # A ya tiene referencia: no se vuelve a examinar ni a llamar al proveedor por él.
    assert (second.examined, second.filled, second.not_official_audio) == (1, 0, 1)
    assert provider.calls == ["vidBBBBBBBB"]
    assert await _refs(test_db_env) == refs_after_first == [(artist_a, _channel("a"))]
    assert await _lookups(test_db_env) == lookups_after_first


# --- 2. S28 por la ruta real de la coincidencia -------------------------------


def _atv_high(video_id: str, channel: str | None) -> CandidateTrack:
    """Coincidencia perfecta con audio oficial (banda Alta) y el canal del artista."""
    return CandidateTrack(
        video_id=video_id,
        title="Halcyon Drift",
        artists=(ArtistRef("Nebula Choir", provider_id=channel),),
        album_title="Glass Orbit",
        duration_s=150,
        explicit=False,
        video_type=_ATV,
    )


async def _resolve(settings: Settings, track_id: uuid.UUID, candidate: CandidateTrack) -> None:
    app = create_app(catalog_provider_factory=lambda: _FakeProvider((candidate,)))
    async with _client(app) as client:
        headers = await _entrar(client, await _cuenta(settings))
        response = await client.post(f"/api/v1/tracks/{track_id}/resolution", headers=headers)
    assert response.status_code == 201, response.json()
    assert response.json()["state"] == "resolved_auto"


async def _seeded_track(settings: Settings) -> tuple[uuid.UUID, uuid.UUID]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            track_id = await _insertar_pista(connection)
            artist_id = await connection.scalar(
                text("SELECT primary_artist_id FROM track WHERE id = :id"), {"id": track_id}
            )
            return track_id, artist_id
    finally:
        await engine.dispose()


async def _recordings(settings: Settings, track_id: uuid.UUID) -> list[tuple[str, str]]:
    rows = await _owner_run(
        settings,
        "SELECT video_id, confidence FROM track_recording WHERE track_id = :id",
        {"id": track_id},
    )
    return [(r["video_id"], r["confidence"]) for r in rows]


async def test_s28_coincidencia_atv_en_banda_alta_apunta_el_canal_al_artista(
    test_db_env: Settings,
) -> None:
    track_id, artist_id = await _seeded_track(test_db_env)

    await _resolve(test_db_env, track_id, _atv_high("ccccccccccc", _channel("c")))

    assert await _recordings(test_db_env, track_id) == [("ccccccccccc", "matched_auto")]
    assert await _refs(test_db_env) == [(artist_id, _channel("c"))]
    assert await _lookups(test_db_env) == [(_channel("c"), "pending")]


async def test_s28_artista_que_ya_tiene_referencia_no_recibe_otra(
    test_db_env: Settings,
) -> None:
    track_id, artist_id = await _seeded_track(test_db_env)
    await _owner_run(
        test_db_env,
        "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
        "VALUES (:a, 'youtube_music', :c, 'provider_declared')",
        {"a": artist_id, "c": _channel("o")},
    )

    await _resolve(test_db_env, track_id, _atv_high("ccccccccccc", _channel("c")))

    assert await _recordings(test_db_env, track_id) == [("ccccccccccc", "matched_auto")]
    assert await _refs(test_db_env) == [(artist_id, _channel("o"))]
    assert await _lookups(test_db_env) == []


async def test_s28_canal_de_otro_artista_no_se_escribe_pero_la_coincidencia_se_registra(
    test_db_env: Settings,
) -> None:
    track_id, _ = await _seeded_track(test_db_env)
    other_artist = await _seed_artist(test_db_env, channel=_channel("c"))

    await _resolve(test_db_env, track_id, _atv_high("ccccccccccc", _channel("c")))

    assert await _recordings(test_db_env, track_id) == [("ccccccccccc", "matched_auto")]
    assert await _refs(test_db_env) == [(other_artist, _channel("c"))]
    assert await _lookups(test_db_env) == []


async def test_canal_con_ref_propia_a_a_y_mbid_de_b_es_de_a_y_no_de_b(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    artist_a = await _seed_artist(test_db_env, channel=_channel("a"))
    artist_b = await _seed_artist(test_db_env)
    mbid = uuid.uuid4()
    await _owner_run(
        test_db_env,
        "INSERT INTO artist_provider_ref (artist_id, provider, external_id, confidence) "
        "VALUES (:b, 'musicbrainz', :m, 'provider_declared')",
        {"b": artist_b, "m": str(mbid)},
    )
    await _owner_run(
        test_db_env,
        "INSERT INTO musicbrainz_lookup (channel_id, status, mbid) VALUES (:c, 'resolved', :m)",
        {"c": _channel("a"), "m": mbid},
    )

    async with app_engine.connect() as connection:
        resolved = await resolve_catalog_artists(connection, [_channel("a")])
        channels_of_a = await channels_of_artist(connection, artist_a)
        channels_of_b = await channels_of_artist(connection, artist_b)

    assert resolved == {_channel("a"): artist_a}
    assert channels_of_a == [_channel("a")]
    assert channels_of_b == []


# --- 3. Clic: el canal conocido reutiliza el artista --------------------------


async def test_clic_sobre_un_atv_cuyo_canal_ya_es_de_un_artista_reutiliza_ese_artista(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    existing = await _seed_artist(test_db_env, channel=_channel("r"))
    username = f"{_USERNAME_PREFIX}{uuid.uuid4().hex[:12]}"
    user_id = uuid.uuid4()
    await _owner_run(
        test_db_env,
        "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
        "created_at, updated_at, subject_digest, digest_key_version) VALUES (:id, :u, :e, :u, "
        "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
        "'listener', 'active', now(), now(), "
        "sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)",
        {"id": user_id, "u": username, "e": f"{username}@example.test"},
    )
    artists_before = len(await _owner_run(test_db_env, "SELECT id FROM artist"))
    details = SongDetails(
        video_id="dQw4w9WgXcQ",
        title="Never Gonna Give You Up",
        author="Un nombre distinto",
        duration_s=213,
        video_type=_ATV,
        playability_status="OK",
        channel_id=_channel("r"),
    )

    provider = _NoCreditExpected()
    result = await materialize_search_result(
        app_engine,
        user_id=user_id,
        session_id=_SESSION_ID,
        details=details,
        cap=100,
        provider=provider,  # type: ignore[arg-type]
    )

    track = (
        await _owner_run(
            test_db_env,
            "SELECT primary_artist_id FROM track WHERE id = :id",
            {"id": result.track_id},
        )
    )[0]
    assert track["primary_artist_id"] == existing
    assert len(await _owner_run(test_db_env, "SELECT id FROM artist")) == artists_before
    assert await _refs(test_db_env) == [(existing, _channel("r"))]
    assert provider.calls == []  # canal ya referenciado: sin llamada extra
