"""`GET`/`HEAD /api/v1/media/audio/{asset_id}` (M17 P3), sin base real.

El lector de `audio_asset` y la comprobación de sesión viva son dobles; el
llavero, el ticket, el fichero y la ruta HTTP son de verdad. La integración
contra PostgreSQL es otra pieza.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession, SessionRejected
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.media_authorization import authorize_audio_request
from melora.interfaces.http.routes.media_audio import build_media_audio_router
from melora.media.audio_ticket_authorizer import AudioTicketAuthorizer
from melora.media.servable_audio import ServableAudio
from melora.media.ticket import (
    SESSION_NOT_ALIVE,
    MediaTicketClaims,
    MediaTicketRejected,
    mint_audio_ticket,
)
from melora.platform.errors import DatabaseUnavailableError
from melora.platform.keyring import Keyring

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
_OTHER_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(1, 33))})
_NOW = datetime(2026, 10, 12, 12, 0, 0, tzinfo=timezone.utc)
_USER_ID = uuid.uuid4()
_SESSION_ID = uuid.uuid4()
_ASSET_ID = uuid.uuid4()
_OTHER_ASSET_ID = uuid.uuid4()
_CONTENT = bytes(range(256)) * 4  # 1024 bytes, cada posición distinguible
_SHA = "ab" * 32
_STORAGE_REF = f"audio/{_SHA[0:2]}/{_SHA[2:4]}/{_SHA}.webm"
_BEARER_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=_SESSION_ID, role="listener", remember_device=False
)


def _audio(**overrides: object) -> ServableAudio:
    fields: dict[str, object] = {
        "storage_ref": _STORAGE_REF,
        "byte_size": len(_CONTENT),
        "container": "webm",
        "codec": "opus",
        "bitrate_bps": 128_000,
        "sample_rate_hz": 48_000,
        "channels": 2,
        "content_sha256": _SHA,
        "duration_ms": 215_000,
    }
    fields.update(overrides)
    return ServableAudio(**fields)  # type: ignore[arg-type]


@dataclass
class _FakeReader:
    assets: dict[UUID, ServableAudio] = field(default_factory=dict)
    failure: Exception | None = None
    calls: list[UUID] = field(default_factory=list)

    async def find_available(self, asset_id: UUID) -> ServableAudio | None:
        self.calls.append(asset_id)
        if self.failure is not None:
            raise self.failure
        return self.assets.get(asset_id)


@dataclass
class _FakeLiveness:
    alive: bool = True
    failure: Exception | None = None

    async def require_alive(self, claims: MediaTicketClaims):
        if self.failure is not None:
            raise self.failure
        return claims if self.alive else MediaTicketRejected(SESSION_NOT_ALIVE)


class _FakeValidator:
    def __init__(self, accepted_token: str = "access-token") -> None:
        self._accepted_token = accepted_token

    async def validate(self, access_token: str):
        if access_token == self._accepted_token:
            return _BEARER_SESSION
        return SessionRejected("auth.token_invalid")

    async def touch_last_seen(self, session_id: UUID) -> None:
        return None


class _FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


@dataclass
class _Harness:
    app: FastAPI
    reader: _FakeReader
    liveness: _FakeLiveness


def _harness(
    media_root: Path,
    *,
    audio: ServableAudio | None = None,
    write_file: bool = True,
    permissions: frozenset[Permission] = frozenset({Permission.PLAYBACK_USE}),
) -> _Harness:
    audio = audio or _audio()
    if write_file:
        target = media_root / audio.storage_ref
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_CONTENT)
    reader = _FakeReader(assets={_ASSET_ID: audio})
    liveness = _FakeLiveness()
    app = FastAPI()
    app.include_router(build_media_audio_router(reader, media_root))  # type: ignore[arg-type]
    app.state.audio_ticket_authorizer = AudioTicketAuthorizer(
        keyring_provider=lambda: _KEYRING,
        liveness=liveness,  # type: ignore[arg-type]
        clock=lambda: _NOW,
    )
    app.state.session_validator = _FakeValidator()
    app.state.permission_store = _FakePermissionStore(permissions)
    install_error_handlers(app)
    return _Harness(app=app, reader=reader, liveness=liveness)


def _ticket(
    asset_id: UUID = _ASSET_ID,
    profile: str = "original",
    *,
    keyring: Keyring = _KEYRING,
    now: datetime = _NOW,
) -> str:
    ticket, _ = mint_audio_ticket(
        keyring,
        user_id=_USER_ID,
        session_id=_SESSION_ID,
        asset_id=str(asset_id),
        profile=profile,
        now=now,
    )
    return ticket


async def _request(
    harness: _Harness,
    method: str = "GET",
    *,
    ticket: str | None = None,
    asset: str | UUID = _ASSET_ID,
    profile: str = "original",
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    params = {"prf": profile}
    if ticket is not None:
        params["ticket"] = ticket
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=harness.app), base_url="http://testserver"
    ) as client:
        return await client.request(
            method, f"/api/v1/media/audio/{asset}", params=params, headers=headers
        )


# --- Autorización (prioridad 1) ------------------------------------------------


async def test_un_ticket_valido_sirve_el_fichero_completo(tmp_path: Path) -> None:
    harness = _harness(tmp_path)

    response = await _request(harness, ticket=_ticket())

    assert response.status_code == 200
    assert response.content == _CONTENT
    assert response.headers["content-length"] == str(len(_CONTENT))


async def test_sin_ticket_ni_cabecera_es_401_y_no_toca_la_base(tmp_path: Path) -> None:
    harness = _harness(tmp_path)

    response = await _request(harness)

    assert response.status_code == 401
    assert response.json()["code"] == "auth.token_missing"
    assert harness.reader.calls == []


@pytest.mark.parametrize(
    ("ticket_factory", "expected_code"),
    [
        (lambda: _ticket(keyring=_OTHER_KEYRING), "media_ticket.invalid_signature"),
        (lambda: "no-es-un-ticket", "media_ticket.invalid_signature"),
        (
            lambda: _ticket(now=_NOW - timedelta(hours=7)),
            "media_ticket.expired",
        ),
        (lambda: _ticket(asset_id=_OTHER_ASSET_ID), "media_ticket.resource_id_mismatch"),
        (lambda: _ticket(profile="high"), "media_ticket.profile_mismatch"),
    ],
)
async def test_un_ticket_que_no_autoriza_esto_es_401_con_su_motivo(
    tmp_path: Path, ticket_factory, expected_code: str
) -> None:
    harness = _harness(tmp_path)

    response = await _request(harness, ticket=ticket_factory())

    assert response.status_code == 401
    assert response.json()["code"] == expected_code
    assert harness.reader.calls == []


async def test_la_sesion_cerrada_corta_la_reproduccion(tmp_path: Path) -> None:
    harness = _harness(tmp_path)
    harness.liveness.alive = False

    response = await _request(harness, ticket=_ticket())

    assert response.status_code == 401
    assert response.json()["code"] == SESSION_NOT_ALIVE
    assert response.content != _CONTENT


async def test_el_ticket_se_valida_antes_de_resolver_el_rango(tmp_path: Path) -> None:
    """Un `Range` bien formado no puede saltarse la autorización (ADR-0006 §9.6)."""
    harness = _harness(tmp_path)

    response = await _request(
        harness, ticket=_ticket(keyring=_OTHER_KEYRING), headers={"Range": "bytes=0-9"}
    )

    assert response.status_code == 401
    assert "content-range" not in response.headers


async def test_base_caida_al_comprobar_la_sesion_es_503_y_no_401(tmp_path: Path) -> None:
    harness = _harness(tmp_path)
    harness.liveness.failure = DatabaseUnavailableError("sin base")

    response = await _request(harness, ticket=_ticket())

    assert response.status_code == 503


async def test_authorization_bearer_es_equivalente_al_ticket(tmp_path: Path) -> None:
    harness = _harness(tmp_path)

    response = await _request(harness, headers={"Authorization": "Bearer access-token"})

    assert response.status_code == 200
    assert response.content == _CONTENT


async def test_un_ticket_vacio_en_la_query_no_desactiva_el_camino_por_bearer(
    tmp_path: Path,
) -> None:
    """H5 (auditoría de seguridad M17): FastAPI entrega `""`, no `None`, para
    `?ticket=` vacío. Antes del arreglo, eso bastaba para que la guarda tomara
    el camino del ticket (y lo rechazara con `media_ticket.invalid_signature`)
    en vez de mirar el `Bearer` válido que también llegó.
    """
    harness = _harness(tmp_path)

    response = await _request(
        harness, ticket="", headers={"Authorization": "Bearer access-token"}
    )

    assert response.status_code == 200
    assert response.content == _CONTENT


async def test_bearer_sin_playback_use_es_403(tmp_path: Path) -> None:
    harness = _harness(tmp_path, permissions=frozenset())

    response = await _request(harness, headers={"Authorization": "Bearer access-token"})

    assert response.status_code == 403
    assert harness.reader.calls == []


async def test_bearer_invalido_es_401(tmp_path: Path) -> None:
    harness = _harness(tmp_path)

    response = await _request(harness, headers={"Authorization": "Bearer otro"})

    assert response.status_code == 401
    assert harness.reader.calls == []


async def test_el_id_del_asset_en_mayusculas_es_el_mismo_asset(tmp_path: Path) -> None:
    harness = _harness(tmp_path)

    response = await _request(harness, ticket=_ticket(), asset=str(_ASSET_ID).upper())

    assert response.status_code == 200


async def test_un_id_que_no_es_uuid_es_404_si_se_esta_autorizado(tmp_path: Path) -> None:
    harness = _harness(tmp_path)

    response = await _request(harness, headers={"Authorization": "Bearer access-token"}, asset="x")

    assert response.status_code == 404


async def test_la_guarda_liga_el_ticket_al_parametro_de_ruta_no_al_de_query(
    tmp_path: Path,
) -> None:
    """H1 (auditoría de seguridad M17, ADR-0008 §5.2).

    Monta una ruta cuyo parámetro de camino se llama `resource_id` (no
    `asset_id`) y le engancha la misma guarda. Si la guarda tomara `asset_id`
    como parámetro propio, FastAPI lo resolvería por nombre contra la
    *query* -- un valor que elige quien llama -- y un ticket válido para
    `_ASSET_ID` autorizaría la petición aunque el manejador sirva
    `_OTHER_ASSET_ID`. La guarda corregida lee `request.path_params`, no
    encuentra `asset_id` ahí (el parámetro real se llama `resource_id`) y
    rechaza, sin mirar la query en absoluto.
    """
    harness = _harness(tmp_path)
    router = APIRouter()

    @router.get(
        "/api/v1/media/mismatch/{resource_id}",
        dependencies=[Depends(authorize_audio_request)],
    )
    async def _mismatched_route(resource_id: str) -> dict[str, str]:  # pragma: no cover
        return {"served": resource_id}

    harness.app.include_router(router)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=harness.app), base_url="http://testserver"
    ) as client:
        response = await client.get(
            f"/api/v1/media/mismatch/{_OTHER_ASSET_ID}",
            params={"prf": "original", "ticket": _ticket(), "asset_id": str(_ASSET_ID)},
        )

    assert response.status_code == 401
    assert response.json()["code"] == "media_ticket.resource_id_mismatch"


async def test_el_ticket_nunca_llega_al_log(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    harness = _harness(tmp_path, write_file=False)
    ticket = _ticket()

    await _request(harness, ticket=ticket)  # el fichero falta: ruta que sí registra
    await _request(harness, ticket=ticket[:-3] + "xyz")  # firma inválida

    # Solo los registros de Melora: `httpx` (el cliente de la prueba) registra la
    # URL que él mismo pidió, y el log de acceso de Uvicorn lo cubre su filtro
    # (`test_media_ticket_log_redaction.py`).
    melora_records = [r for r in caplog.records if r.name.startswith("melora")]
    assert melora_records, "la prueba no ejerce ninguna ruta de Melora que registre"
    emitted = " ".join(r.getMessage() for r in melora_records)
    assert ticket not in emitted
    assert ticket.partition(".")[0] not in emitted


# --- Range (prioridad 2) -------------------------------------------------------


async def test_sin_range_es_200_con_content_length_exacto_y_accept_ranges(tmp_path: Path) -> None:
    response = await _request(_harness(tmp_path), ticket=_ticket())

    assert response.status_code == 200
    assert response.headers["accept-ranges"] == "bytes"
    assert int(response.headers["content-length"]) == len(response.content) == len(_CONTENT)
    assert "content-range" not in response.headers


async def test_un_rango_es_206_con_content_range_y_solo_esos_bytes(tmp_path: Path) -> None:
    response = await _request(
        _harness(tmp_path), ticket=_ticket(), headers={"Range": "bytes=10-19"}
    )

    assert response.status_code == 206
    assert response.headers["content-range"] == f"bytes 10-19/{len(_CONTENT)}"
    assert response.headers["content-length"] == "10"
    assert response.content == _CONTENT[10:20]


async def test_rango_abierto_y_de_sufijo(tmp_path: Path) -> None:
    harness = _harness(tmp_path)
    ticket = _ticket()

    open_ended = await _request(harness, ticket=ticket, headers={"Range": "bytes=1000-"})
    suffix = await _request(harness, ticket=ticket, headers={"Range": "bytes=-4"})

    assert open_ended.status_code == 206
    assert open_ended.content == _CONTENT[1000:]
    assert open_ended.headers["content-range"] == f"bytes 1000-1023/{len(_CONTENT)}"
    assert suffix.status_code == 206
    assert suffix.content == _CONTENT[-4:]


async def test_rango_no_satisfacible_es_416_con_content_range_de_tamano(tmp_path: Path) -> None:
    response = await _request(
        _harness(tmp_path), ticket=_ticket(), headers={"Range": f"bytes={len(_CONTENT)}-"}
    )

    assert response.status_code == 416
    assert response.headers["content-range"] == f"bytes */{len(_CONTENT)}"
    assert response.content == b""


async def test_rango_multiple_se_responde_200_con_la_entidad_completa(tmp_path: Path) -> None:
    response = await _request(
        _harness(tmp_path), ticket=_ticket(), headers={"Range": "bytes=0-99,200-299"}
    )

    assert response.status_code == 200
    assert response.content == _CONTENT
    assert "multipart" not in response.headers["content-type"]


async def test_un_seek_repite_el_mismo_ticket_en_otra_peticion(tmp_path: Path) -> None:
    harness = _harness(tmp_path)
    ticket = _ticket()

    first = await _request(harness, ticket=ticket, headers={"Range": "bytes=0-9"})
    second = await _request(harness, ticket=ticket, headers={"Range": "bytes=500-509"})

    assert (first.status_code, second.status_code) == (206, 206)
    assert second.content == _CONTENT[500:510]


# --- HEAD, validadores y cabeceras (prioridad 3) -------------------------------


async def test_head_lleva_las_mismas_cabeceras_y_ningun_cuerpo(tmp_path: Path) -> None:
    harness = _harness(tmp_path)
    ticket = _ticket()

    get = await _request(harness, "GET", ticket=ticket)
    head = await _request(harness, "HEAD", ticket=ticket)

    assert head.status_code == 200
    assert head.content == b""
    assert head.headers["content-length"] == str(len(_CONTENT))
    for name in ("etag", "content-type", "accept-ranges", "cache-control", "x-melora-codec"):
        assert head.headers[name] == get.headers[name]


async def test_head_con_range_es_206_sin_cuerpo(tmp_path: Path) -> None:
    response = await _request(
        _harness(tmp_path), "HEAD", ticket=_ticket(), headers={"Range": "bytes=0-9"}
    )

    assert response.status_code == 206
    assert response.content == b""
    assert response.headers["content-range"] == f"bytes 0-9/{len(_CONTENT)}"


async def test_head_tambien_exige_autorizacion(tmp_path: Path) -> None:
    response = await _request(_harness(tmp_path), "HEAD", ticket="no-es-un-ticket")

    assert response.status_code == 401


async def test_el_etag_es_fuerte_y_lleva_hash_y_perfil(tmp_path: Path) -> None:
    harness = _harness(tmp_path)

    original = await _request(harness, ticket=_ticket())
    high = await _request(harness, ticket=_ticket(profile="high"), profile="high")

    etag = original.headers["etag"]
    assert etag.startswith('"') and not etag.startswith("W/")
    assert _SHA in etag and "original" in etag
    assert high.headers["etag"] != etag


async def test_if_none_match_que_coincide_es_304_sin_cuerpo(tmp_path: Path) -> None:
    harness = _harness(tmp_path)
    ticket = _ticket()
    etag = (await _request(harness, ticket=ticket)).headers["etag"]

    response = await _request(harness, ticket=ticket, headers={"If-None-Match": etag})

    assert response.status_code == 304
    assert response.content == b""
    assert response.headers["etag"] == etag
    assert "public" not in response.headers["cache-control"]


async def test_if_range_con_etag_vigente_mantiene_el_206_y_con_otro_va_completo(
    tmp_path: Path,
) -> None:
    harness = _harness(tmp_path)
    ticket = _ticket()
    etag = (await _request(harness, ticket=ticket)).headers["etag"]

    same = await _request(
        harness, ticket=ticket, headers={"Range": "bytes=0-9", "If-Range": etag}
    )
    stale = await _request(
        harness, ticket=ticket, headers={"Range": "bytes=0-9", "If-Range": '"viejo"'}
    )

    assert same.status_code == 206
    assert stale.status_code == 200
    assert stale.content == _CONTENT


async def test_cache_control_es_private_nunca_public(tmp_path: Path) -> None:
    response = await _request(_harness(tmp_path), ticket=_ticket())

    cache_control = response.headers["cache-control"]
    assert cache_control.startswith("private")
    assert "public" not in cache_control
    assert "immutable" in cache_control


async def test_content_type_es_el_real_y_nunca_octet_stream(tmp_path: Path) -> None:
    webm = await _request(_harness(tmp_path), ticket=_ticket())
    assert webm.headers["content-type"] == "audio/webm"

    m4a_audio = _audio(container="m4a", storage_ref=_STORAGE_REF.replace(".webm", ".m4a"))
    m4a = await _request(_harness(tmp_path, audio=m4a_audio), ticket=_ticket())
    assert m4a.headers["content-type"] == "audio/mp4"


async def test_cabeceras_x_melora_llevan_los_datos_reales_y_ninguna_atribucion(
    tmp_path: Path,
) -> None:
    response = await _request(_harness(tmp_path), ticket=_ticket())

    assert response.headers["x-melora-codec"] == "opus"
    assert response.headers["x-melora-bitrate"] == "128000"
    assert response.headers["x-melora-sample-rate"] == "48000"
    assert response.headers["x-melora-channels"] == "2"
    assert response.headers["x-melora-profile"] == "original"
    extras = {name for name in response.headers if name.startswith("x-melora-")}
    assert extras == {
        "x-melora-codec",
        "x-melora-bitrate",
        "x-melora-sample-rate",
        "x-melora-channels",
        "x-melora-duration-ms",
        "x-melora-profile",
    }


# --- Lo que no se puede servir -------------------------------------------------


async def test_asset_inexistente_o_no_disponible_es_404(tmp_path: Path) -> None:
    harness = _harness(tmp_path)

    response = await _request(
        harness, ticket=_ticket(asset_id=_OTHER_ASSET_ID), asset=_OTHER_ASSET_ID
    )

    assert response.status_code == 404


async def test_fichero_ausente_es_404_y_se_registra_sin_el_ticket(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.ERROR)

    response = await _request(_harness(tmp_path, write_file=False), ticket=_ticket())

    assert response.status_code == 404
    assert "no existe" in caplog.text


async def test_tamano_distinto_al_de_la_fila_es_404_no_un_content_length_falso(
    tmp_path: Path,
) -> None:
    response = await _request(
        _harness(tmp_path, audio=_audio(byte_size=len(_CONTENT) + 1)), ticket=_ticket()
    )

    assert response.status_code == 404


@pytest.mark.parametrize(
    "storage_ref", ["/etc/passwd", "audio/../../secreto.webm", "audio/../../../x.webm"]
)
async def test_storage_ref_que_se_sale_de_la_raiz_no_se_sirve(
    tmp_path: Path, storage_ref: str
) -> None:
    media_root = tmp_path / "media"
    media_root.mkdir()
    (tmp_path / "secreto.webm").write_bytes(_CONTENT)
    harness = _harness(media_root, audio=_audio(storage_ref=storage_ref), write_file=False)

    response = await _request(harness, ticket=_ticket())

    assert response.status_code == 404


async def test_contenedor_desconocido_no_se_sirve_con_un_tipo_inventado(tmp_path: Path) -> None:
    audio = _audio(container="xyz", storage_ref=_STORAGE_REF.replace(".webm", ".xyz"))

    response = await _request(_harness(tmp_path, audio=audio), ticket=_ticket())

    assert response.status_code == 404


async def test_base_caida_al_leer_el_asset_es_503(tmp_path: Path) -> None:
    harness = _harness(tmp_path)
    harness.reader.failure = DatabaseUnavailableError("sin base")

    response = await _request(harness, ticket=_ticket())

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"


async def test_perfil_no_publicado_con_bearer_es_404(tmp_path: Path) -> None:
    response = await _request(
        _harness(tmp_path), headers={"Authorization": "Bearer access-token"}, profile="low"
    )

    assert response.status_code == 404
