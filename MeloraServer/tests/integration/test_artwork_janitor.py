"""M27 T4: el janitor de carátulas (promoción y desalojo) contra `melora_ci`.

Es la primera vez que el SQL de `media/artwork_janitor.py` corre contra PostgreSQL: la
consulta de referencias con el alias resuelto, la CTE `picked ... FOR UPDATE OF a SKIP
LOCKED` más el `UPDATE` que vuelve a comprobar, y los permisos de `melora_app`. Los
ficheros viven en un `tmp_path`. Toda espera lleva tope de tiempo.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.media.artwork_fetch_store import ArtworkFetchStore
from melora.media.artwork_files import artwork_root, derivative_path, original_path
from melora.media.artwork_ingest import ArtworkStorageLimits
from melora.media.artwork_janitor import ArtworkJanitor, ArtworkJanitorStore
from melora.media.artwork_profiles import ARTWORK_PROFILE_NAMES
from melora.media.artwork_refs import ArtworkRefs
from melora.platform.config import Settings
from tests.integration.test_artwork_backfill import _user_id  # noqa: F401
from tests.integration.test_artwork_chain import _album, _artist, _track  # noqa: F401
from tests.integration.test_artwork_ingest import (  # noqa: F401  (fixtures y ayudas de T1)
    FakeImageServer,
    _artwork_row,
    _bounded,
    _cover_fetcher,
    _jpeg,
    _seed,
    app_engine,
    owner_engine,
    server,
)
from tests.integration.test_artwork_route import _clean_catalog  # noqa: F401  (autouse)

_PROFILE = sorted(ARTWORK_PROFILE_NAMES)[0]
_PLENTY = ArtworkStorageLimits(storage_budget_bytes=10**12, min_free_bytes=0)


def _days_ago(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


def _janitor(
    app_engine: AsyncEngine,  # noqa: F811
    media_root: Path,
    limits: ArtworkStorageLimits = _PLENTY,
) -> ArtworkJanitor:
    return ArtworkJanitor(
        store=ArtworkJanitorStore(app_engine),
        storage_usage=ArtworkFetchStore(app_engine).storage_usage,
        media_root=media_root,
        limits=limits,
        free_bytes=lambda _path: 10**12,
    )


def _write_files(media_root: Path, content_hash: str) -> tuple[Path, Path]:
    root = artwork_root(media_root)
    original = original_path(root, content_hash, "jpg")
    derivative = derivative_path(root, content_hash, _PROFILE)
    original.parent.mkdir(parents=True, exist_ok=True)
    original.write_bytes(b"original")
    derivative.write_bytes(b"derivado")
    return original, derivative


async def _published(
    owner_engine: AsyncEngine,  # noqa: F811
    media_root: Path,
    name: str,
    *,
    days_old: int = 8,
    persistence: str = "temporary_ttl",
    byte_size: int = 100,
    content: bytes | None = None,
) -> tuple[uuid.UUID, str, tuple[Path, Path]]:
    """Una `available` con BlurHash y sus ficheros en disco."""
    content_hash = hashlib.sha256(content or name.encode()).hexdigest()
    artwork_id = await _seed(
        owner_engine,
        name,
        content_hash=content_hash,
        mime_type="image/jpeg",
        width=64,
        height=64,
        byte_size=byte_size,
        state="available",
        blurhash="LEHV6nWB2yk8pyo0adR*.7kCMdnj",
        persistence=persistence,
        last_accessed_at=_days_ago(days_old),
    )
    return artwork_id, content_hash, _write_files(media_root, content_hash)


async def _like(owner_engine: AsyncEngine, settings: Settings, track_id: uuid.UUID) -> None:  # noqa: F811
    user_id = await _user_id(owner_engine, settings)
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO track_like (user_id, track_id) VALUES (:u, :t)"),
            {"u": user_id, "t": track_id},
        )


async def _track_with_cover(
    owner_engine: AsyncEngine,  # noqa: F811
    *,
    track_cover: uuid.UUID | None = None,
    album_cover: uuid.UUID | None = None,
) -> uuid.UUID:
    artist_id = await _artist(owner_engine)
    album_id = await _album(owner_engine, artist_id, album_cover)
    return await _track(owner_engine, artist_id, [album_id], track_cover)


# --- 1. caducada sin referencias: se desaloja -----------------------------------------


async def test_una_temporal_caducada_sin_referencias_se_desaloja_y_conserva_fila_y_blurhash(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, tmp_path: Path  # noqa: F811
) -> None:
    artwork_id, _, files = await _published(owner_engine, tmp_path, "caducada")
    assert all(path.exists() for path in files)

    await _bounded(_janitor(app_engine, tmp_path).run_once())

    row = await _artwork_row(owner_engine, artwork_id)
    assert row["state"] == "pending"
    assert row["content_hash"] is None
    assert row["evicted_at"] is not None
    assert row["blurhash"] == "LEHV6nWB2yk8pyo0adR*.7kCMdnj"
    assert row["persistence"] == "temporary_ttl"
    assert not any(path.exists() for path in files)


async def test_una_temporal_no_caducada_no_se_toca_con_presupuesto_de_sobra(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, tmp_path: Path  # noqa: F811
) -> None:
    artwork_id, content_hash, files = await _published(
        owner_engine, tmp_path, "reciente", days_old=1
    )

    await _bounded(_janitor(app_engine, tmp_path).run_once())

    row = await _artwork_row(owner_engine, artwork_id)
    assert (row["state"], row["content_hash"], row["evicted_at"]) == ("available", content_hash, None)
    assert all(path.exists() for path in files)


# --- 2-4. referencias: se promueve ----------------------------------------------------


async def test_una_referenciada_por_un_like_se_promueve_y_no_se_desaloja(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, test_db_env: Settings, tmp_path: Path  # noqa: F811
) -> None:
    artwork_id, content_hash, files = await _published(owner_engine, tmp_path, "con-like")
    await _like(owner_engine, test_db_env, await _track_with_cover(owner_engine, track_cover=artwork_id))

    await _bounded(_janitor(app_engine, tmp_path).run_once())

    row = await _artwork_row(owner_engine, artwork_id)
    assert (row["persistence"], row["state"], row["content_hash"]) == (
        "persistent",
        "available",
        content_hash,
    )
    assert row["evicted_at"] is None
    assert all(path.exists() for path in files)


async def test_un_like_en_una_pista_sin_portada_propia_promueve_la_del_album(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, test_db_env: Settings, tmp_path: Path  # noqa: F811
) -> None:
    album_cover, _, files = await _published(owner_engine, tmp_path, "del-album")
    await _like(owner_engine, test_db_env, await _track_with_cover(owner_engine, album_cover=album_cover))

    await _bounded(_janitor(app_engine, tmp_path).run_once())

    row = await _artwork_row(owner_engine, album_cover)
    assert (row["persistence"], row["state"]) == ("persistent", "available")
    assert all(path.exists() for path in files)


async def test_la_presencia_en_el_catalogo_sola_no_hace_persistente_una_portada(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, tmp_path: Path  # noqa: F811
) -> None:
    album_cover, _, files = await _published(owner_engine, tmp_path, "solo-catalogo")
    await _track_with_cover(owner_engine, album_cover=album_cover)  # sin like ni nada

    await _bounded(_janitor(app_engine, tmp_path).run_once())

    row = await _artwork_row(owner_engine, album_cover)
    assert (row["persistence"], row["state"], row["content_hash"]) == ("temporary_ttl", "pending", None)
    assert not any(path.exists() for path in files)


async def test_una_referencia_a_un_alias_promueve_a_la_superviviente(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, test_db_env: Settings, tmp_path: Path  # noqa: F811
) -> None:
    survivor_id, content_hash, files = await _published(owner_engine, tmp_path, "superviviente")
    alias_id = await _seed(owner_engine, "alias")
    async with owner_engine.begin() as connection:
        await connection.execute(
            text("UPDATE artwork SET merged_into_id = :s WHERE id = :a"),
            {"s": survivor_id, "a": alias_id},
        )
    # La pista apunta al alias, no a la superviviente.
    await _like(owner_engine, test_db_env, await _track_with_cover(owner_engine, track_cover=alias_id))

    await _bounded(_janitor(app_engine, tmp_path).run_once())

    survivor = await _artwork_row(owner_engine, survivor_id)
    assert (survivor["persistence"], survivor["state"], survivor["content_hash"]) == (
        "persistent",
        "available",
        content_hash,
    )
    assert survivor["evicted_at"] is None
    assert all(path.exists() for path in files)


# --- 5. la referencia que llega en medio ----------------------------------------------


async def test_una_referencia_en_una_transaccion_concurrente_impide_el_desalojo(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, test_db_env: Settings, tmp_path: Path  # noqa: F811
) -> None:
    """Simulación lo más cercana posible desde fuera de la sentencia.

    La transacción A bloquea la fila (`FOR UPDATE`) y añade el like **sin confirmar**; el
    janitor corre entonces: `picked` usa `SKIP LOCKED` y no la toca. No se puede
    interponer una transacción *dentro* de una sola sentencia, así que el `AND NOT EXISTS`
    repetido en el `UPDATE` no se aísla aquí: lo que se comprueba es el resultado
    observable. Tras confirmar A, la pasada siguiente la promueve en vez de desalojarla.
    """
    artwork_id, content_hash, files = await _published(owner_engine, tmp_path, "carrera")
    track_id = await _track_with_cover(owner_engine, track_cover=artwork_id)
    user_id = await _user_id(owner_engine, test_db_env)
    store = ArtworkJanitorStore(app_engine)

    async with owner_engine.connect() as holder:
        await holder.execute(text("SELECT 1 FROM artwork WHERE id = :id FOR UPDATE"), {"id": artwork_id})
        await holder.execute(
            text("INSERT INTO track_like (user_id, track_id) VALUES (:u, :t)"),
            {"u": user_id, "t": track_id},
        )
        evicted = await _bounded(asyncio.wait_for(store.evict_expired(), timeout=5))
        assert evicted == ()
        await holder.commit()

    row = await _artwork_row(owner_engine, artwork_id)
    assert (row["state"], row["content_hash"]) == ("available", content_hash)
    assert all(path.exists() for path in files)

    await _bounded(_janitor(app_engine, tmp_path).run_once())

    row = await _artwork_row(owner_engine, artwork_id)
    assert (row["persistence"], row["state"], row["content_hash"]) == (
        "persistent",
        "available",
        content_hash,
    )
    assert all(path.exists() for path in files)


# --- 6. la vuelta tras el desalojo ----------------------------------------------------


async def test_una_desalojada_no_se_reclama_hasta_que_alguien_la_ve_y_al_volver_queda_available(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,  # noqa: F811
    server: FakeImageServer,  # noqa: F811
    tmp_path: Path,
) -> None:
    content = _jpeg((30, 90, 200))
    artwork_id, content_hash, _ = await _published(
        owner_engine, tmp_path, "vuelve", content=content
    )
    server.serve("vuelve", content)
    await _bounded(_janitor(app_engine, tmp_path).run_once())
    evicted = await _artwork_row(owner_engine, artwork_id)
    assert evicted["state"] == "pending"
    fetcher = _cover_fetcher(app_engine, server, tmp_path)

    # El fondo no la reclama: nadie la ha visto desde el desalojo.
    assert await _bounded(fetcher.process_next()) is False
    assert server.requested_paths == []

    # Una vista (`touch`), aun dentro de la guarda de un día, la devuelve al fondo.
    await _bounded(ArtworkRefs(app_engine).touch([artwork_id]))
    touched = await _artwork_row(owner_engine, artwork_id)
    assert touched["last_accessed_at"] > touched["evicted_at"]

    assert await _bounded(fetcher.process_next()) is True

    row = await _artwork_row(owner_engine, artwork_id)
    assert row["state"] == "available"
    assert row["content_hash"] == content_hash
    assert row["evicted_at"] is None
    assert row["merged_into_id"] is None
    assert original_path(artwork_root(tmp_path), content_hash, "jpg").read_bytes() == content


async def test_el_fetch_through_reclama_una_desalojada_sin_esperar_a_la_vista(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,  # noqa: F811
    server: FakeImageServer,  # noqa: F811
    tmp_path: Path,
) -> None:
    content = _jpeg((200, 90, 30))
    artwork_id, content_hash, _ = await _published(
        owner_engine, tmp_path, "a-demanda", content=content
    )
    server.serve("a-demanda", content)
    await _bounded(_janitor(app_engine, tmp_path).run_once())

    await _bounded(_cover_fetcher(app_engine, server, tmp_path).fetch_through(artwork_id, 10))

    row = await _artwork_row(owner_engine, artwork_id)
    assert (row["state"], row["content_hash"], row["evicted_at"]) == ("available", content_hash, None)


async def test_si_los_bytes_al_volver_tienen_el_hash_de_otra_fila_colapsa_en_ella(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,  # noqa: F811
    server: FakeImageServer,  # noqa: F811
    tmp_path: Path,
) -> None:
    content = _jpeg((120, 120, 30))
    evicted_id, _, _ = await _published(owner_engine, tmp_path, "desalojada", content=content)
    server.serve("desalojada", content)
    await _bounded(_janitor(app_engine, tmp_path).run_once())
    # Mientras estaba fuera, otra fila publicó esos mismos bytes.
    owner_id, content_hash, owner_files = await _published(
        owner_engine, tmp_path, "otra-dueña", days_old=0, content=content
    )
    await _bounded(ArtworkRefs(app_engine).touch([evicted_id]))
    fetcher = _cover_fetcher(app_engine, server, tmp_path)

    assert await _bounded(fetcher.process_next()) is True

    row = await _artwork_row(owner_engine, evicted_id)
    owner = await _artwork_row(owner_engine, owner_id)
    assert row["merged_into_id"] == owner_id
    assert row["content_hash"] is None
    assert row["fetch_claimed_until"] is None
    assert (owner["state"], owner["content_hash"], owner["merged_into_id"]) == (
        "available",
        content_hash,
        None,
    )
    assert all(path.exists() for path in owner_files)


# --- 7. presupuesto -------------------------------------------------------------------


async def test_con_un_presupuesto_diminuto_el_lru_desaloja_temporales_y_nunca_una_persistente(
    app_engine: AsyncEngine,
    owner_engine: AsyncEngine,  # noqa: F811
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    persistent_id, persistent_hash, persistent_files = await _published(
        owner_engine, tmp_path, "fija", days_old=30, persistence="persistent", byte_size=1000
    )
    temporaries = [
        await _published(owner_engine, tmp_path, f"temporal-{age}", days_old=age, byte_size=1000)
        for age in (3, 2, 1)  # no caducadas: sólo las saca el presupuesto
    ]
    tiny = ArtworkStorageLimits(storage_budget_bytes=1, min_free_bytes=0)

    with caplog.at_level(logging.WARNING, logger="melora.media.artwork_janitor"):
        await _bounded(_janitor(app_engine, tmp_path, tiny).run_once())

    for temporary_id, _, files in temporaries:
        row = await _artwork_row(owner_engine, temporary_id)
        assert (row["state"], row["content_hash"]) == ("pending", None)
        assert not any(path.exists() for path in files)
    row = await _artwork_row(owner_engine, persistent_id)
    assert (row["persistence"], row["state"], row["content_hash"]) == (
        "persistent",
        "available",
        persistent_hash,
    )
    assert all(path.exists() for path in persistent_files)
    assert "no queda nada temporal que desalojar" in caplog.text


async def test_el_lru_desaloja_primero_la_menos_reciente(
    app_engine: AsyncEngine, owner_engine: AsyncEngine, tmp_path: Path  # noqa: F811
) -> None:
    oldest_id, _, _ = await _published(owner_engine, tmp_path, "vieja", days_old=3)
    newest_id, newest_hash, _ = await _published(owner_engine, tmp_path, "nueva", days_old=1)

    evicted = await _bounded(ArtworkJanitorStore(app_engine).evict_lru(limit=1))

    assert [item.artwork_id for item in evicted] == [oldest_id]
    assert (await _artwork_row(owner_engine, newest_id))["content_hash"] == newest_hash
