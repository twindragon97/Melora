"""M10 R1: el artista nuevo de un clic se nombra con el crédito de su canal, no con `author`."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from melora.catalog.materialization import apply_artist_credit, plan_materialization
from melora.catalog.search_result_materialization import _plan_with_artist_credit
from melora.providers.catalog import ArtistRef, SongDetails
from melora.providers.errors import RateLimited, UpstreamUnavailable

_CHANNEL = "UC" + "g" * 22
_VIDEO = "dQw4w9WgXcQ"


def _plan(channel_id: str | None = _CHANNEL, video_type: str = "MUSIC_VIDEO_TYPE_ATV") -> Any:
    return plan_materialization(
        SongDetails(
            video_id=_VIDEO,
            title="Shallow",
            author="Lady Gaga & Bradley Cooper",
            duration_s=215,
            video_type=video_type,
            playability_status="OK",
            channel_id=channel_id,
        )
    )


class _Connection:
    def __init__(self, owner: uuid.UUID | None) -> None:
        self._owner = owner

    async def __aenter__(self) -> _Connection:
        return self

    async def __aexit__(self, *_rest: Any) -> None:
        return None

    async def scalar(self, *_args: Any, **_kwargs: Any) -> uuid.UUID | None:
        return self._owner


class _Engine:
    def __init__(self, owner: uuid.UUID | None = None) -> None:
        self._owner = owner

    def connect(self) -> _Connection:
        return _Connection(self._owner)


class _Provider:
    def __init__(self, credit: ArtistRef | Exception | None) -> None:
        self._credit = credit
        self.calls: list[str] = []

    async def get_first_artist_credit(self, video_id: str) -> ArtistRef | None:
        self.calls.append(video_id)
        if isinstance(self._credit, Exception):
            raise self._credit
        return self._credit


async def _resolve(owner: uuid.UUID | None, provider: _Provider) -> Any:
    return await _plan_with_artist_credit(_Engine(owner), provider, _plan())  # type: ignore[arg-type]


async def test_colaboracion_con_canal_nuevo_nombra_al_artista_con_el_credito() -> None:
    provider = _Provider(ArtistRef("Lady Gaga", _CHANNEL))

    plan = await _resolve(None, provider)

    assert (plan.artist_name, plan.artist_name_normalized) == ("Lady Gaga", "lady gaga")
    assert plan.youtube_music_artist_id == _CHANNEL
    assert provider.calls == [_VIDEO]


@pytest.mark.parametrize(
    "credit",
    [ArtistRef("Lady Gaga", "UC" + "x" * 22), ArtistRef("Lady Gaga", None), None,
     UpstreamUnavailable("caído")],
)
async def test_credito_que_no_confirma_el_canal_crea_el_artista_sin_canal(credit: Any) -> None:
    plan = await _resolve(None, _Provider(credit))

    assert plan.youtube_music_artist_id is None
    assert plan.artist_name == "Lady Gaga & Bradley Cooper"


async def test_un_429_en_el_credito_sube_al_llamante() -> None:
    with pytest.raises(RateLimited):
        await _resolve(None, _Provider(RateLimited("429")))


async def test_canal_ya_conocido_no_llama_al_proveedor_y_no_cambia_el_plan() -> None:
    provider = _Provider(ArtistRef("Lady Gaga", _CHANNEL))
    original = _plan()

    plan = await _plan_with_artist_credit(
        _Engine(uuid.uuid4()), provider, original  # type: ignore[arg-type]
    )

    assert provider.calls == []
    assert plan == original


async def test_sin_canal_de_confianza_no_llama_al_proveedor() -> None:
    provider = _Provider(ArtistRef("Lady Gaga", _CHANNEL))
    original = _plan(channel_id=None)

    plan = await _plan_with_artist_credit(_Engine(None), provider, original)  # type: ignore[arg-type]

    assert provider.calls == []
    assert plan == original


def test_apply_artist_credit_recorta_y_normaliza_el_nombre() -> None:
    plan = apply_artist_credit(_plan(), ArtistRef("  Lady   GAGA ", _CHANNEL))

    assert plan.artist_name == "Lady   GAGA"
    assert plan.artist_name_normalized == "lady gaga"
