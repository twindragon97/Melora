"""U-S1 (M28 §6): `pick_tiles` y la sentencia de teselas de playlist."""

from __future__ import annotations

from uuid import UUID, uuid4

from melora.media.artwork_refs import (
    _SELECT_PLAYLIST_TILES_SQL,
    ArtworkRef,
    WireArtworkState,
    pick_tiles,
)


def _ref(
    state: WireArtworkState = "available", blurhash: str | None = None, artwork_id: UUID | None = None
) -> ArtworkRef:
    return ArtworkRef(artwork_id=artwork_id or uuid4(), state=state, blurhash=blurhash, inherited="none")


def _distinct(count: int) -> list[tuple[ArtworkRef, str | None]]:
    return [(_ref(), f"hash{index}") for index in range(count)]


def test_four_distinct_keep_order() -> None:
    pairs = _distinct(4)
    assert pick_tiles(pairs) == [ref for ref, _ in pairs]


def test_four_tracks_of_same_album_give_one() -> None:
    shared = uuid4()
    pairs = [(_ref(artwork_id=shared), "same") for _ in range(4)]
    assert pick_tiles(pairs) == [pairs[0][0]]


def test_two_and_three_distinct_give_only_the_first() -> None:
    for count in (2, 3):
        pairs = _distinct(count)
        assert pick_tiles(pairs) == [pairs[0][0]]


def test_zero_gives_empty() -> None:
    assert pick_tiles([]) == []


def test_track_without_chain_is_skipped() -> None:
    pairs = _distinct(4)
    assert pick_tiles([None, *pairs]) == [ref for ref, _ in pairs]


def test_pending_without_blurhash_is_skipped_and_with_blurhash_counts() -> None:
    no_hash = (_ref("pending"), "a")
    with_hash = (_ref("pending", blurhash="LKO2"), "b")
    assert pick_tiles([no_hash]) == []
    assert pick_tiles([no_hash, with_hash]) == [with_hash[0]]


def test_unavailable_is_skipped() -> None:
    good = (_ref(), "g")
    assert pick_tiles([(_ref("unavailable"), "u"), good]) == [good[0]]


def test_same_content_hash_with_different_id_is_one() -> None:
    pairs = [(_ref(), "dup"), (_ref(), "dup"), (_ref(), "dup"), (_ref(), "dup")]
    assert pick_tiles(pairs) == [pairs[0][0]]


def test_without_content_hash_distinguishes_by_artwork_id() -> None:
    pairs = [(_ref(), None) for _ in range(4)]
    assert pick_tiles(pairs) == [ref for ref, _ in pairs]


def test_more_than_four_valid_gives_first_four() -> None:
    pairs = _distinct(6)
    assert pick_tiles(pairs) == [ref for ref, _ in pairs[:4]]


def test_statement_filters_by_user_deleted_and_position() -> None:
    sql = str(_SELECT_PLAYLIST_TILES_SQL)
    assert "p.user_id = :user_id" in sql
    assert "p.deleted_at IS NULL" in sql
    assert "pi.position < :scan_limit" in sql
    assert "t_content_hash" in sql
    assert "ORDER BY pi.playlist_id, pi.position" in sql
