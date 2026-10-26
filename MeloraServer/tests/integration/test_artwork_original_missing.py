"""R-M1 / H4 (M27 F2): una carátula `available` sin original en disco vuelve a `pending`.

Contra `melora_ci`: el `UPDATE` condicional de `ServableArtworkReader.mark_original_missing`,
su idempotencia, su carrera, y que el claim de fondo (`ArtworkFetchStore.claim_next`) pueda
reclamar la fila después.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from melora.media.artwork_fetch_store import ArtworkFetchStore
from melora.media.artwork_servable import ServableArtworkReader
from tests.integration.test_artwork_ingest import (  # noqa: F401  (fixtures y ayudas de T1)
    _artwork_row,
    _seed,
    app_engine,
    owner_engine,
    server,
)
from tests.integration.test_artwork_route import (  # noqa: F401
    _bytes_url,
    _clean_catalog,
    _get,
    _renew,
    make_client,
)
from tests.integration.test_media_audio_endpoint import _cuenta_y_sesion

_HASH = "ab" * 32


async def _available_without_file(owner_engine, name: str = "huerfana") -> uuid.UUID:  # noqa: F811
    # Sin fichero en disco: la raíz de medios temporal está vacía.
    return await _seed(owner_engine, name, state="available", content_hash=_HASH)


async def test_available_without_original_goes_pending_once(
    make_client, test_db_env, owner_engine  # noqa: F811
) -> None:
    client = make_client()
    header, _, _ = await _cuenta_y_sesion(client, test_db_env)
    artwork_id = await _available_without_file(owner_engine)
    (element,) = await _renew(client, header, artwork_id)
    assert element["state"] == "available"

    response = await _get(client, _bytes_url(element))

    assert response.status_code == 404
    assert response.json()["code"] == "artwork.pending"
    row = await _artwork_row(owner_engine, artwork_id)
    assert row["state"] == "pending"
    assert row["content_hash"] is None
    assert row["evicted_at"] is not None
    assert row["last_accessed_at"] > row["evicted_at"]
    assert row["fetch_attempts"] == 0
    assert row["next_attempt_at"] is None
    assert row["fetch_claimed_until"] is None

    # La segunda petición ya no ve `available`: no hay segunda transición.
    again = await _get(client, _bytes_url(element))
    assert again.status_code == 404
    assert again.json()["code"] == "artwork.pending"
    after = await _artwork_row(owner_engine, artwork_id)
    assert after["evicted_at"] == row["evicted_at"]
    assert after["last_accessed_at"] == row["last_accessed_at"]



async def test_mark_original_missing_is_conditional_and_idempotent(
    app_engine, owner_engine  # noqa: F811
) -> None:
    reader = ServableArtworkReader(app_engine)
    artwork_id = await _available_without_file(owner_engine)

    assert await reader.mark_original_missing(artwork_id, "cd" * 32) is False  # otro hash
    assert (await _artwork_row(owner_engine, artwork_id))["state"] == "available"
    assert await reader.mark_original_missing(artwork_id, _HASH) is True
    assert await reader.mark_original_missing(artwork_id, _HASH) is False
    assert (await _artwork_row(owner_engine, artwork_id))["state"] == "pending"


async def test_pending_row_is_not_touched_by_mark_original_missing(
    app_engine, owner_engine  # noqa: F811
) -> None:
    reader = ServableArtworkReader(app_engine)
    artwork_id = await _seed(owner_engine, "pendiente", state="pending", content_hash=_HASH)

    assert await reader.mark_original_missing(artwork_id, _HASH) is False
    row = await _artwork_row(owner_engine, artwork_id)
    assert row["state"] == "pending" and row["evicted_at"] is None


async def test_concurrent_marks_make_a_single_transition(
    app_engine, owner_engine  # noqa: F811
) -> None:
    reader = ServableArtworkReader(app_engine)
    artwork_id = await _available_without_file(owner_engine)

    async with asyncio.timeout(20):
        results = await asyncio.gather(
            *(reader.mark_original_missing(artwork_id, _HASH) for _ in range(8))
        )

    assert sorted(results) == [False] * 7 + [True]
    assert (await _artwork_row(owner_engine, artwork_id))["state"] == "pending"


async def test_row_marked_missing_is_reclaimed_by_the_background_claim(
    app_engine, owner_engine  # noqa: F811
) -> None:
    artwork_id = await _available_without_file(owner_engine)
    assert await ServableArtworkReader(app_engine).mark_original_missing(artwork_id, _HASH)

    claimed = await ArtworkFetchStore(app_engine).claim_next(lease_seconds=30)

    assert claimed is not None and claimed.artwork_id == artwork_id
    assert await ArtworkFetchStore(app_engine).claim_next(lease_seconds=30) is None
