"""`LovedLikeWriter` contra PostgreSQL real (M22b I-S5a), con el motor del rol `api` (`melora_app`).

El propietario siembra usuario, vinculo, items, señales y pistas; el escritor corre con la app, de modo que una
concesion de columna que falte (track_like, lastfm_love_sent, lastfm_loved_item) fallaria aqui.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.lastfm.loved_item_store import LovedItemStore
from melora.lastfm.loved_like_writer import LikeWriteResult, LovedLikeWriter
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

LOVED_AT = datetime(2024, 3, 1, 12, 0, tzinfo=timezone.utc)
OTHER_AT = datetime(2020, 1, 1, 0, 0, tzinfo=timezone.utc)
ARTIST_KEY = "artist"


class Harness:
    def __init__(self, owner, app) -> None:
        self.owner = owner
        self.app = app
        self.writer = LovedLikeWriter(app)
        self.user_ids: list[uuid.UUID] = []
        self.artist_ids: list[uuid.UUID] = []

    async def user(self) -> uuid.UUID:
        user_id = uuid.uuid4()
        tag = user_id.hex[:10]
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
                    "created_at, updated_at, subject_digest, digest_key_version) VALUES (:id, :n, :e, 'Like', "
                    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                    f"'listener', 'active', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
                ),
                {"id": user_id, "n": f"llw-{tag}", "e": f"llw-{tag}@example.test"},
            )
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                    "session_key_ciphertext, session_key_key_version, status) "
                    "VALUES (:u, :n, :k, :c, 1, 'linked')"
                ),
                {"u": user_id, "n": f"Llw{tag}", "k": f"llw{tag}", "c": b"\x01sk"},
            )
            await connection.execute(
                text("INSERT INTO lastfm_loved_sync (user_id) VALUES (:u)"), {"u": user_id}
            )
        self.user_ids.append(user_id)
        return user_id

    async def track(self) -> uuid.UUID:
        artist_id, track_id = uuid.uuid4(), uuid.uuid4()
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO artist (id, name, name_normalized, normalizer_version, created_at) "
                    "VALUES (:id, 'Artist', 'artist', 1, now())"
                ),
                {"id": artist_id},
            )
            await connection.execute(
                text(
                    "INSERT INTO track (id, title, title_normalized, primary_artist_id, duration_ms_canonical, "
                    "version_type, explicitness, version_label, is_official_audio, variant_key, "
                    "normalizer_version, created_at) VALUES (:id, 'T', 't', :a, 200000, 'original', "
                    "'explicit', '', true, :v, 1, now())"
                ),
                {"id": track_id, "a": artist_id, "v": f"v-{track_id.hex[:8]}"},
            )
        self.artist_ids.append(artist_id)
        return track_id

    async def item(self, user_id: uuid.UUID, title: str = "song", **columns) -> None:
        """Item `resolved` con pista, salvo que `columns` diga otra cosa."""
        if "resolution_state" not in columns:
            columns["resolution_state"] = "resolved"
            columns.setdefault("track_id", await self.track())
        names = "".join(f", {name}" for name in columns)
        values = "".join(f", :{name}" for name in columns)
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, "
                    f"normalizer_version, resolution_class{names}) "
                    f"VALUES (:u, '{ARTIST_KEY}', :t, 'Artist Name', 'Title {title}', 1, 'loved_bulk'{values})"
                ),
                {"u": user_id, "t": title, **columns},
            )

    async def signal(self, user_id: uuid.UUID, title: str = "song") -> None:
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, "
                    "artist_name, title, event_at, seen_pass, normalizer_version) "
                    "VALUES (:u, 'loved', '', :a, :t, 'Artist Name', :title, :at, 0, 1)"
                ),
                {"u": user_id, "a": ARTIST_KEY, "t": title, "title": title, "at": LOVED_AT},
            )

    async def apply(self, user_id: uuid.UUID, title: str = "song") -> LikeWriteResult:
        return await self.writer.apply_like(user_id, ARTIST_KEY, title)

    async def rows(self, sql: str, **params) -> list[dict]:
        async with self.owner.connect() as connection:
            result = await connection.execute(text(sql), params)
            return [dict(row) for row in result.mappings()]

    async def likes(self, user_id: uuid.UUID) -> list[dict]:
        return await self.rows("SELECT * FROM track_like WHERE user_id = :u", u=user_id)

    async def sent(self, user_id: uuid.UUID) -> list[dict]:
        return await self.rows("SELECT * FROM lastfm_love_sent WHERE user_id = :u", u=user_id)

    async def queue(self, user_id: uuid.UUID) -> list[dict]:
        return await self.rows("SELECT * FROM lastfm_love_queue WHERE user_id = :u", u=user_id)

    async def item_row(self, user_id: uuid.UUID, title: str = "song") -> dict:
        return (
            await self.rows(
                "SELECT * FROM lastfm_loved_item WHERE user_id = :u AND title_key = :t", u=user_id, t=title
            )
        )[0]


@pytest.fixture
async def h(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    app = create_async_engine(test_db_env.app_database_url, poolclass=NullPool)
    async with owner.begin() as connection:
        await connection.execute(text("TRUNCATE lastfm_loved_item, lastfm_loved_sync"))
    harness = Harness(owner, app)
    try:
        yield harness
    finally:
        async with owner.begin() as connection:
            await connection.execute(
                text("DELETE FROM app_user WHERE id = ANY(:ids)"), {"ids": harness.user_ids}
            )
            await connection.execute(
                text("DELETE FROM track WHERE primary_artist_id = ANY(:ids)"), {"ids": harness.artist_ids}
            )
            await connection.execute(
                text("DELETE FROM artist WHERE id = ANY(:ids)"), {"ids": harness.artist_ids}
            )
        await owner.dispose()
        await app.dispose()


# 1. IMPORTED -----------------------------------------------------------------------------------------


async def test_imported_writes_like_sent_and_outcome_without_queueing(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    await h.item(user, track_id=track_id, loved_at=LOVED_AT)
    await h.signal(user)

    assert await h.apply(user) is LikeWriteResult.IMPORTED

    likes = await h.likes(user)
    assert [(row["track_id"], row["liked_at"]) for row in likes] == [(track_id, LOVED_AT)]
    sent = await h.sent(user)
    assert [(row["track_id"], row["artist"], row["track"]) for row in sent] == [
        (track_id, "Artist Name", "Title song")
    ]
    item = await h.item_row(user)
    assert item["like_outcome"] == "imported"
    assert item["track_id"] == track_id
    assert await h.queue(user) == []


# 2. ALREADY_LIKED ------------------------------------------------------------------------------------


async def test_already_liked_keeps_like_date_and_sent_at_but_rewrites_names(h: Harness) -> None:
    user = await h.user()
    track_id = await h.track()
    await h.item(user, track_id=track_id, loved_at=LOVED_AT)
    await h.signal(user)
    async with h.owner.begin() as connection:
        await connection.execute(
            text("INSERT INTO track_like (user_id, track_id, liked_at) VALUES (:u, :t, :at)"),
            {"u": user, "t": track_id, "at": OTHER_AT},
        )
        await connection.execute(
            text(
                "INSERT INTO lastfm_love_sent (user_id, track_id, artist, track, sent_at) "
                "VALUES (:u, :t, 'old artist', 'old track', :at)"
            ),
            {"u": user, "t": track_id, "at": OTHER_AT},
        )

    assert await h.apply(user) is LikeWriteResult.ALREADY_LIKED

    assert [row["liked_at"] for row in await h.likes(user)] == [OTHER_AT]
    sent = (await h.sent(user))[0]
    assert (sent["artist"], sent["track"]) == ("Artist Name", "Title song")
    assert sent["sent_at"] == OTHER_AT
    assert (await h.item_row(user))["like_outcome"] == "already_liked"


# 3. Abortos sin escribir -----------------------------------------------------------------------------


async def _assert_nothing_written(h: Harness, user: uuid.UUID, before: dict) -> None:
    assert await h.likes(user) == []
    assert await h.sent(user) == []
    after = await h.item_row(user)
    assert after == before


async def test_signal_gone_aborts_without_writing(h: Harness) -> None:
    user = await h.user()
    await h.item(user, loved_at=LOVED_AT)
    before = await h.item_row(user)

    assert await h.apply(user) is LikeWriteResult.ABORTED_SIGNAL_GONE
    await _assert_nothing_written(h, user, before)


async def test_unlinked_aborts_without_writing(h: Harness) -> None:
    user = await h.user()
    await h.item(user, loved_at=LOVED_AT)
    await h.signal(user)
    async with h.owner.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_link SET status = 'auth_error' WHERE user_id = :u"), {"u": user}
        )
    before = await h.item_row(user)

    assert await h.apply(user) is LikeWriteResult.ABORTED_UNLINKED
    await _assert_nothing_written(h, user, before)


async def test_item_with_outcome_is_not_applicable_and_writes_nothing(h: Harness) -> None:
    user = await h.user()
    await h.item(user, loved_at=LOVED_AT, like_outcome="imported")
    await h.signal(user)
    before = await h.item_row(user)

    assert await h.apply(user) is LikeWriteResult.NOT_APPLICABLE
    await _assert_nothing_written(h, user, before)


# 4. R25: pista fusionada -----------------------------------------------------------------------------


async def test_merged_track_likes_the_live_one_and_updates_the_item(h: Harness) -> None:
    user = await h.user()
    old_id, live_id = await h.track(), await h.track()
    await h.item(user, track_id=old_id, loved_at=LOVED_AT)
    await h.signal(user)
    async with h.owner.begin() as connection:
        await connection.execute(
            text("UPDATE track SET merged_into_id = :live WHERE id = :old"), {"live": live_id, "old": old_id}
        )

    assert await h.apply(user) is LikeWriteResult.IMPORTED

    assert [row["track_id"] for row in await h.likes(user)] == [live_id]
    assert [row["track_id"] for row in await h.sent(user)] == [live_id]
    assert (await h.item_row(user))["track_id"] == live_id


# 5. loved_at NULL ------------------------------------------------------------------------------------


async def test_null_loved_at_uses_now(h: Harness) -> None:
    user = await h.user()
    await h.item(user)
    await h.signal(user)

    assert await h.apply(user) is LikeWriteResult.IMPORTED

    liked_at = (await h.likes(user))[0]["liked_at"]
    assert abs(datetime.now(timezone.utc) - liked_at) < timedelta(minutes=1)


# 6. R36: el vinculo bloqueado hace esperar al escritor -----------------------------------------------


async def test_writer_waits_for_link_lock_then_aborts_when_unlinked(h: Harness) -> None:
    user = await h.user()
    await h.item(user, loved_at=LOVED_AT)
    await h.signal(user)

    async with h.owner.connect() as blocker:
        transaction = await blocker.begin()
        await blocker.execute(
            text("SELECT 1 FROM lastfm_link WHERE user_id = :u FOR UPDATE"), {"u": user}
        )
        task = asyncio.create_task(asyncio.wait_for(h.apply(user), timeout=20))
        try:
            await asyncio.sleep(0.5)
            assert not task.done(), "el escritor no espero al bloqueo del vinculo"
            await blocker.execute(text("DELETE FROM lastfm_love_sent WHERE user_id = :u"), {"u": user})
            await blocker.execute(text("DELETE FROM lastfm_link WHERE user_id = :u"), {"u": user})
            await transaction.commit()
            assert await task is LikeWriteResult.ABORTED_UNLINKED
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if transaction.is_active:
                await transaction.rollback()

    assert await h.sent(user) == []
    assert await h.likes(user) == []


# 7. R42 / S5b: remove_unloved_without_like -----------------------------------------------------------


async def test_remove_unloved_keeps_items_with_like_outcome_or_signal(h: Harness) -> None:
    user = await h.user()
    await h.item(user, "unliked_null")
    await h.item(user, "unliked_imported", like_outcome="imported")
    await h.item(user, "still_loved")
    await h.signal(user, "still_loved")

    removed = await LovedItemStore(h.app).remove_unloved_without_like(user)

    titles = {row["title_key"] for row in await h.rows(
        "SELECT title_key FROM lastfm_loved_item WHERE user_id = :u", u=user
    )}
    assert removed == 1
    assert titles == {"unliked_imported", "still_loved"}
