"""D-252, S-live1b: el `V` de la biblioteca externa sin carátula, por las rutas reales (`melora_ci`).

Aparte de `test_artwork_virtual_serving.py` porque usa los ayudantes y la limpieza de la
prueba de artistas externos (T4), que no se llevan bien con los de la cadena de carátulas.
"""

from __future__ import annotations

import uuid

from melora.interfaces.http.app import create_app
from melora.media.artwork_virtual import VirtualArtworkKind, virtual_artwork_id
from tests.integration.test_external_artists_t4 import (  # noqa: F401  (fixtures y ayudas)
    _EXTERNAL,
    _Provider,
    _call,
    _channel,
    _migrated,
    _owner,
    _session,
)
from tests.integration.test_media_audio_endpoint import _KEYRING


async def _followed_row_id(test_db_env, browse_id: str, user_id: uuid.UUID) -> uuid.UUID:
    rows = await _owner(
        test_db_env,
        "SELECT id FROM followed_external_artist WHERE browse_id = :b AND user_id = :u",
        {"b": browse_id, "u": user_id},
    )
    return rows[0][0]


def _expect_pending_virtual(element: dict, expected: uuid.UUID) -> None:
    assert element["artwork_id"] == str(expected)
    assert uuid.UUID(element["artwork_id"]).version == 8
    assert element["state"] == "pending"
    assert element["blurhash"] is None
    assert element["url"] is None
    assert element["expires_at"] is None


async def test_an_external_row_without_artwork_gets_a_virtual_id_of_its_own_row(
    test_db_env,
) -> None:
    provider = _Provider({_channel("a"): "Compartido"})
    app = create_app(catalog_provider_factory=lambda: provider, keyring=_KEYRING)
    user_a, headers_a = await _session(test_db_env, app)
    user_b, headers_b = await _session(test_db_env, app)
    for headers in (headers_a, headers_b):
        await _call(app, "PUT", _EXTERNAL, headers, params={"browse_id": _channel("a")})

    listed_a = (await _call(app, "GET", _EXTERNAL, headers_a)).json()["items"][0]["artist"]
    listed_b = (await _call(app, "GET", _EXTERNAL, headers_b)).json()["items"][0]["artist"]
    again_a = (await _call(app, "GET", _EXTERNAL, headers_a)).json()["items"][0]["artist"]

    row_a = await _followed_row_id(test_db_env, _channel("a"), user_a)
    row_b = await _followed_row_id(test_db_env, _channel("a"), user_b)
    _expect_pending_virtual(
        listed_a["artwork"],
        virtual_artwork_id(_KEYRING, VirtualArtworkKind.FOLLOWED_EXTERNAL_ARTIST, row_a),
    )
    _expect_pending_virtual(
        listed_b["artwork"],
        virtual_artwork_id(_KEYRING, VirtualArtworkKind.FOLLOWED_EXTERNAL_ARTIST, row_b),
    )
    assert listed_a["artwork"]["artwork_id"] != listed_b["artwork"]["artwork_id"]
    assert again_a["artwork"] == listed_a["artwork"]
