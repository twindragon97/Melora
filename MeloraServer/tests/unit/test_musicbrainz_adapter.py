"""Adaptador de MusicBrainz (M10 S26) con transporte falso: nunca sale a la red."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from melora.platform.config import (
    MUSICBRAINZ_CONTACT_ENV,
    load_musicbrainz_contact,
    validate_musicbrainz_contact,
)
from melora.platform.errors import ConfigurationError
from melora.providers.musicbrainz import MAX_BODY_BYTES, MbidStatus, MusicBrainzAdapter

MBID_A = "11111111-1111-1111-1111-111111111111"
MBID_B = "22222222-2222-2222-2222-222222222222"
CHANNEL = "UCabcdefghijklmnopqrstuv"


def _url(*mbids: str) -> dict:
    return {
        "resource": "x",
        "relations": [{"target-type": "artist", "artist": {"id": mbid}} for mbid in mbids],
    }


def _adapter(handler, contact: str | None = "ops@example.org") -> MusicBrainzAdapter:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return MusicBrainzAdapter(client=client, contact=contact, version="0.1.0")


def _json(body: object, status: int = 200):
    return lambda request: httpx.Response(status, json=body)


async def test_un_unico_mbid_es_resolved() -> None:
    adapter = _adapter(_json({"url-count": 2, "urls": [_url(MBID_A), _url(MBID_A)]}))
    result = await adapter.artist_for_channel(CHANNEL)
    assert (result.status, result.mbid) == (MbidStatus.RESOLVED, MBID_A)


async def test_respuesta_con_una_sola_url_sin_envoltorio_tambien_resuelve() -> None:
    result = await _adapter(_json(_url(MBID_A))).artist_for_channel(CHANNEL)
    assert (result.status, result.mbid) == (MbidStatus.RESOLVED, MBID_A)


async def test_404_es_not_found() -> None:
    result = await _adapter(_json({"error": "Not Found"}, 404)).artist_for_channel(CHANNEL)
    assert result.status is MbidStatus.NOT_FOUND


async def test_sin_relaciones_de_artista_es_not_found() -> None:
    result = await _adapter(_json({"urls": [_url()]})).artist_for_channel(CHANNEL)
    assert result.status is MbidStatus.NOT_FOUND


async def test_dos_mbid_distintos_son_ambiguos_y_no_se_elige() -> None:
    adapter = _adapter(_json({"urls": [_url(MBID_A), _url(MBID_B)]}))
    result = await adapter.artist_for_channel(CHANNEL)
    assert (result.status, result.mbid) == (MbidStatus.AMBIGUOUS, None)


async def test_503_con_retry_after_es_rate_limited_con_la_espera() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, headers={"Retry-After": "7"})

    result = await _adapter(handler).artist_for_channel(CHANNEL)
    assert (result.status, result.retry_after_seconds) == (MbidStatus.RATE_LIMITED, 7.0)


async def test_503_sin_retry_after_no_inventa_espera() -> None:
    result = await _adapter(lambda r: httpx.Response(503)).artist_for_channel(CHANNEL)
    assert (result.status, result.retry_after_seconds) == (MbidStatus.RATE_LIMITED, None)


async def test_retry_after_absurdo_se_acota() -> None:
    result = await _adapter(
        lambda r: httpx.Response(503, headers={"Retry-After": "99999999"})
    ).artist_for_channel(CHANNEL)
    assert result.retry_after_seconds == 3600.0


@pytest.mark.parametrize("error", [httpx.ConnectError("x"), httpx.ReadTimeout("x")])
async def test_red_y_timeout_son_unavailable_nunca_not_found(error: Exception) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error

    result = await _adapter(handler).artist_for_channel(CHANNEL)
    assert result.status is MbidStatus.UNAVAILABLE


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"<html>"),
        httpx.Response(200, json=[1]),
        httpx.Response(
            200, json={"urls": [{"relations": [{"target-type": "artist", "artist": {}}]}]}
        ),
        httpx.Response(400),
        httpx.Response(403),
    ],
)
async def test_respuesta_rota_o_4xx_es_unusable(response: httpx.Response) -> None:
    result = await _adapter(lambda r: response).artist_for_channel(CHANNEL)
    assert result.status is MbidStatus.UNUSABLE


@pytest.mark.parametrize("status", [500, 502, 504])
async def test_5xx_es_unavailable_porque_no_habla_del_canal(status: int) -> None:
    result = await _adapter(lambda r: httpx.Response(status)).artist_for_channel(CHANNEL)
    assert result.status is MbidStatus.UNAVAILABLE


async def test_sin_contacto_esta_disabled_y_no_pide_nada() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=_url(MBID_A))

    result = await _adapter(handler, contact=None).artist_for_channel(CHANNEL)
    assert result.status is MbidStatus.DISABLED
    assert calls == []


async def test_user_agent_exacto_y_las_dos_urls_en_una_peticion() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(404)

    await _adapter(handler).artist_for_channel(CHANNEL)
    assert len(seen) == 1
    request = seen[0]
    assert request.headers["User-Agent"] == "Melora/0.1.0 ( ops@example.org )"
    assert request.url.host == "musicbrainz.org"
    assert request.url.path == "/ws/2/url"
    params = request.url.params
    assert params.get_list("resource") == [
        f"https://music.youtube.com/channel/{CHANNEL}",
        f"https://www.youtube.com/channel/{CHANNEL}",
    ]
    assert params["inc"] == "artist-rels"
    assert params["fmt"] == "json"


@pytest.mark.parametrize("contact", ["a@b.c\r\nX-Evil: 1", "a@b.c\nX: 1", "", "   ", "x" * 201])
def test_contacto_invalido_se_rechaza(contact: str) -> None:
    with pytest.raises(ConfigurationError):
        validate_musicbrainz_contact(contact)


def test_el_adaptador_tambien_rechaza_un_contacto_con_crlf() -> None:
    with pytest.raises(ConfigurationError):
        _adapter(_json({}), contact="a@b.c\r\nX: 1")


def test_ajuste_ausente_o_vacio_es_none_y_presente_se_recorta(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("melora.platform.config.load_dotenv_into_environ", lambda start=None: None)
    monkeypatch.delenv(MUSICBRAINZ_CONTACT_ENV, raising=False)
    assert load_musicbrainz_contact() is None
    monkeypatch.setenv(MUSICBRAINZ_CONTACT_ENV, "")
    assert load_musicbrainz_contact() is None
    monkeypatch.setenv(MUSICBRAINZ_CONTACT_ENV, "  ops@example.org ")
    assert load_musicbrainz_contact() == "ops@example.org"


@pytest.mark.parametrize("contact", ["ops@exámple.org", "ops@b.c\u0085x", "ops@b.c\u009fx", "ops@b.c x"])
def test_contacto_no_ascii_o_c1_se_rechaza(contact: str) -> None:
    with pytest.raises(ConfigurationError):
        validate_musicbrainz_contact(contact)
    with pytest.raises(ConfigurationError):
        _adapter(_json({}), contact=contact)


def test_contacto_ascii_imprimible_se_acepta() -> None:
    assert validate_musicbrainz_contact("Ops <ops@example.org> https://x.example/~a?b=1") == (
        "Ops <ops@example.org> https://x.example/~a?b=1"
    )


async def test_cuerpo_con_anidamiento_profundo_es_unusable() -> None:
    depth = 200_000
    body = b"[" * depth + b"]" * depth
    result = await _adapter(lambda r: httpx.Response(200, content=body)).artist_for_channel(CHANNEL)
    assert result.status is MbidStatus.UNUSABLE


async def test_cuerpo_por_encima_del_tope_es_unusable_aunque_sea_json_valido() -> None:
    valid = b'{"relations": [{"target-type": "artist", "artist": {"id": "%s"}}]}' % MBID_A.encode()
    body = valid + b" " * (MAX_BODY_BYTES + 1)
    result = await _adapter(lambda r: httpx.Response(200, content=body)).artist_for_channel(CHANNEL)
    assert result.status is MbidStatus.UNUSABLE


async def test_plazo_total_agotado_es_unavailable() -> None:
    async def stalls(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(30)
        return httpx.Response(200, json=_url(MBID_A))

    client = httpx.AsyncClient(transport=httpx.MockTransport(stalls))
    adapter = MusicBrainzAdapter(
        client=client, contact="ops@example.org", version="0.1.0", total_deadline_seconds=0.05
    )
    result = await adapter.artist_for_channel(CHANNEL)
    assert result.status is MbidStatus.UNAVAILABLE
