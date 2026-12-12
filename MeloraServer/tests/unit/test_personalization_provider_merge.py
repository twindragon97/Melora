import pytest

from melora.personalization.provider_merge import merge_by_rank, merge_ranked, provider_index


def test_provider_index_follows_fixed_order() -> None:
    assert provider_index("lastfm") == 0
    assert provider_index("listenbrainz") == 1


def test_provider_index_rejects_unknown() -> None:
    with pytest.raises(ValueError, match="unknown graph provider"):
        provider_index("spotify")


def test_merge_ranked_takes_turns() -> None:
    assert merge_ranked([["a1", "a2", "a3"], ["b1"]], key=lambda x: x) == ("a1", "b1", "a2", "a3")


def test_merge_ranked_repeated_counts_at_first_appearance() -> None:
    assert merge_ranked([["a1", "x"], ["x", "b2"]], key=lambda x: x) == ("a1", "x", "b2")


def test_merge_ranked_empty() -> None:
    assert merge_ranked([], key=lambda x: x) == ()
    assert merge_ranked([[], []], key=lambda x: x) == ()


def test_merge_by_rank_orders_by_rank_then_provider() -> None:
    by_provider = {
        "listenbrainz": [("t2", 1), ("t3", 2)],
        "lastfm": [("t1", 1), ("t2", 2)],
    }
    assert merge_by_rank(by_provider, rank=lambda r: r[1], key=lambda r: r[0]) == (
        ("t1", 1),
        ("t2", 1),
        ("t3", 2),
    )


def test_merge_by_rank_rejects_unknown_provider() -> None:
    with pytest.raises(ValueError, match="unknown graph provider"):
        merge_by_rank({"spotify": [("t", 1)]}, rank=lambda r: r[1], key=lambda r: r[0])
