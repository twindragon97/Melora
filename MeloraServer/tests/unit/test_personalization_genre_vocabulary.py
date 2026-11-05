"""genre_vocabulary (M23c S4): las 60 etiquetas de más peso medidas en INV §6 como casos."""

import pytest

from melora.personalization.genre_vocabulary import GenreKey, canonical_genre, canonical_tag, display_name

REAL_GENRES = [
    "Power metal", "heavy metal", "symphonic metal", "hard rock", "metal", "metalcore", "post-hardcore",
    "symphonic power metal", "industrial metal", "pop", "Gothic Rock", "industrial", "rock", "speed metal",
    "Gothic Metal", "classic rock", "melodic metal", "Neue Deutsche Haerte", "electronic", "trancecore",
    "glam rock", "metal opera", "dance", "Extreme Power Metal", "rock n roll", "Progressive rock", "war metal",
    "electronicore", "black metal", "Epic Power Metal", "atmospheric black metal", "epic metal", "emo",
    "vampire metal", "fantasy metal", "Progressive metal", "thrash metal", "new gothic rock",
    "Melodic Power Metal", "finnish metal", "Swedish Metal", "Rock and Roll",
]  # fmt: skip

REAL_EXCLUDED = [
    "german", "swedish", "australian", "finnish", "Scottish", "british", "Sweden", "germany", "finland",
    "switzerland", "80s", "rickroll", "best act ever", "male vocalists", "Female fronted metal",
]  # fmt: skip


@pytest.mark.parametrize("tag_name", REAL_GENRES)
def test_real_genre_tags_are_genres(tag_name: str) -> None:
    assert canonical_genre(tag_name) is not None


@pytest.mark.parametrize("tag_name", REAL_EXCLUDED)
def test_real_excluded_tags_are_not_genres(tag_name: str) -> None:
    assert canonical_genre(tag_name) is None


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("Neue Deutsche Haerte", "neue deutsche härte"),
        ("Rock and Roll", "rock n roll"),
        ("Power Metal", "power metal"),
        ("post-hardcore", "Post Hardcore"),
        ("Hip-Hop", "hip hop"),
    ],
)
def test_variants_unify(left: str, right: str) -> None:
    assert canonical_genre(left) == canonical_genre(right) is not None


@pytest.mark.parametrize("tag_name", ["Progressive", "progressive", "", "demo", "2019", "1990s", "chill rock", "seen live"])
def test_no_head_or_excluded_category_is_dropped(tag_name: str) -> None:
    assert canonical_genre(tag_name) is None


def test_gothic_alone_is_a_genre() -> None:
    assert canonical_genre("Gothic") == "gothic"


def test_country_only_excluded_when_whole_tag() -> None:
    assert canonical_genre("finnish") is None
    assert canonical_genre("finnish metal") == "finnish metal"


def test_pop_matches_suffix_but_short_heads_need_whole_word() -> None:
    assert canonical_genre("synthpop") == "synthpop"
    assert canonical_genre("demo") is None


def test_canonical_tag_collapses_separators_and_resolves_alias() -> None:
    assert canonical_tag("post-hardcore") == "post hardcore"
    assert canonical_tag("rock n roll") == "rock and roll"


def test_display_name_capitalizes_and_respects_fixed_spellings() -> None:
    assert display_name(GenreKey("power metal")) == "Power Metal"
    assert display_name(GenreKey("r&b")) == "R&B"
    assert display_name(GenreKey("neue deutsche härte")) == "Neue Deutsche Härte"
    assert display_name(GenreKey("post hardcore"), "post-hardcore") == "Post-Hardcore"
    assert display_name(GenreKey("rock and roll"), "rock n roll") == "Rock and Roll"
