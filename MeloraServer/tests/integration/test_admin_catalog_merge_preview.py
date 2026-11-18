"""`GET /api/v1/admin/catalog/{kind}/{id}/merge-preview` contra `melora_ci` (M24d S6c, spec §2.2, §4.3, §4.5, §5.3).

La prueba que importa es que la vista previa **acierte**: `_preview_then_merge` pide la vista previa, fusiona de
verdad con `catalog_merge_tracks` (0071) y compara con lo que quedó en `catalog_merge`. Reutiliza la siembra de
`test_admin_catalog_duplicates` (un artista compartido explícito, porque `insertar_pista` crea uno por pista).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.integration.test_admin_catalog_duplicates import _Catalog, catalog  # noqa: F401
from tests.integration.test_catalog_merge_tracks_skeleton import _CALL_SQL, _write_audit
from tests.integration.test_me_password_end_to_end import (  # noqa: F401  (fixtures: pytest las resuelve por nombre)
    _Account,
    _Env,
    _account,
    client,
    env,
)

_DETAIL_KEYS = {
    "id", "title", "artist_name", "featured", "artwork", "duration_ms", "version_type", "version_label",
    "explicitness", "albums", "video_id", "audio_state", "created_at",
}
_BODY_KEYS = {
    "absorbed", "survivor", "audio_outcome", "cancels_download", "warnings", "blocked", "suggested_survivor_id",
}


@pytest.fixture
async def seeded(env: _Env, catalog: _Catalog) -> AsyncIterator[_Catalog]:  # noqa: F811
    """Tras la prueba borra lo que el merge real escribe (diario, eventos, auditoría) antes de que `catalog` limpie."""
    yield catalog
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text("DELETE FROM job_event WHERE job_id IN (SELECT id FROM acquisition_job WHERE track_id = ANY(:t))"),
            {"t": catalog.track_ids},
        )
        await connection.execute(text("DELETE FROM catalog_merge"))


def _url(absorbed: uuid.UUID, into: uuid.UUID, kind: str = "track") -> str:
    return f"/api/v1/admin/catalog/{kind}/{absorbed}/merge-preview?into={into}"


async def _job(env: _Env, track_id: uuid.UUID, state: str) -> None:
    now = datetime.now(timezone.utc)
    async with env.owner_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO acquisition_job (id, track_id, variant_key, state, failure_class, terminal_at, "
                "created_at, first_eligible_at) VALUES (:id, :t, :vk, :s, NULL, NULL, :now, :now)"
            ),
            {"id": uuid.uuid4(), "t": track_id, "vk": uuid.uuid4().hex, "s": state, "now": now},
        )


async def _get(client: httpx.AsyncClient, admin: _Account, absorbed: uuid.UUID, into: uuid.UUID) -> dict[str, Any]:
    response = await client.get(_url(absorbed, into), headers=admin.headers)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


async def _real_merge(env: _Env, admin: _Account, absorbed: uuid.UUID, survivor: uuid.UUID) -> dict[str, Any]:
    """El merge de verdad: una transacción con `melora_app`, su auditoría y la llamada. Devuelve lo que dejó."""
    merge_id = uuid.uuid4()
    engine = create_async_engine(env.settings.app_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await _write_audit(connection, (admin.user_id, admin.session_id), absorbed, merge_id)
            await connection.execute(
                _CALL_SQL,
                {"merge_id": str(merge_id), "absorbed": str(absorbed), "survivor": str(survivor), "reason": None},
            )
    finally:
        await engine.dispose()
    async with env.owner_engine.connect() as connection:
        row = (
            await connection.execute(
                text("SELECT audio_outcome, download_cancelled FROM catalog_merge WHERE id = :id"), {"id": merge_id}
            )
        ).mappings().one()
    return dict(row)


async def _preview_then_merge(
    env: _Env, client: httpx.AsyncClient, admin: _Account, absorbed: uuid.UUID, survivor: uuid.UUID
) -> tuple[dict[str, Any], dict[str, Any]]:
    preview = await _get(client, admin, absorbed, survivor)
    return preview, await _real_merge(env, admin, absorbed, survivor)


async def test_audio_outcome_keep_survivor_matches_the_real_merge(
    env: _Env, client: httpx.AsyncClient, seeded: _Catalog
) -> None:
    admin = await _account(env, "owner")
    artist_id = await seeded.artist()
    absorbed = await seeded.track(artist_id, primary_audio=True)
    survivor = await seeded.track(artist_id, primary_audio=True)

    preview, merged = await _preview_then_merge(env, client, admin, absorbed, survivor)

    assert preview["audio_outcome"] == "keep_survivor"
    assert merged["audio_outcome"] == preview["audio_outcome"]


async def test_audio_outcome_take_absorbed_matches_the_real_merge(
    env: _Env, client: httpx.AsyncClient, seeded: _Catalog
) -> None:
    admin = await _account(env, "owner")
    artist_id = await seeded.artist()
    absorbed = await seeded.track(artist_id, primary_audio=True)
    # Un audio disponible pero no principal no es «tener audio» (§4.3): es el caso que separa las dos definiciones.
    survivor = await seeded.track(artist_id, secondary_audio=True)

    preview, merged = await _preview_then_merge(env, client, admin, absorbed, survivor)

    assert preview["audio_outcome"] == "take_absorbed"
    assert merged["audio_outcome"] == preview["audio_outcome"]


async def test_audio_outcome_none_matches_the_real_merge(
    env: _Env, client: httpx.AsyncClient, seeded: _Catalog
) -> None:
    admin = await _account(env, "owner")
    artist_id = await seeded.artist()
    absorbed = await seeded.track(artist_id, secondary_audio=True)
    survivor = await seeded.track(artist_id)

    preview, merged = await _preview_then_merge(env, client, admin, absorbed, survivor)

    assert preview["audio_outcome"] == "none"
    assert merged["audio_outcome"] == preview["audio_outcome"]


async def test_response_has_a_closed_shape(env: _Env, client: httpx.AsyncClient, seeded: _Catalog) -> None:
    admin = await _account(env, "owner")
    first, second = await seeded.pair(0)

    body = await _get(client, admin, first, second)

    assert set(body) == _BODY_KEYS
    assert set(body["absorbed"]) == _DETAIL_KEYS
    assert set(body["survivor"]) == _DETAIL_KEYS
    assert body["blocked"] is None
    assert body["absorbed"]["id"] == str(first) and body["survivor"]["id"] == str(second)
    assert body["absorbed"]["audio_state"] == "none"


@pytest.mark.parametrize("state, cancels", [
    ("queued", True), ("paused", True), ("downloading", True), ("validating", False),
])
async def test_cancels_download_matches_the_real_merge(
    env: _Env, client: httpx.AsyncClient, seeded: _Catalog, state: str, cancels: bool
) -> None:
    admin = await _account(env, "owner")
    first, second = await seeded.pair(0)
    await _job(env, first, state)

    preview, merged = await _preview_then_merge(env, client, admin, first, second)

    assert preview["cancels_download"] is cancels
    assert merged["download_cancelled"] is preview["cancels_download"]


async def test_cancels_download_is_false_when_only_the_survivor_downloads(
    env: _Env, client: httpx.AsyncClient, seeded: _Catalog
) -> None:
    admin = await _account(env, "owner")
    first, second = await seeded.pair(0)
    await _job(env, second, "queued")

    preview, merged = await _preview_then_merge(env, client, admin, first, second)

    assert preview["cancels_download"] is False
    assert merged["download_cancelled"] is False


async def test_suggested_survivor_is_the_one_with_audio_else_the_oldest(
    env: _Env, client: httpx.AsyncClient, seeded: _Catalog
) -> None:
    admin = await _account(env, "owner")
    artist_id = await seeded.artist()
    older = await seeded.track(artist_id)
    newer = await seeded.track(artist_id, primary_audio=True)
    tied_older = await seeded.track(artist_id)
    tied_newer = await seeded.track(artist_id)

    # Con audio: la newer, pidan el par como lo pidan (el servidor no impone el orden).
    for absorbed, survivor in ((older, newer), (newer, older)):
        assert (await _get(client, admin, absorbed, survivor))["suggested_survivor_id"] == str(newer)
    # Empate: la más antigua, en los dos órdenes.
    for absorbed, survivor in ((tied_older, tied_newer), (tied_newer, tied_older)):
        assert (await _get(client, admin, absorbed, survivor))["suggested_survivor_id"] == str(tied_older)


async def test_warnings_and_a_different_variant_does_not_block(
    env: _Env, client: httpx.AsyncClient, seeded: _Catalog
) -> None:
    admin = await _account(env, "owner")
    same_variant = uuid.uuid4().hex
    quiet = await seeded.pair(3000, variant_key=same_variant)
    long_gap = await seeded.pair(3001, variant_key=same_variant)
    differing = await seeded.pair(0)  # `variant_key` aleatorio distinto en cada pista

    assert (await _get(client, admin, *quiet))["warnings"] == []
    assert (await _get(client, admin, *long_gap))["warnings"] == ["duration_over_3s"]
    body = await _get(client, admin, *differing)
    assert body["warnings"] == ["variant_differs"]
    assert body["blocked"] is None


async def test_errors(env: _Env, client: httpx.AsyncClient, seeded: _Catalog) -> None:
    admin = await _account(env, "owner")
    listener = await _account(env, "listener")
    first, second = await seeded.pair(0)
    ghost = uuid.uuid4()

    assert (await client.get(_url(first, ghost), headers=admin.headers)).status_code == 404
    assert (await client.get(_url(ghost, first), headers=admin.headers)).status_code == 404
    assert (await client.get(_url(first, first), headers=admin.headers)).status_code == 422
    assert (await client.get(_url(first, second), headers=listener.headers)).status_code == 403
    # `kind=artist` ya no esta cerrado (S12-4): con ids de PISTA no encuentra artistas, y la ruta lo dice como 404 normal.
    artist = await client.get(_url(first, second, kind="artist"), headers=admin.headers)
    assert artist.status_code == 404
    assert artist.json()["code"] == "not_found"
    # `album` no es un tipo fusionable (el esquema no tiene columna de fusion): el `Literal["track", "artist"]` de la
    # ruta lo rechaza como 422 de validacion, no como 404 (medido), y no es una puerta "pendiente".
    assert (await client.get(_url(first, second, kind="album"), headers=admin.headers)).status_code == 422

    await _real_merge(env, admin, first, second)
    assert (await client.get(_url(first, second), headers=admin.headers)).status_code == 404
    assert (await client.get(_url(second, first), headers=admin.headers)).status_code == 404
