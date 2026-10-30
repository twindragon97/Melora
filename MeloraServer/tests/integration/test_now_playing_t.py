"""M22 T-np (spec `m22-scrobbling.md` §2.4): `POST /api/v1/me/now-playing` contra PostgreSQL real.

Aplicación real (`create_app`, rol `app`), SQL real de `_SELECT_LINK`, `_SELECT_NAMES` y
`TRACK_VISIBLE_TO_USER_SQL`, puerta real sobre `lastfm_instance_state` y descifrado real de la `sk`.
Sólo se sustituyen las credenciales (el `conftest` las fuerza a `None`) y el transporte HTTP de Last.fm
(`httpx.MockTransport`), que registra lo que llegaría a la red.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import text

from melora.platform.config import LastFmCredentials
from melora.platform.field_encryption import FieldRef, encrypt_field
from melora.platform.keyring import KeyPurpose
from melora.providers.lastfm_client import LastFmClient
from tests.integration.seed_playback import enlazar, insertar_asset
from tests.integration.test_lastfm_t2 import Stack, _migrated, stack  # noqa: F401

URL = "/api/v1/me/now-playing"
_CREDENTIALS = LastFmCredentials(api_key="KEY-T-np", shared_secret="SECRET-T-np")
_SECRET_TITLE = "ZZ-Titulo-Reservado-np"
_SECRET_ARTIST = "ZZ-Artista-Reservado-np"
_BROKEN_CIPHER = b"no-es-un-cifrado-valido-0123456789"


class Lastfm:
    """Transporte simulado: guarda los parámetros de cada petición y responde con `responder`."""

    def __init__(self) -> None:
        self.requests: list[dict[str, str]] = []
        self.responder = lambda params: httpx.Response(200, json={"nowplaying": {}})

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        self.requests.append(params)
        return self.responder(params)

    def error(self, code: int) -> None:
        self.responder = lambda params: httpx.Response(200, json={"error": code, "message": "x"})


@pytest.fixture
async def lastfm(stack: Stack):
    fake = Lastfm()
    http = httpx.Client(transport=httpx.MockTransport(fake.handler), follow_redirects=False)
    service = stack.client._transport.app.state.now_playing_service
    service._credentials_loader = lambda: _CREDENTIALS
    service._client_factory = lambda credentials: LastFmClient(credentials, http, None)
    fake.service = service
    await _reset_gate(stack)
    yield fake
    await _reset_gate(stack)
    service.shutdown()
    http.close()


async def _reset_gate(stack: Stack) -> None:
    async with stack.engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE lastfm_instance_state SET stopped_at = NULL, stop_reason = NULL, "
                "rate_limited_until = NULL, consecutive_rate_limits = 0 WHERE id = 1"
            )
        )


async def _gate_row(stack: Stack):
    return await stack.one(
        "SELECT stop_reason, rate_limited_until, consecutive_rate_limits FROM lastfm_instance_state WHERE id = 1"
    )


async def _linked_user(stack: Stack, *, status: str = "linked", cipher: bytes | None = None, link: bool = True):
    user_id, header = await stack.login()
    session_key = f"SK-{uuid.uuid4().hex[:12]}"
    if link:
        await _insert_link(stack, user_id, session_key, status, cipher)
    return user_id, header, session_key


async def _insert_link(stack: Stack, user_id, session_key: str, status: str, cipher: bytes | None = None):
    version = 1
    if cipher is None:
        cipher, version = encrypt_field(
            stack.keyring,
            KeyPurpose.USER_SECRETS,
            FieldRef("lastfm_link", "session_key_ciphertext", str(user_id)),
            session_key.encode(),
        )
    async with stack.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                "session_key_ciphertext, session_key_key_version, status) "
                "VALUES (:u, :n, :n, :c, :v, :s)"
            ),
            {"u": user_id, "n": f"lfm{uuid.uuid4().hex[:8]}", "c": cipher, "v": version, "s": status},
        )


async def _bind_asset(stack: Stack, track_id: uuid.UUID) -> None:
    async with stack.engine.begin() as connection:
        asset = await insertar_asset(connection)
        await enlazar(connection, track_id, asset, is_primary=True, bound_at=datetime.now(UTC))


async def _visible_track(stack: Stack) -> uuid.UUID:
    track_id = await stack.world.track()
    stack.world.album_ids.append(await stack.world.album(track_id))
    await _bind_asset(stack, track_id)
    return track_id


async def _post(stack: Stack, lastfm: Lastfm, header, track_id: uuid.UUID):
    lastfm.service._last_attempt.clear()  # el intervalo de 2 s por usuario no es lo que se prueba aquí
    response = await stack.client.post(URL, headers=header, json={"track_id": str(track_id)})
    while lastfm.service._tasks:
        await asyncio.gather(*list(lastfm.service._tasks))
    return response


async def _snapshot(stack: Stack):
    counts = [
        await stack.count(f"SELECT count(*) FROM {table}")
        for table in ("scrobble_outbox", "listen", "lastfm_love_queue", "audit_event")
    ]
    state = (await stack.one("SELECT to_jsonb(s)::text AS j FROM lastfm_instance_state s WHERE id = 1"))["j"]
    return counts, state


# --- 1. extremo a extremo ------------------------------------------------------------------------


async def test_vinculo_linked_y_pista_visible_envia_update_now_playing_con_la_sk_real(
    stack: Stack, lastfm: Lastfm
) -> None:
    _, header, session_key = await _linked_user(stack)
    track_id = await _visible_track(stack)

    response = await _post(stack, lastfm, header, track_id)

    assert response.status_code == 204 and response.content == b""
    [params] = lastfm.requests
    assert params["method"] == "track.updateNowPlaying"
    assert params["sk"] == session_key
    assert params["artist"] == "Artista" and params["track"] == "Pista"
    assert params["album"] == "Album"
    assert params["api_key"] == _CREDENTIALS.api_key and params["api_sig"]


# --- 2. 204 sin llamada --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "scenario", ["sin_vinculo", "auth_error", "pista_no_visible", "puerta_parada", "disyuntor_abierto", "disyuntor_vencido"]
)
async def test_descartes_responden_204_sin_llamar_y_el_control_si_llama(
    scenario: str, stack: Stack, lastfm: Lastfm
) -> None:
    user_id, header, session_key = await _linked_user(
        stack, status="auth_error" if scenario == "auth_error" else "linked", link=scenario != "sin_vinculo"
    )
    track_id = await _visible_track(stack) if scenario != "pista_no_visible" else await stack.world.track()
    async with stack.engine.begin() as connection:
        if scenario == "puerta_parada":
            await connection.execute(
                text("UPDATE lastfm_instance_state SET stopped_at = now(), stop_reason = 'suspended' WHERE id = 1")
            )
        elif scenario == "disyuntor_abierto":
            await connection.execute(
                text(
                    "UPDATE lastfm_instance_state SET rate_limited_until = now() + interval '1 hour', "
                    "consecutive_rate_limits = 1 WHERE id = 1"
                )
            )
        elif scenario == "disyuntor_vencido":
            await connection.execute(
                text(
                    "UPDATE lastfm_instance_state SET rate_limited_until = now() - interval '1 hour', "
                    "consecutive_rate_limits = 1 WHERE id = 1"
                )
            )

    response = await _post(stack, lastfm, header, track_id)

    assert response.status_code == 204
    assert lastfm.requests == [], scenario

    # Control: quitado el único impedimento, la misma petición sí envía; así el descarte no es vacuo.
    if scenario == "sin_vinculo":
        await _insert_link(stack, user_id, session_key, "linked")
    elif scenario == "auth_error":
        async with stack.engine.begin() as connection:
            await connection.execute(
                text("UPDATE lastfm_link SET status = 'linked' WHERE user_id = :u"), {"u": user_id}
            )
    elif scenario == "pista_no_visible":
        await _bind_asset(stack, track_id)
    else:
        await _reset_gate(stack)
    assert (await _post(stack, lastfm, header, track_id)).status_code == 204
    assert [params["sk"] for params in lastfm.requests] == [session_key], scenario


async def test_pista_inexistente_es_204_sin_llamada(stack: Stack, lastfm: Lastfm) -> None:
    _, header, _ = await _linked_user(stack)

    response = await _post(stack, lastfm, header, uuid.uuid4())

    assert response.status_code == 204 and lastfm.requests == []


async def test_sk_no_descifrable_es_204_sin_llamada(stack: Stack, lastfm: Lastfm) -> None:
    _, header, _ = await _linked_user(stack, cipher=_BROKEN_CIPHER)
    track_id = await _visible_track(stack)

    response = await _post(stack, lastfm, header, track_id)

    assert response.status_code == 204 and lastfm.requests == []


# --- 3. sin escritura ----------------------------------------------------------------------------


async def test_un_envio_correcto_no_escribe_en_scrobble_outbox_listen_ni_en_la_puerta(
    stack: Stack, lastfm: Lastfm
) -> None:
    _, header, _ = await _linked_user(stack)
    track_id = await _visible_track(stack)
    before = await _snapshot(stack)

    response = await _post(stack, lastfm, header, track_id)

    assert response.status_code == 204 and len(lastfm.requests) == 1
    assert await _snapshot(stack) == before


# --- 4. códigos de Last.fm sobre la puerta -------------------------------------------------------


async def test_error_26_para_la_puerta_en_la_fila_real(stack: Stack, lastfm: Lastfm) -> None:
    _, header, _ = await _linked_user(stack)
    track_id = await _visible_track(stack)
    lastfm.error(26)

    assert (await _post(stack, lastfm, header, track_id)).status_code == 204

    row = await _gate_row(stack)
    assert row["stop_reason"] == "suspended" and row["rate_limited_until"] is None


async def test_error_29_abre_el_disyuntor_en_la_fila_real(stack: Stack, lastfm: Lastfm) -> None:
    _, header, _ = await _linked_user(stack)
    track_id = await _visible_track(stack)
    lastfm.error(29)

    assert (await _post(stack, lastfm, header, track_id)).status_code == 204

    row = await _gate_row(stack)
    assert row["stop_reason"] is None
    assert row["rate_limited_until"] is not None and row["consecutive_rate_limits"] == 1


async def test_error_10_no_toca_la_puerta(stack: Stack, lastfm: Lastfm) -> None:
    _, header, _ = await _linked_user(stack)
    track_id = await _visible_track(stack)
    lastfm.error(10)

    response = await _post(stack, lastfm, header, track_id)

    assert response.status_code == 204 and len(lastfm.requests) == 1
    row = await _gate_row(stack)
    assert row["stop_reason"] is None and row["rate_limited_until"] is None
    assert row["consecutive_rate_limits"] == 0


# --- 5. validación y sesión ----------------------------------------------------------------------


async def test_campo_extra_es_422_y_no_llama(stack: Stack, lastfm: Lastfm) -> None:
    _, header, _ = await _linked_user(stack)
    track_id = await _visible_track(stack)

    response = await stack.client.post(URL, headers=header, json={"track_id": str(track_id), "extra": 1})

    assert response.status_code == 422 and lastfm.requests == []


async def test_sin_sesion_es_401(stack: Stack, lastfm: Lastfm) -> None:
    response = await stack.client.post(URL, json={"track_id": str(uuid.uuid4())})

    assert response.status_code == 401 and lastfm.requests == []


# --- 6. nada sensible en el registro -------------------------------------------------------------


async def test_el_registro_no_lleva_id_titulo_artista_ni_sk(
    stack: Stack, lastfm: Lastfm, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    ok_user, ok_header, ok_sk = await _linked_user(stack)
    _, broken_header, _ = await _linked_user(stack, cipher=_BROKEN_CIPHER)
    track_id = await _visible_track(stack)
    async with stack.engine.begin() as connection:
        await connection.execute(
            text("UPDATE track SET title = :t WHERE id = :i"), {"t": _SECRET_TITLE, "i": track_id}
        )
        await connection.execute(
            text("UPDATE artist SET name = :n WHERE id = (SELECT primary_artist_id FROM track WHERE id = :i)"),
            {"n": _SECRET_ARTIST, "i": track_id},
        )
    lastfm.error(11)  # un error de Last.fm que se descarta

    await _post(stack, lastfm, ok_header, track_id)
    await _post(stack, lastfm, broken_header, track_id)

    assert len(lastfm.requests) == 1 and lastfm.requests[0]["artist"] == _SECRET_ARTIST
    lines = [f"{record.getMessage()} {record.exc_text or ''}" for record in caplog.records]
    assert any("decrypt_failed" in line for line in lines), "el escenario no registró el fallo de descifrado"
    for line in lines:
        assert str(track_id) not in line
        assert _SECRET_TITLE not in line and _SECRET_ARTIST not in line
        assert ok_sk not in line
