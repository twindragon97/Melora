"""`plan_materialization` (M7 S17, ADR-0020 §1.1): D-153, duración, topes y variante."""

from __future__ import annotations

from dataclasses import replace

import pytest

from melora.catalog.materialization import (
    MAX_DURATION_SECONDS,
    MAX_TEXT_LENGTH,
    IncompleteVideoDetailsError,
    MissingDurationError,
    NotOfficialVideoError,
    VideoNotAudioError,
    plan_materialization,
)
from melora.catalog.normalization import NORMALIZER_VERSION, normalize_name, normalize_title
from melora.catalog.variant import VariantDescriptor, variant_key
from melora.providers.catalog import SongDetails

_ATV = "MUSIC_VIDEO_TYPE_ATV"
_OMV = "MUSIC_VIDEO_TYPE_OMV"


def _details(**overrides: object) -> SongDetails:
    fields: dict[str, object] = {
        "video_id": "abc123",
        "title": "Blinding Lights",
        "author": "The Weeknd",
        "duration_s": 200,
        "video_type": _ATV,
        "playability_status": "OK",
    }
    fields.update(overrides)
    return SongDetails(**fields)  # type: ignore[arg-type]


def test_atv_is_accepted_as_official_audio() -> None:
    plan = plan_materialization(_details())
    assert plan.descriptor.is_official_audio is True
    assert plan.duration_ms == 200_000
    assert plan.title == "Blinding Lights"
    assert plan.title_normalized == "blinding lights"
    assert plan.artist_name == "The Weeknd"
    assert plan.artist_name_normalized == "the weeknd"
    assert plan.normalizer_version == NORMALIZER_VERSION


def test_omv_is_rejected_as_video_not_audio() -> None:
    with pytest.raises(VideoNotAudioError) as raised:
        plan_materialization(_details(video_type=_OMV))
    assert raised.value.code == "video_not_audio"
    assert raised.value.http_status == 422


def test_unplayable_omv_keeps_the_not_official_code() -> None:
    with pytest.raises(NotOfficialVideoError):
        plan_materialization(_details(video_type=_OMV, playability_status="UNPLAYABLE"))


@pytest.mark.parametrize(
    "video_type", ["MUSIC_VIDEO_TYPE_UGC", "MUSIC_VIDEO_TYPE_PODCAST_EPISODE", "OTHER", None, ""]
)
def test_video_type_outside_allow_list_is_rejected(video_type: str | None) -> None:
    with pytest.raises(NotOfficialVideoError) as raised:
        plan_materialization(_details(video_type=video_type))
    assert raised.value.code == "video_not_official"
    assert raised.value.http_status == 422


@pytest.mark.parametrize("status", ["UNPLAYABLE", "LOGIN_REQUIRED", "ok", None, ""])
def test_playability_other_than_ok_is_rejected(status: str | None) -> None:
    with pytest.raises(NotOfficialVideoError):
        plan_materialization(_details(playability_status=status))


@pytest.mark.parametrize("duration_s", [None, 0, -5])
def test_missing_duration_is_rejected(duration_s: int | None) -> None:
    with pytest.raises(MissingDurationError) as raised:
        plan_materialization(_details(duration_s=duration_s))
    assert raised.value.code == "video_duration_missing"
    assert raised.value.http_status == 422


def test_duration_of_exactly_the_ceiling_is_accepted() -> None:
    plan = plan_materialization(_details(duration_s=MAX_DURATION_SECONDS))
    assert plan.duration_ms == MAX_DURATION_SECONDS * 1000


@pytest.mark.parametrize("duration_s", [MAX_DURATION_SECONDS + 1, 2_147_484, 10**12])
def test_duration_above_the_ceiling_is_rejected(duration_s: int) -> None:
    with pytest.raises(MissingDurationError) as raised:
        plan_materialization(_details(duration_s=duration_s))
    assert raised.value.code == "video_duration_missing"
    assert raised.value.http_status == 422


@pytest.mark.parametrize("field", ["title", "author"])
@pytest.mark.parametrize("value", [None, "", "   "])
def test_missing_title_or_author_is_rejected(field: str, value: str | None) -> None:
    with pytest.raises(IncompleteVideoDetailsError) as raised:
        plan_materialization(_details(**{field: value}))
    assert raised.value.code == "video_details_incomplete"


def test_title_and_artist_name_are_capped() -> None:
    plan = plan_materialization(_details(title="t" * 900, author="a" * 900))
    assert len(plan.title) == MAX_TEXT_LENGTH
    assert len(plan.artist_name) == MAX_TEXT_LENGTH
    assert plan.title_normalized == "t" * MAX_TEXT_LENGTH
    assert plan.artist_name_normalized == "a" * MAX_TEXT_LENGTH


def test_text_at_the_cap_is_kept_whole() -> None:
    plan = plan_materialization(_details(title="t" * MAX_TEXT_LENGTH))
    assert len(plan.title) == MAX_TEXT_LENGTH


def test_variant_matches_what_other_writers_produce_for_the_same_title() -> None:
    # Misma construcción que `demo_seed._track_params` para una pista original
    # de título igual y explicitud desconocida.
    expected = VariantDescriptor(
        version_type="original",
        explicitness="unknown",
        version_label="",
        remaster_year=None,
        is_official_audio=True,
    )
    plan = plan_materialization(_details())
    assert plan.descriptor == expected
    assert plan.variant_key == variant_key(expected)
    assert plan.title_normalized == normalize_title("Blinding Lights")
    assert plan.artist_name_normalized == normalize_name("The Weeknd")


def test_is_official_audio_does_not_change_variant_key() -> None:
    descriptor = plan_materialization(_details(video_type=_ATV)).descriptor
    assert descriptor.is_official_audio is True
    not_official = replace(descriptor, is_official_audio=False)
    assert variant_key(not_official) == variant_key(descriptor)


_CHANNEL = "UC" + "a" * 22


def test_atv_con_canal_planifica_el_id_de_artista_de_youtube_music() -> None:
    plan = plan_materialization(_details(channel_id=_CHANNEL))
    assert plan.youtube_music_artist_id == _CHANNEL


def test_sin_canal_el_plan_no_trae_id_de_artista() -> None:
    assert plan_materialization(_details()).youtube_music_artist_id is None
