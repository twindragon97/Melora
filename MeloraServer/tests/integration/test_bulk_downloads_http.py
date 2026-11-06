"""M14 S8-IT: `GET /me/downloads` y las rutas `/me/bulk-downloads`, por HTTP contra
PostgreSQL real y con dos usuarios.

La siembra mezcla servicios reales (`ensure_playable` para los jobs) con SQL del
propietario (lotes, items, expedientes), porque el drenador no corre y cada
estado hay que dejarlo puesto a mano. Los usuarios llevan el prefijo
`bulkdl-it-` (no `bulk-it-`, que limpia `test_bulk_download_service.py`) y se
quedan en la base como en el resto de pruebas de rutas.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx
import pytest

from melora.acquisition.models import BulkSourceKind, RequesterOrigin
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Permission, Role
from melora.identity.user_provisioning import NewUser, create_user
from tests.support.subject_digest import TEST_KEYRING
from melora.interfaces.http.app import create_app
from melora.platform.config import SEARCH_RESULT_DAILY_CAP_ENV, Settings
from melora.providers.catalog import AlbumDetail, ArtistRef, CandidateTrack
from tests.integration.test_bulk_download_service import (
    _TRUNCATE,
    _insert_playlist,
    _insert_tracks,
    _owner_execute,
    _owner_rows,
    _Services,
)

pytestmark = pytest.mark.asyncio

_LOGIN_PATH = "/api/v1/auth/login"
_PASSWORD = "correcaminos-azul-42"
_DOWNLOADS = "/api/v1/me/downloads"
_BULKS = "/api/v1/me/bulk-downloads"
_BROWSE_ID = "MPREb_test"
_SUMMARY_KEYS = {
    "total", "available", "downloading", "queued", "needs_pick", "failed", "cancelled",
}
_ROW_KEYS = {
    "job_id", "track_id", "variant_key", "state", "phase", "bytes_done", "bytes_total",
    "percent", "speed_bps", "eta_s", "failure_reason", "row_state", "resolution_id",
    "failure_class", "external_video_id", "display_snapshot", "attempt", "progress_seq",
    # M15 S8a, aditivos.
    "queue_position", "reprioritizable", "queue_wait", "bulk_id",
}


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()
    await _owner_execute(test_db_env, _TRUNCATE)
    yield
    await _owner_execute(test_db_env, _TRUNCATE)


class _FakeProvider:
    def __init__(self, album: AlbumDetail | None = None) -> None:
        self._album = album

    async def get_album(self, browse_id: str):
        return self._album

    async def aclose(self) -> None:
        return None


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def _user(
    settings: Settings, app: object, *, revoked: tuple[Permission, ...] = ()
) -> tuple[uuid.UUID, dict[str, str]]:
    username = f"bulkdl-it-{uuid.uuid4().hex[:10]}"
    account = NewUser(
        username=username, email=f"{username}@example.test", password=_PASSWORD, role=Role.LISTENER
    )
    user_id = await create_user(settings, account, TEST_KEYRING)
    for permission in revoked:
        await _owner_execute(
            settings,
            "INSERT INTO user_permission_grant (user_id, permission, granted, created_at) "
            "VALUES (:u, :p, false, now())",
            {"u": user_id, "p": permission.value},
        )
    async with _client(app) as client:
        response = await client.post(
            _LOGIN_PATH,
            json={"username": username, "password": _PASSWORD, "remember_device": False},
        )
        assert response.status_code == 200, response.json().get("code")
        return user_id, {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _get(app: object, headers: dict[str, str], path: str) -> httpx.Response:
    async with _client(app) as client:
        return await client.get(path, headers=headers)


async def _post(
    app: object, headers: dict[str, str], path: str, body: dict | None = None
) -> httpx.Response:
    async with _client(app) as client:
        return await client.post(path, headers=headers, json=body)


async def _rows(app: object, headers: dict[str, str]) -> list[dict]:
    response = await _get(app, headers, f"{_DOWNLOADS}?view=rows")
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _bulk_body(source_kind: str, source_id: str, *, acknowledge: bool = False) -> dict:
    return {
        "source": {"kind": source_kind, "id": source_id},
        "scope": "missing",
        "item_order": None,
        "acknowledge_deferral": acknowledge,
    }


# --- Siembra -----------------------------------------------------------------


async def _ensure(
    services: _Services, user: uuid.UUID, track: uuid.UUID, variant_key: str
) -> uuid.UUID:
    _, acquisition = services.make()
    result = await acquisition.ensure_playable(
        track_id=track, variant_key=variant_key, user_id=user,
        origin=RequesterOrigin.EXPLICIT_DOWNLOAD,
    )
    assert result.job_id is not None
    return result.job_id


async def _set_job(settings: Settings, job_id: uuid.UUID, sql_set: str) -> None:
    await _owner_execute(
        settings, f"UPDATE acquisition_job SET {sql_set} WHERE id = :j", {"j": job_id}
    )


async def _make_job_failed(settings: Settings, job_id: uuid.UUID) -> None:
    await _set_job(
        settings, job_id,
        "state = 'failed', failure_class = 'not_found', "
        "failure_reason = 'el proveedor no la tiene', terminal_at = now()",
    )


async def _make_available(settings: Settings, track_id: uuid.UUID) -> None:
    asset_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    await _owner_execute(
        settings,
        "INSERT INTO audio_asset (id, content_sha256, storage_ref, byte_size, container, codec, "
        "bitrate_bps, sample_rate_hz, channels, duration_ms_measured, source_kind, source_ref, "
        "acquired_at, acquired_by_source_id, state) "
        "VALUES (:id, :sha, 'ref', 1000, 'm4a', 'aac', 128000, 44100, 2, 200000, "
        "'youtube_music', 'video-id', :now, NULL, 'available')",
        {"id": asset_id, "sha": uuid.uuid4().hex, "now": now},
    )
    await _owner_execute(
        settings,
        "INSERT INTO track_asset (track_id, asset_id, is_primary, bound_by, bound_at) "
        "VALUES (:t, :a, true, 'auto', :now)",
        {"t": track_id, "a": asset_id, "now": now},
    )


async def _insert_bulk(
    settings: Settings, user: uuid.UUID, *, source_kind: str, source_ref: str,
    state: str = "active",
) -> uuid.UUID:
    bulk_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO bulk_download_request (id, user_id, source_kind, source_ref, state, item_count) "
        "VALUES (:id, :u, :k, :r, :s, 1)",
        {"id": bulk_id, "u": user, "k": source_kind, "r": source_ref, "s": state},
    )
    return bulk_id


async def _insert_item(
    settings: Settings, bulk_id: uuid.UUID, position: int, *, state: str,
    track_id: uuid.UUID | None = None, variant_key: str | None = None,
    deferred_reason: str | None = None, failure_class: str | None = None,
    resolution_id: uuid.UUID | None = None, external_video_id: str | None = None,
    display_snapshot: dict | None = None,
) -> None:
    await _owner_execute(
        settings,
        "INSERT INTO bulk_download_item (id, bulk_id, position, track_id, variant_key, "
        "external_video_id, display_snapshot, resolution_id, state, deferred_reason, "
        "failure_class) VALUES (:id, :b, :p, :t, :v, :e, CAST(:snap AS jsonb), :r, :s, :d, :f)",
        {
            "id": uuid.uuid4(), "b": bulk_id, "p": position, "t": track_id, "v": variant_key,
            "e": external_video_id, "snap": json.dumps(display_snapshot or {}),
            "r": resolution_id, "s": state, "d": deferred_reason, "f": failure_class,
        },
    )


async def _insert_pick(
    settings: Settings, user: uuid.UUID, track_id: uuid.UUID
) -> uuid.UUID:
    resolution_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO match_resolution "
        "(id, target_title, target_artists, request_kind, requested_by_user_id, state, track_id) "
        "VALUES (:id, 'T', '[]'::jsonb, 'import', :u, 'needs_choice', :t)",
        {"id": resolution_id, "u": user, "t": track_id},
    )
    return resolution_id


async def _set_artists_in_order(
    settings: Settings, track_id: uuid.UUID, names: list[str]
) -> None:
    """Sustituye los artistas de la pista; el orden de `names` es el de `position`."""
    await _owner_execute(settings, "DELETE FROM track_artist WHERE track_id = :t", {"t": track_id})
    for position, name in enumerate(names):
        artist_id = uuid.uuid4()
        await _owner_execute(
            settings,
            "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
            "VALUES (:id, :n, :nn, 1, now())",
            {"id": artist_id, "n": name, "nn": name.lower()},
        )
        await _owner_execute(
            settings,
            "INSERT INTO track_artist (track_id, artist_id, role, position) "
            "VALUES (:t, :a, :role, :p)",
            {
                "t": track_id, "a": artist_id, "p": position,
                "role": "primary" if position == 0 else "featured",
            },
        )


@dataclass(frozen=True)
class _Seed:
    """Una pista (o vídeo externo) por cada fuente de `GET /me/downloads`."""

    live: uuid.UUID
    live_job: uuid.UUID
    failed: uuid.UUID
    failed_job: uuid.UUID
    failed_but_available: uuid.UUID
    quota: uuid.UUID
    identity: uuid.UUID
    pick_item: uuid.UUID
    pick_item_resolution: uuid.UUID
    failed_item: uuid.UUID
    open_pick: uuid.UUID
    open_pick_resolution: uuid.UUID
    cancelled_batch_item: uuid.UUID
    external_video_id: str
    external_snapshot: dict

    @property
    def listed(self) -> set[uuid.UUID]:
        return {
            self.live, self.failed, self.quota, self.identity, self.pick_item,
            self.failed_item, self.open_pick,
        }

    @property
    def excluded(self) -> set[uuid.UUID]:
        return {self.failed_but_available, self.cancelled_batch_item}


async def _seed_user(settings: Settings, services: _Services, user: uuid.UUID) -> _Seed:
    tracks = await _insert_tracks(settings, 9)
    live, failed, failed_avail, quota, identity, pick, failed_item, open_pick, cancelled = tracks
    variant = {track: f"v{index}" for index, track in enumerate(tracks)}

    live_job = await _ensure(services, user, live, variant[live])
    await _set_job(settings, live_job, "state = 'downloading', phase = 'fetching'")
    failed_job = await _ensure(services, user, failed, variant[failed])
    await _make_job_failed(settings, failed_job)
    avail_job = await _ensure(services, user, failed_avail, variant[failed_avail])
    await _make_job_failed(settings, avail_job)
    await _make_available(settings, failed_avail)

    video_id = f"vid{uuid.uuid4().hex[:8]}"
    snapshot = {
        "title": f"Externa {video_id}", "artists": ["Voz Uno", "Voz Dos"],
        "duration": 201000, "thumbnail": None,
    }
    pick_resolution = await _insert_pick(settings, user, pick)
    open_resolution = await _insert_pick(settings, user, open_pick)

    bulk = await _insert_bulk(
        settings, user, source_kind="liked", source_ref=f"liked-{uuid.uuid4().hex[:6]}"
    )
    await _insert_item(settings, bulk, 0, state="deferred", deferred_reason="quota",
                       track_id=quota, variant_key=variant[quota])
    await _insert_item(settings, bulk, 1, state="deferred", deferred_reason="identity",
                       track_id=identity, variant_key=variant[identity])
    await _insert_item(settings, bulk, 2, state="needs_pick", track_id=pick,
                       variant_key=variant[pick], resolution_id=pick_resolution)
    await _insert_item(settings, bulk, 3, state="failed", failure_class="no_match",
                       track_id=failed_item, variant_key=variant[failed_item])
    await _insert_item(settings, bulk, 4, state="deferred", deferred_reason="daily_cap",
                       external_video_id=video_id, display_snapshot=snapshot)
    cancelled_bulk = await _insert_bulk(
        settings, user, source_kind="playlist", source_ref=f"cancelada-{uuid.uuid4().hex[:6]}",
        state="cancelled",
    )
    await _insert_item(settings, cancelled_bulk, 0, state="deferred", deferred_reason="quota",
                       track_id=cancelled, variant_key=variant[cancelled])

    await _set_artists_in_order(settings, quota, ["Zeta Band", "Alfa Guest"])
    return _Seed(
        live=live, live_job=live_job, failed=failed, failed_job=failed_job,
        failed_but_available=failed_avail, quota=quota, identity=identity, pick_item=pick,
        pick_item_resolution=pick_resolution, failed_item=failed_item, open_pick=open_pick,
        open_pick_resolution=open_resolution, cancelled_batch_item=cancelled,
        external_video_id=video_id, external_snapshot=snapshot,
    )


def _by_track(rows: list[dict]) -> dict[str, dict]:
    return {row["track_id"]: row for row in rows if row["track_id"] is not None}


def _track_ids(rows: list[dict]) -> set[str]:
    return set(_by_track(rows))


def _external_ids(rows: list[dict]) -> set[str]:
    return {row["external_video_id"] for row in rows if row["external_video_id"] is not None}


# --- GET /me/downloads ---------------------------------------------------------


async def test_cada_usuario_ve_solo_sus_filas_en_get_me_downloads(test_db_env: Settings) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        user_a, headers_a = await _user(test_db_env, app)
        user_b, headers_b = await _user(test_db_env, app)
        seed_a = await _seed_user(test_db_env, services, user_a)
        seed_b = await _seed_user(test_db_env, services, user_b)

        rows_a = await _rows(app, headers_a)
        rows_b = await _rows(app, headers_b)

        expected_a = {str(track) for track in seed_a.listed}
        expected_b = {str(track) for track in seed_b.listed}
        assert expected_a.isdisjoint(expected_b)
        assert _track_ids(rows_a) == expected_a
        assert _track_ids(rows_b) == expected_b
        assert _external_ids(rows_a) == {seed_a.external_video_id}
        assert _external_ids(rows_b) == {seed_b.external_video_id}
        # Ni un job ni un expediente ajeno asoma por ningún campo.
        ids_a = {row["job_id"] for row in rows_a} | {row["resolution_id"] for row in rows_a}
        ids_b = {row["job_id"] for row in rows_b} | {row["resolution_id"] for row in rows_b}
        assert (ids_a - {None}).isdisjoint(ids_b - {None})
    finally:
        await services.dispose()


async def test_cada_grupo_lleva_su_row_state_y_sus_campos(test_db_env: Settings) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        user, headers = await _user(test_db_env, app)
        seed = await _seed_user(test_db_env, services, user)

        rows = await _rows(app, headers)
        by_track = _by_track(rows)
        assert len(rows) == 8, [(r["row_state"], r["track_id"]) for r in rows]
        for row in rows:
            assert set(row) == _ROW_KEYS, set(row) ^ _ROW_KEYS
            assert "track" not in row

        live = by_track[str(seed.live)]
        assert (live["row_state"], live["state"]) == ("downloading", "downloading")
        assert live["job_id"] == str(seed.live_job)
        assert live["resolution_id"] is None and live["failure_class"] is None

        failed = by_track[str(seed.failed)]
        assert (failed["row_state"], failed["state"]) == ("failed", "failed")
        assert failed["job_id"] == str(seed.failed_job)
        assert failed["failure_class"] == "not_found"
        assert failed["failure_reason"] == "el proveedor no la tiene"

        quota = by_track[str(seed.quota)]
        assert (quota["row_state"], quota["job_id"]) == ("queued", None)
        # Los artistas salen por `position`, no por orden alfabético ni de inserción.
        assert quota["display_snapshot"] == {
            "title": "T", "artists": ["Zeta Band", "Alfa Guest"], "duration": 200000,
            "thumbnail": None,
        }

        assert by_track[str(seed.identity)]["row_state"] == "matching"
        assert by_track[str(seed.identity)]["display_snapshot"] is not None

        pick_item = by_track[str(seed.pick_item)]
        assert pick_item["row_state"] == "needs_pick"
        assert pick_item["resolution_id"] == str(seed.pick_item_resolution)

        failed_item = by_track[str(seed.failed_item)]
        assert failed_item["row_state"] == "failed"
        assert failed_item["failure_class"] == "no_match"
        assert failed_item["failure_reason"] is None

        open_pick = by_track[str(seed.open_pick)]
        assert open_pick["row_state"] == "needs_pick"
        assert open_pick["resolution_id"] == str(seed.open_pick_resolution)

        external = [row for row in rows if row["track_id"] is None]
        assert len(external) == 1
        assert external[0]["external_video_id"] == seed.external_video_id
        assert external[0]["row_state"] == "queued"
        # M27: siempre presente; sin imagen del proveedor, null.
        assert external[0]["display_snapshot"] == {**seed.external_snapshot, "artwork": None}
        assert external[0]["job_id"] is None
    finally:
        await services.dispose()


async def test_lotes_cancelados_y_fallos_de_pistas_ya_disponibles_no_aparecen(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        user, headers = await _user(test_db_env, app)
        seed = await _seed_user(test_db_env, services, user)
        # Precondición: el job fallido de la pista disponible sí existe en la base.
        failed_jobs = await _owner_rows(
            test_db_env,
            "SELECT 1 FROM acquisition_job WHERE track_id = :t AND state = 'failed'",
            {"t": seed.failed_but_available},
        )
        assert len(failed_jobs) == 1

        listed = _track_ids(await _rows(app, headers))
        for track in seed.excluded:
            assert str(track) not in listed
    finally:
        await services.dispose()


async def test_la_misma_pista_en_dos_lotes_y_una_peticion_da_una_fila_con_el_estado_mas_fuerte(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env)
    app = create_app()
    try:
        user, headers = await _user(test_db_env, app)
        tracks = await _insert_tracks(test_db_env, 3)
        strong, mid, weak = tracks
        job = await _ensure(services, user, strong, "v0")
        await _set_job(test_db_env, job, "state = 'downloading', phase = 'fetching'")

        first = await _insert_bulk(test_db_env, user, source_kind="album", source_ref="alb-1")
        second = await _insert_bulk(test_db_env, user, source_kind="playlist", source_ref="pl-1")
        for bulk_id in (first, second):
            await _insert_item(test_db_env, bulk_id, 0, state="deferred",
                               deferred_reason="quota", track_id=strong, variant_key="v0")
        # `mid`: queued (cuota) en un lote, matching (identidad) en otro -> matching: la
        # precedencia única (F5 R1c-H2) pone el diferido matching sobre el queued, igual
        # que la fila de la lista (antes Downloads decía queued).
        await _insert_item(test_db_env, first, 1, state="deferred", deferred_reason="identity",
                           track_id=mid, variant_key="v1")
        await _insert_item(test_db_env, second, 1, state="deferred", deferred_reason="quota",
                           track_id=mid, variant_key="v1")
        # `weak`: un fallo de lote y una espera de pick -> needs_pick gana a failed.
        resolution = await _insert_pick(test_db_env, user, weak)
        await _insert_item(test_db_env, first, 2, state="failed", failure_class="no_match",
                           track_id=weak, variant_key="v2")
        await _insert_item(test_db_env, second, 2, state="needs_pick", track_id=weak,
                           variant_key="v2", resolution_id=resolution)
        # La misma canción externa en los dos lotes.
        for bulk_id in (first, second):
            await _insert_item(test_db_env, bulk_id, 3, state="deferred",
                               deferred_reason="daily_cap", external_video_id="vidrepetido",
                               display_snapshot={"title": "X"})

        rows = await _rows(app, headers)

        assert len(rows) == 4, [(r["row_state"], r["track_id"]) for r in rows]
        by_track = _by_track(rows)
        assert by_track[str(strong)]["row_state"] == "downloading"
        assert by_track[str(strong)]["job_id"] == str(job)
        assert by_track[str(mid)]["row_state"] == "matching"
        assert by_track[str(weak)]["row_state"] == "needs_pick"
        assert by_track[str(weak)]["resolution_id"] == str(resolution)
        assert [r for r in rows if r["track_id"] is None][0]["external_video_id"] == "vidrepetido"
    finally:
        await services.dispose()


# --- /me/bulk-downloads de punta a punta --------------------------------------


async def test_crear_unirse_leer_y_cancelar_un_lote_con_otro_usuario_de_por_medio(
    test_db_env: Settings,
) -> None:
    app = create_app()
    user_a, headers_a = await _user(test_db_env, app)
    _, headers_b = await _user(test_db_env, app)
    tracks = await _insert_tracks(test_db_env, 3)
    playlist = await _insert_playlist(test_db_env, user_a, tracks)
    body = _bulk_body("playlist", str(playlist))

    created = await _post(app, headers_a, _BULKS, body)
    assert created.status_code == 201, created.text
    assert created.json()["result"] == "created"
    bulk = created.json()["bulk"]
    assert bulk["source"] == {"kind": "playlist", "id": str(playlist)}
    assert bulk["item_count"] == 3
    assert set(bulk["download_summary"]) == _SUMMARY_KEYS
    assert bulk["state"] != "cancelled"

    joined = await _post(app, headers_a, _BULKS, body)
    assert joined.status_code == 200, joined.text
    assert joined.json()["result"] == "joined"
    assert joined.json()["bulk"]["id"] == bulk["id"]

    listed = await _get(app, headers_a, _BULKS)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [bulk["id"]]
    single = await _get(app, headers_a, f"{_BULKS}/{bulk['id']}")
    assert single.status_code == 200
    assert single.json()["bulk"]["id"] == bulk["id"]
    # La versión de los lotes es la misma que la de "mis descargas" del usuario.
    own_version = (await _get(app, headers_a, "/api/v1/me/downloads")).json()["version"]
    assert listed.json()["version"] == single.json()["version"] == own_version

    # B no ve el lote de A: ni en su lista, ni leyendo, ni cancelando.
    assert (await _get(app, headers_b, _BULKS)).json()["items"] == []
    assert (await _get(app, headers_b, f"{_BULKS}/{bulk['id']}")).status_code == 404
    foreign_cancel = await _post(app, headers_b, f"{_BULKS}/{bulk['id']}/cancel")
    assert foreign_cancel.status_code == 404
    still = await _get(app, headers_a, f"{_BULKS}/{bulk['id']}")
    assert still.json()["bulk"]["state"] != "cancelled"

    cancelled = await _post(app, headers_a, f"{_BULKS}/{bulk['id']}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["bulk"]["id"] == bulk["id"]
    assert cancelled.json()["bulk"]["state"] == "cancelled"
    reread = await _get(app, headers_a, f"{_BULKS}/{bulk['id']}")
    assert reread.json()["bulk"]["state"] == "cancelled"


async def test_nothing_missing_devuelve_200_con_el_resumen_de_siete_claves(
    test_db_env: Settings,
) -> None:
    app = create_app()
    user, headers = await _user(test_db_env, app)
    tracks = await _insert_tracks(test_db_env, 2, available=2)
    playlist = await _insert_playlist(test_db_env, user, tracks)

    response = await _post(app, headers, _BULKS, _bulk_body("playlist", str(playlist)))

    assert response.status_code == 200, response.text
    assert response.json()["result"] == "nothing_missing"
    summary = response.json()["download_summary"]
    assert set(summary) == _SUMMARY_KEYS
    assert summary["total"] == 2 and summary["available"] == 2
    assert (await _get(app, headers, _BULKS)).json()["items"] == []


async def test_album_externo_409_con_las_cifras_en_la_raiz_y_luego_201_con_confirmacion(
    test_db_env: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(SEARCH_RESULT_DAILY_CAP_ENV, "2")
    candidates = tuple(
        CandidateTrack(
            video_id=f"vid{index:08d}", title=f"Pista {index}",
            artists=(ArtistRef("Grupo Externo"),), album_title="Disco Externo",
            duration_s=180, video_type="MUSIC_VIDEO_TYPE_ATV",
        )
        for index in range(3)
    )
    album = AlbumDetail(
        browse_id=_BROWSE_ID, title="Disco Externo", artists=(ArtistRef("Grupo Externo"),),
        year=2020, tracks=candidates,
    )
    app = create_app(catalog_provider_factory=lambda: _FakeProvider(album))
    _, headers = await _user(test_db_env, app)
    _, headers_b = await _user(test_db_env, app)

    refused = await _post(app, headers, _BULKS, _bulk_body("external_album", _BROWSE_ID))
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "bulk.deferral_not_acknowledged"
    assert (refused.json()["fits_today"], refused.json()["later"]) == (2, 1)
    assert (await _get(app, headers, _BULKS)).json()["items"] == []

    created = await _post(
        app, headers, _BULKS, _bulk_body("external_album", _BROWSE_ID, acknowledge=True)
    )
    assert created.status_code == 201, created.text
    bulk = created.json()["bulk"]
    assert bulk["source"] == {"kind": "external_album", "id": _BROWSE_ID}
    assert bulk["item_count"] == 3

    # Las tres canciones externas salen en `GET /me/downloads` del dueño, sin `track`.
    rows = await _rows(app, headers)
    assert _external_ids(rows) == {c.video_id for c in candidates}
    assert all(row["track_id"] is None and "track" not in row for row in rows)
    assert all(row["display_snapshot"]["artists"] == ["Grupo Externo"] for row in rows)
    assert await _rows(app, headers_b) == []


# --- Permisos --------------------------------------------------------------------


async def test_sin_downloads_request_el_post_da_403_y_con_solo_manage_own_se_cancela(
    test_db_env: Settings,
) -> None:
    services = _Services(test_db_env, quota=2)
    app = create_app()
    try:
        user, headers = await _user(
            test_db_env, app, revoked=(Permission.DOWNLOADS_REQUEST,)
        )
        tracks = await _insert_tracks(test_db_env, 3)
        playlist = await _insert_playlist(test_db_env, user, tracks)

        denied = await _post(app, headers, _BULKS, _bulk_body("playlist", str(playlist)))
        assert denied.status_code == 403, denied.text
        assert denied.json()["code"] == "auth.permission_denied"
        assert (await _post(app, headers, f"{_BULKS}/preview",
                            _bulk_body("playlist", str(playlist)))).status_code == 403
        assert (await _owner_rows(test_db_env, "SELECT 1 FROM bulk_download_request"))  == []

        # El lote existía de antes de perder el permiso: se sigue viendo y se puede parar.
        bulk_service, _ = services.make()
        created = await bulk_service.create_bulk(
            user_id=user, session_id=None,
            source_kind=BulkSourceKind.PLAYLIST, source_ref=str(playlist),
        )
        assert created.bulk is not None
        bulk_id = str(created.bulk.id)
        assert (await _get(app, headers, f"{_BULKS}/{bulk_id}")).status_code == 200
        assert (await _get(app, headers, _DOWNLOADS)).status_code == 403

        cancelled = await _post(app, headers, f"{_BULKS}/{bulk_id}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["bulk"]["state"] == "cancelled"
    finally:
        await services.dispose()


# --- Download all de un mix (M23b S15) -----------------------------------------


async def _insert_mix(
    settings: Settings, user_id: uuid.UUID, track_ids: list[uuid.UUID]
) -> uuid.UUID:
    mix_id = uuid.uuid4()
    await _owner_execute(
        settings,
        "INSERT INTO mix (id, user_id, kind, slot, current_generation, generated_at, "
        "is_filling, next_due_at) VALUES (:id, :u, 'discovery', 0, 1, now(), false, now())",
        {"id": mix_id, "u": user_id},
    )
    for position, track_id in enumerate(track_ids):
        await _owner_execute(
            settings,
            "INSERT INTO mix_item (mix_id, generation, position, track_id) "
            "VALUES (:m, 1, :p, :t)",
            {"m": mix_id, "p": position, "t": track_id},
        )
    return mix_id


async def _bulk_count(settings: Settings) -> int:
    rows = await _owner_rows(settings, "SELECT count(*) AS n FROM bulk_download_request")
    return rows[0]["n"]


async def test_download_all_de_tu_mix_crea_un_lote_con_sus_pistas(test_db_env: Settings) -> None:
    app = create_app()
    user, headers = await _user(test_db_env, app)
    tracks = await _insert_tracks(test_db_env, 3)
    mix = await _insert_mix(test_db_env, user, tracks)

    created = await _post(app, headers, _BULKS, _bulk_body("mix", str(mix)))

    assert created.status_code == 201, created.text
    bulk = created.json()["bulk"]
    assert bulk["source"] == {"kind": "mix", "id": str(mix)}
    assert bulk["item_count"] == 3
    items = await _owner_rows(
        test_db_env,
        "SELECT track_id FROM bulk_download_item WHERE bulk_id = :b ORDER BY position",
        {"b": uuid.UUID(bulk["id"])},
    )
    assert [row["track_id"] for row in items] == tracks


async def test_download_all_de_un_mix_ajeno_o_inexistente_es_404_y_no_crea_lote(
    test_db_env: Settings,
) -> None:
    app = create_app()
    owner, _ = await _user(test_db_env, app)
    _, headers_other = await _user(test_db_env, app)
    tracks = await _insert_tracks(test_db_env, 2)
    mix = await _insert_mix(test_db_env, owner, tracks)

    foreign = await _post(app, headers_other, _BULKS, _bulk_body("mix", str(mix)))
    missing = await _post(app, headers_other, _BULKS, _bulk_body("mix", str(uuid.uuid4())))
    foreign_preview = await _post(
        app, headers_other, f"{_BULKS}/preview", _bulk_body("mix", str(mix))
    )

    for response in (foreign, missing, foreign_preview):
        assert response.status_code == 404, response.text
        assert response.json()["code"] == "mix.not_found"
    assert await _bulk_count(test_db_env) == 0
