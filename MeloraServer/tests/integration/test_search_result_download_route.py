"""`POST /api/v1/me/downloads/search-result`, **rechazos** (M7 T6, `m7-search.md` §3.1.4).

La aplicación es la real, con el rol real y PostgreSQL (`melora_ci`); el proveedor
es un doble sin red. En cada rechazo se comprueba dos cosas: que no se escribió
nada (recuento de las seis tablas que tocaría una alta, antes y después) y si se
llamó o no al doble. Lo que importa de varios rechazos es precisamente que cortan
**antes** del proveedor.
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Permission, Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING
from melora.providers.catalog import SongDetails
from melora.providers.errors import UpstreamUnavailable

_LOGIN_PATH = "/api/v1/auth/login"
_CLICK_PATH = "/api/v1/me/downloads/search-result"
_PASSWORD = "correcaminos-azul-42"
_ATV = "MUSIC_VIDEO_TYPE_ATV"
_UGC = "MUSIC_VIDEO_TYPE_UGC"
_CAP_ENV = "MELORA_SEARCH_RESULT_DAILY_CAP"
_QUOTA_ENV = "MELORA_MAX_ACTIVE_REQUESTS_PER_USER"
_CLICKS_PER_MINUTE = 10

_VIDEO_A = "AAAAAAAAAAA"
_VIDEO_B = "BBBBBBBBBBB"

_WRITTEN_TABLES = (
    "track",
    "artist",
    "track_recording",
    "audit_event",
    "acquisition_job",
    "job_requester",
)

_TRUNCATE = (
    "TRUNCATE lastfm_loved_item, lastfm_loved_sync, mix_item, mix_candidate_resolution, recommendation_item, playlist_item, playlist_import, lastfm_love_sent, lastfm_love_queue, scrobble_outbox, lastfm_link_pending, lastfm_link, playlist, track_like, saved_album, followed_artist, followed_external_artist, bulk_download_item, bulk_download_request, listen, job_event, job_attempt, job_requester, acquisition_job, "
    "match_candidate, match_resolution, demo_catalog_row, "
    "track_recording, track_asset, audio_asset, "
    "track_artist, artist_provider_ref, album_provider_ref, album_track, track, album, artist"
)


# --- El proveedor doble -----------------------------------------------------


class _FakeProvider:
    """`get_song_details` sin red; cuenta llamadas y puede esperar a un evento."""

    def __init__(
        self,
        *,
        details: SongDetails | None = None,
        error: Exception | None = None,
        gate: asyncio.Event | None = None,
    ) -> None:
        self.details = details
        self.error = error
        self.gate = gate
        self.entered = asyncio.Event()
        self.calls: list[str] = []

    async def get_song_details(self, video_id: str) -> SongDetails:
        self.calls.append(video_id)
        self.entered.set()
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        assert self.details is not None
        return SongDetails(
            video_id=video_id,
            title=self.details.title,
            author=self.details.author,
            duration_s=self.details.duration_s,
            video_type=self.details.video_type,
            playability_status=self.details.playability_status,
        )

    async def aclose(self) -> None:
        return None


def _valid_details(**overrides: object) -> SongDetails:
    fields: dict[str, object] = {
        "video_id": "x",
        "title": "Cancion Externa",
        "author": "Grupo Externo",
        "duration_s": 200,
        "video_type": _ATV,
        "playability_status": "OK",
    }
    fields.update(overrides)
    return SongDetails(**fields)  # type: ignore[arg-type]


# --- Ayudantes --------------------------------------------------------------


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    await _owner_execute(test_db_env, "TRUNCATE audit_event, user_tombstone, security_journal_entry")
    yield
    await _owner_execute(test_db_env, _TRUNCATE)


async def _owner_execute(settings: Settings, sql: str, params: dict | None = None) -> None:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params or {})
    finally:
        await engine.dispose()


async def _counts(settings: Settings) -> dict[str, int]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return {
                table: int(await connection.scalar(text(f"SELECT count(*) FROM {table}")))
                for table in _WRITTEN_TABLES
            }
    finally:
        await engine.dispose()


async def _user(settings: Settings) -> NewUser:
    name = f"user-{uuid.uuid4().hex[:12]}"
    account = NewUser(
        username=name, email=f"{name}@example.test", password=_PASSWORD, role=Role.LISTENER
    )
    await create_user(settings, account, TEST_KEYRING)
    return account


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def _session(settings: Settings, app: object) -> tuple[NewUser, dict[str, str]]:
    account = await _user(settings)
    async with _client(app) as client:
        response = await client.post(
            _LOGIN_PATH,
            json={"username": account.username, "password": _PASSWORD, "remember_device": False},
        )
        assert response.status_code == 200, response.json().get("code")
        return account, {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _click(app: object, headers: dict[str, str], video_id: str = _VIDEO_A) -> httpx.Response:
    async with _client(app) as client:
        return await client.post(_CLICK_PATH, json={"video_id": video_id}, headers=headers)


async def _seed_active_request(settings: Settings, account: NewUser) -> None:
    """Una solicitud viva del usuario sobre una pista cualquiera (llena una cuota de 1)."""
    artist_id, track_id, job_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO artist (id, name, name_normalized, disambiguation, normalizer_version, "
        "created_at) VALUES (:a, 'Previo', 'previo', NULL, 1, now())",
        {"a": artist_id},
    )
    await _owner_execute(
        settings,
        "INSERT INTO track (id, title, title_normalized, primary_artist_id, "
        "duration_ms_canonical, isrc, version_type, explicitness, version_label, "
        "remaster_year, is_official_audio, variant_key, normalizer_version, "
        "merged_into_id, created_at) "
        "VALUES (:t, 'Previa', 'previa', :a, 200000, NULL, 'original', 'explicit', '', "
        "NULL, true, :vk, 1, NULL, now())",
        {"t": track_id, "a": artist_id, "vk": uuid.uuid4().hex},
    )
    await _owner_execute(
        settings,
        "INSERT INTO acquisition_job (id, track_id, variant_key, state) "
        "VALUES (:j, :t, :vk, 'downloading')",
        {"j": job_id, "t": track_id, "vk": uuid.uuid4().hex},
    )
    await _owner_execute(
        settings,
        "INSERT INTO job_requester (id, job_id, user_id, origin, state) "
        "SELECT :id, :j, id, 'play_confirm', 'active' FROM app_user WHERE username = :u",
        {"id": uuid.uuid4(), "j": job_id, "u": account.username},
    )


# --- 1. Sin permiso ---------------------------------------------------------


async def test_sin_downloads_request_da_403_sin_escribir_ni_llamar_al_proveedor(
    test_db_env: Settings,
) -> None:
    provider = _FakeProvider(details=_valid_details())
    app = create_app(catalog_provider_factory=lambda: provider)
    account = await _user(test_db_env)
    await _owner_execute(
        test_db_env,
        "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
        "SELECT id, :p, false, now() FROM app_user WHERE username = :u",
        {"p": Permission.DOWNLOADS_REQUEST.value, "u": account.username},
    )
    async with _client(app) as client:
        login = await client.post(
            _LOGIN_PATH,
            json={"username": account.username, "password": _PASSWORD, "remember_device": False},
        )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    before = await _counts(test_db_env)

    response = await _click(app, headers)

    assert response.status_code == 403
    assert provider.calls == []
    assert await _counts(test_db_env) == before


# --- 2. Cuota llena ---------------------------------------------------------


async def test_cuota_llena_da_429_too_many_active_requests_sin_escribir_ni_llamar_al_proveedor(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(_QUOTA_ENV, "1")
    provider = _FakeProvider(details=_valid_details())
    app = create_app(catalog_provider_factory=lambda: provider)
    account, headers = await _session(test_db_env, app)
    await _seed_active_request(test_db_env, account)
    before = await _counts(test_db_env)

    response = await _click(app, headers)

    assert response.status_code == 429
    assert response.json()["code"] == "too_many_active_requests"
    assert provider.calls == []
    assert await _counts(test_db_env) == before


# --- 3. El undécimo clic ----------------------------------------------------


async def test_el_undecimo_clic_en_un_minuto_da_429_rate_limited_sin_llegar_al_proveedor(
    test_db_env: Settings,
) -> None:
    provider = _FakeProvider(error=UpstreamUnavailable("caido"))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)
    before = await _counts(test_db_env)

    first = [(await _click(app, headers)).status_code for _ in range(_CLICKS_PER_MINUTE)]
    assert first == [503] * _CLICKS_PER_MINUTE
    assert len(provider.calls) == _CLICKS_PER_MINUTE

    eleventh = await _click(app, headers)

    assert eleventh.status_code == 429
    assert eleventh.json()["code"] == "rate_limited"
    assert "retry-after" in eleventh.headers
    assert len(provider.calls) == _CLICKS_PER_MINUTE
    assert await _counts(test_db_env) == before


# --- 4. Clic en vuelo -------------------------------------------------------


async def test_segundo_clic_simultaneo_da_409_al_momento_y_el_registro_se_libera_si_el_proveedor_falla(
    test_db_env: Settings,
) -> None:
    gate = asyncio.Event()
    provider = _FakeProvider(error=UpstreamUnavailable("caido"), gate=gate)
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)
    before = await _counts(test_db_env)

    first = asyncio.create_task(_click(app, headers))
    await asyncio.wait_for(provider.entered.wait(), timeout=10)

    second = await asyncio.wait_for(_click(app, headers), timeout=10)

    assert second.status_code == 409
    assert second.json()["code"] == "search_result_click_in_flight"
    assert provider.calls == [_VIDEO_A]

    gate.set()
    first_response = await asyncio.wait_for(first, timeout=10)
    assert first_response.status_code == 503
    assert first_response.json()["code"] == "provider_unavailable"

    third = await _click(app, headers)

    assert third.status_code == 503
    assert provider.calls == [_VIDEO_A, _VIDEO_A]
    assert await _counts(test_db_env) == before


# --- 5. Tope diario ---------------------------------------------------------


async def test_tope_diario_alcanzado_da_429_en_r0_y_en_rs_sin_llamar_al_proveedor(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(_CAP_ENV, "1")
    provider = _FakeProvider(details=_valid_details())
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)

    ok = await _click(app, headers, _VIDEO_A)
    assert ok.status_code == 202, ok.json()
    assert provider.calls == [_VIDEO_A]
    before = await _counts(test_db_env)

    reused = await _click(app, headers, _VIDEO_A)  # R0: el vídeo ya está en la pool
    created = await _click(app, headers, _VIDEO_B)  # RS: el vídeo es nuevo

    for response in (reused, created):
        assert response.status_code == 429
        assert response.json()["code"] == "search_result_daily_cap_reached"
        assert response.json()["limit"] == 1
    assert provider.calls == [_VIDEO_A]
    assert await _counts(test_db_env) == before


# --- 6. video_id inválido ---------------------------------------------------


@pytest.mark.parametrize("video_id", ["corto", "demasiado-largo-xx", "con espacios", "áááááááááááá", ""])
async def test_video_id_invalido_da_422_sin_llamar_al_proveedor(
    test_db_env: Settings, video_id: str
) -> None:
    provider = _FakeProvider(details=_valid_details())
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)
    before = await _counts(test_db_env)

    response = await _click(app, headers, video_id)

    assert response.status_code == 422
    assert provider.calls == []
    assert await _counts(test_db_env) == before


# --- 7. Vídeo no oficial ----------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"video_type": _UGC},
        {"video_type": None},
        {"playability_status": "UNPLAYABLE"},
        {"playability_status": None},
    ],
)
async def test_video_no_oficial_o_no_reproducible_da_422_y_no_escribe(
    test_db_env: Settings, overrides: dict
) -> None:
    provider = _FakeProvider(details=_valid_details(**overrides))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)
    before = await _counts(test_db_env)

    response = await _click(app, headers)

    assert response.status_code == 422
    assert response.json()["code"] == "video_not_official"
    assert provider.calls == [_VIDEO_A]
    assert await _counts(test_db_env) == before


# --- 8. Sin duración --------------------------------------------------------


async def test_sin_duracion_da_422_video_duration_missing_y_no_hay_pista(
    test_db_env: Settings,
) -> None:
    provider = _FakeProvider(details=_valid_details(duration_s=None))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)
    before = await _counts(test_db_env)

    response = await _click(app, headers)

    assert response.status_code == 422
    assert response.json()["code"] == "video_duration_missing"
    assert provider.calls == [_VIDEO_A]
    assert await _counts(test_db_env) == before
    assert before["track"] == 0


# --- 9. Proveedor caído -----------------------------------------------------


async def test_proveedor_caido_da_503_provider_unavailable_y_no_escribe(
    test_db_env: Settings,
) -> None:
    provider = _FakeProvider(error=UpstreamUnavailable("caido"))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)
    before = await _counts(test_db_env)

    response = await _click(app, headers)

    assert response.status_code == 503
    assert response.json()["code"] == "provider_unavailable"
    assert "retry-after" in response.headers
    assert provider.calls == [_VIDEO_A]
    assert await _counts(test_db_env) == before


# --- 4b. El registro se libera aunque el manejador lance algo inesperado ----


async def test_el_registro_de_clic_en_vuelo_se_libera_aunque_el_manejador_lance_una_excepcion_inesperada(
    test_db_env: Settings,
) -> None:
    """`UpstreamUnavailable` la traduce el manejador, así que no llega a la ruta:
    para que el `finally` de la ruta importe, el doble lanza algo que nadie traduce."""
    provider = _FakeProvider(error=RuntimeError("fallo inesperado"))
    app = create_app(catalog_provider_factory=lambda: provider)
    _, headers = await _session(test_db_env, app)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        first = await client.post(_CLICK_PATH, json={"video_id": _VIDEO_A}, headers=headers)
        second = await client.post(_CLICK_PATH, json={"video_id": _VIDEO_A}, headers=headers)

    assert first.status_code == 500
    assert second.status_code == 500
    assert provider.calls == [_VIDEO_A, _VIDEO_A]
