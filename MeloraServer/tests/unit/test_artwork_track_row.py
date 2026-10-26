"""Objeto `artwork` de `track_row.py` y cadena de `artwork_refs.py` (M27 S8a, §1.6, §2.1)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, urlsplit

from melora.catalog.availability import TrackAvailability
from melora.interfaces.http.routes.media_tickets import artwork_url as renewal_artwork_url
from melora.interfaces.http.track_row import artwork_object, track_object_body
from melora.media.artwork_refs import (
    ArtworkRefs,
    ArtworkSigner,
    ArtworkRef,
    TrackArtworkRefs,
    chains_from_row,
    served_artwork_ids,
)
from melora.interfaces.http.artwork_serving import RequestArtwork
from melora.media.artwork_virtual import (
    VirtualArtworkKind,
    is_virtual_artwork_id,
    virtual_artwork_id,
)
from melora.media.ticket import MediaResource, verify_media_ticket
from melora.platform.keyring import Keyring

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
_NOW = datetime(2026, 10, 26, 10, 0, 0, tzinfo=timezone.utc)
_USER = uuid.uuid4()
_SESSION = uuid.uuid4()
_OTHER_SESSION = uuid.uuid4()
_FORBIDDEN_KEYS = {
    "persistence", "last_accessed_at", "fetched_at", "track", "video_id", "browse_id",
}


def _signer(session: uuid.UUID = _SESSION) -> ArtworkSigner:
    return ArtworkSigner(user_id=_USER, session_id=session, keyring=_KEYRING, now=_NOW)


def _row(**links: tuple[uuid.UUID, str] | None) -> dict[str, object]:
    row: dict[str, object] = {"track_id": uuid.uuid4(), "album_id": None}
    for prefix in ("t", "al", "ar", "aa"):
        link = links.get(prefix)
        row[f"{prefix}_id"] = link[0] if link else None
        row[f"{prefix}_state"] = link[1] if link else None
        row[f"{prefix}_blurhash"] = "LEHV6nWB2yk8pyo0adR*.7kCMdnj" if link else None
        row[f"{prefix}_evicted"] = False
    return row


def _body(refs: TrackArtworkRefs | None, signer: ArtworkSigner | None) -> dict[str, Any]:
    return track_object_body(
        track_id=uuid.uuid4(),
        title="t",
        artists=[],
        album_id=uuid.uuid4(),
        album_title="a",
        duration_ms=1,
        variant={},
        variant_key="k",
        shared_availability=TrackAvailability.METADATA_ONLY,
        artwork_refs=refs,
        signer=signer,
    )


# --- cadena -------------------------------------------------------------------


def test_chain_prefers_track_then_album_then_artist_then_null() -> None:
    track_id, album_id, artist_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    full = chains_from_row(
        _row(t=(track_id, "available"), al=(album_id, "available"), ar=(artist_id, "available"))
    )
    assert (full.track.artwork_id, full.track.inherited) == (track_id, "none")

    no_track = chains_from_row(_row(al=(album_id, "available"), ar=(artist_id, "available")))
    assert (no_track.track.artwork_id, no_track.track.inherited) == (album_id, "album")
    assert (no_track.album.artwork_id, no_track.album.inherited) == (album_id, "none")

    only_artist = chains_from_row(_row(ar=(artist_id, "pending"), aa=(artist_id, "pending")))
    assert (only_artist.track.artwork_id, only_artist.track.inherited) == (artist_id, "artist")
    assert (only_artist.album.artwork_id, only_artist.album.inherited) == (artist_id, "artist")

    nothing = chains_from_row(_row())
    assert nothing.track is None and nothing.album is None


def test_chain_skips_permanently_unavailable_link() -> None:
    track_id, album_id = uuid.uuid4(), uuid.uuid4()
    refs = chains_from_row(
        _row(t=(track_id, "permanently_unavailable"), al=(album_id, "available"))
    )
    assert (refs.track.artwork_id, refs.track.inherited) == (album_id, "album")


def test_all_links_permanently_unavailable_gives_unavailable() -> None:
    track_id = uuid.uuid4()
    refs = chains_from_row(_row(t=(track_id, "permanently_unavailable")))
    assert (refs.track.artwork_id, refs.track.state) == (track_id, "unavailable")


def test_wire_state_mapping_and_eviction() -> None:
    for internal, wire in (("failed", "pending"), ("missing", "pending"), ("available", "available")):
        assert chains_from_row(_row(t=(uuid.uuid4(), internal))).track.state == wire
    evicted = _row(t=(uuid.uuid4(), "available"))
    evicted["t_evicted"] = True
    assert chains_from_row(evicted).track.state == "pending"


# --- consulta -----------------------------------------------------------------


class _Mappings:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows

    def mappings(self) -> _Mappings:
        return self

    def all(self) -> list[dict[str, object]]:
        return self._rows


class _Connection:
    def __init__(self, engine: _Engine) -> None:
        self._engine = engine

    async def __aenter__(self) -> _Connection:
        return self

    async def __aexit__(self, *_rest: Any) -> None:
        return None

    async def execute(self, statement: Any, params: Any = None) -> _Mappings:
        self._engine.statements.append((str(statement), params))
        return _Mappings(self._engine.rows)


class _Engine:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows
        self.statements: list[tuple[str, Any]] = []

    def connect(self) -> _Connection:
        return _Connection(self)

    def begin(self) -> _Connection:
        return _Connection(self)


def test_one_query_for_n_rows_with_alias_resolved_in_sql() -> None:
    rows = [_row(t=(uuid.uuid4(), "available")) for _ in range(50)]
    engine = _Engine(rows)
    resolved = asyncio.run(
        ArtworkRefs(engine).resolve_for_tracks([row["track_id"] for row in rows])  # type: ignore[arg-type]
    )
    assert len(resolved) == 50
    assert len(engine.statements) == 1
    sql = engine.statements[0][0]
    # Cada eslabón se resuelve al superviviente en la propia consulta, no en Python.
    assert sql.count("COALESCE(") == 4
    assert "merged_into_id" in sql


# --- id virtual (D-252) -------------------------------------------------------


def test_an_empty_chain_mints_virtual_ids_from_primary_keys_and_registers_interest() -> None:
    album_id = uuid.uuid4()
    bare = _row()
    bare["album_id"] = album_id
    inheriting = _row(al=(uuid.uuid4(), "available"))
    inheriting["album_id"] = uuid.uuid4()
    refs = ArtworkRefs(_Engine([bare, inheriting]), keyring_provider=lambda: _KEYRING)

    resolved = asyncio.run(refs.resolve_for_tracks([bare["track_id"], inheriting["track_id"]]))  # type: ignore[arg-type]

    minted = resolved[bare["track_id"]]  # type: ignore[index]
    assert minted.track.artwork_id == virtual_artwork_id(
        _KEYRING, VirtualArtworkKind.TRACK, bare["track_id"]  # type: ignore[arg-type]
    )
    assert minted.album.artwork_id == virtual_artwork_id(_KEYRING, VirtualArtworkKind.ALBUM, album_id)
    assert (minted.track.state, minted.track.blurhash, minted.track.inherited) == ("pending", None, "none")
    assert is_virtual_artwork_id(minted.track.artwork_id)
    # La que hereda sale como siempre, sin `V`.
    assert not is_virtual_artwork_id(resolved[inheriting["track_id"]].track.artwork_id)  # type: ignore[index]
    # Interés: el `V` sin URL se anota como cualquier `pending`.
    served = RequestArtwork(signer=_signer(), tracks=resolved)  # type: ignore[arg-type]
    assert minted.track.artwork_id in served.unsettled_ids()
    body = artwork_object(minted.track, _signer())
    assert body["url"] is None and body["expires_at"] is None  # type: ignore[index]


def test_an_instance_without_keyring_does_not_mint() -> None:
    bare = _row()
    bare["album_id"] = uuid.uuid4()
    resolved = asyncio.run(ArtworkRefs(_Engine([bare])).resolve_for_tracks([bare["track_id"]]))  # type: ignore[arg-type]
    assert resolved[bare["track_id"]] == TrackArtworkRefs(track=None, album=None)  # type: ignore[index]


# --- last_accessed_at ---------------------------------------------------------


def test_touch_is_one_batch_statement_with_unique_ids() -> None:
    engine = _Engine([])
    first, second = uuid.uuid4(), uuid.uuid4()
    asyncio.run(ArtworkRefs(engine).touch([first, second, first]))
    assert len(engine.statements) == 1
    sql, params = engine.statements[0]
    assert sql.lstrip().startswith("UPDATE artwork")
    assert "interval '1 day'" in sql
    assert params["artwork_ids"] == [first, second]


def test_touch_with_nothing_served_writes_nothing() -> None:
    engine = _Engine([])
    asyncio.run(ArtworkRefs(engine).touch([]))
    assert engine.statements == []


def test_served_ids_cover_track_and_album_without_repeats() -> None:
    shared = uuid.uuid4()
    ref = ArtworkRef(shared, "available", None, "album")
    refs = [TrackArtworkRefs(ref, ref), TrackArtworkRefs(None, None)]
    assert served_artwork_ids(refs) == [shared]


# --- objeto y firma -----------------------------------------------------------


def test_object_has_exact_keys_and_literal_profile_in_url() -> None:
    artwork_id = uuid.uuid4()
    ref = ArtworkRef(artwork_id, "available", "LEHV6nWB2yk8pyo0adR*.7kCMdnj", "album")
    body = artwork_object(ref, _signer())
    assert body is not None
    assert set(body) == {"artwork_id", "state", "blurhash", "inherited", "url", "expires_at"}
    assert not _FORBIDDEN_KEYS & set(body)
    assert body["inherited"] == "album"
    assert body["expires_at"].endswith("Z")
    url = str(body["url"])
    assert url.startswith(f"/api/v1/media/artwork/{artwork_id}/{{profile}}?ticket=")
    assert url == renewal_artwork_url(artwork_id, parse_qs(urlsplit(url).query)["ticket"][0])


def test_ticket_is_for_this_user_and_session() -> None:
    artwork_id = uuid.uuid4()
    ref = ArtworkRef(artwork_id, "pending", None, "none")
    for session in (_SESSION, _OTHER_SESSION):
        url = str(artwork_object(ref, _signer(session))["url"])  # type: ignore[index]
        ticket = parse_qs(urlsplit(url).query)["ticket"][0]
        claims = verify_media_ticket(
            _KEYRING,
            ticket,
            expected_resource=MediaResource.ARTWORK,
            expected_resource_id=str(artwork_id),
            expected_profile="original",
            now=_NOW,
        )
        assert (claims.user_id, claims.session_id) == (_USER, session)


def test_unavailable_has_no_url() -> None:
    ref = ArtworkRef(uuid.uuid4(), "unavailable", None, "none")
    body = artwork_object(ref, _signer())
    assert body["state"] == "unavailable"  # type: ignore[index]
    assert body["url"] is None and body["expires_at"] is None  # type: ignore[index]


def test_track_body_carries_track_and_album_artwork_with_the_given_signer() -> None:
    track_ref = ArtworkRef(uuid.uuid4(), "available", None, "album")
    album_ref = ArtworkRef(uuid.uuid4(), "available", None, "none")
    refs = TrackArtworkRefs(track_ref, album_ref)
    first = _body(refs, _signer(_SESSION))
    second = _body(refs, _signer(_OTHER_SESSION))
    assert first["artwork"]["artwork_id"] == str(track_ref.artwork_id)
    assert first["album"]["artwork"]["artwork_id"] == str(album_ref.artwork_id)
    # El cuerpo no es reutilizable entre sesiones (R-M6): cada uno lleva su sesión.
    for body, session in ((first, _SESSION), (second, _OTHER_SESSION)):
        ticket = parse_qs(urlsplit(body["artwork"]["url"]).query)["ticket"][0]
        claims = verify_media_ticket(
            _KEYRING,
            ticket,
            expected_resource=MediaResource.ARTWORK,
            expected_resource_id=body["artwork"]["artwork_id"],
            expected_profile="original",
            now=_NOW,
        )
        assert claims.session_id == session


def test_without_refs_artwork_is_null_and_refs_demand_a_signer() -> None:
    body = _body(None, None)
    assert body["artwork"] is None and body["album"]["artwork"] is None
    try:
        _body(TrackArtworkRefs(None, None), None)
    except ValueError:
        return
    raise AssertionError("artwork_refs sin firmante debe fallar")


# --- álbumes y artistas (S8b) -------------------------------------------------


def _owner_row(prefixes: tuple[str, ...], **links: tuple[uuid.UUID, str]) -> dict[str, object]:
    row: dict[str, object] = {"owner_id": uuid.uuid4()}
    for prefix in prefixes:
        link = links.get(prefix)
        row[f"{prefix}_id"] = link[0] if link else None
        row[f"{prefix}_state"] = link[1] if link else None
        row[f"{prefix}_blurhash"] = None
        row[f"{prefix}_evicted"] = False
    return row


def test_albums_one_query_alias_in_sql_and_falls_back_to_artist() -> None:
    own, artist = uuid.uuid4(), uuid.uuid4()
    rows = [
        _owner_row(("al", "aa"), al=(own, "available"), aa=(artist, "available")),
        _owner_row(("al", "aa"), aa=(artist, "pending")),
        _owner_row(("al", "aa")),
    ]
    engine = _Engine(rows)
    resolved = asyncio.run(
        ArtworkRefs(engine).resolve_for_albums([row["owner_id"] for row in rows])  # type: ignore[arg-type]
    )
    assert len(engine.statements) == 1
    assert engine.statements[0][0].count("COALESCE(") == 2
    first, second, third = (resolved[row["owner_id"]] for row in rows)  # type: ignore[index]
    assert (first.artwork_id, first.inherited) == (own, "none")
    assert (second.artwork_id, second.inherited) == (artist, "artist")
    assert third is None


def test_artists_one_query_alias_in_sql() -> None:
    own = uuid.uuid4()
    rows = [_owner_row(("ar",), ar=(own, "available")), _owner_row(("ar",))]
    engine = _Engine(rows)
    resolved = asyncio.run(
        ArtworkRefs(engine).resolve_for_artists([row["owner_id"] for row in rows])  # type: ignore[arg-type]
    )
    assert len(engine.statements) == 1
    assert engine.statements[0][0].count("COALESCE(") == 1
    assert resolved[rows[0]["owner_id"]].artwork_id == own  # type: ignore[index]
    assert resolved[rows[1]["owner_id"]] is None  # type: ignore[index]


def test_empty_lists_do_not_query() -> None:
    engine = _Engine([])
    refs = ArtworkRefs(engine)
    asyncio.run(refs.resolve_for_albums([]))
    asyncio.run(refs.resolve_for_artists([]))
    assert engine.statements == []


def test_pinned_album_uses_that_album_not_the_oldest() -> None:
    engine = _Engine([])
    album_id = uuid.uuid4()
    asyncio.run(ArtworkRefs(engine).resolve_for_tracks([uuid.uuid4()], pinned_album_id=album_id))
    sql, params = engine.statements[0]
    assert "al.id = :pinned_album_id" in sql
    assert "ORDER BY al.release_date" not in sql
    assert params["pinned_album_id"] == album_id
