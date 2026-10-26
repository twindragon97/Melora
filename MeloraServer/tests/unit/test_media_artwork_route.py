"""`GET /api/v1/media/artwork/{artwork_id}/{profile}` (M27 S7a, spec §1.7), sin base real.

El lector de carátulas y la comprobación de sesión viva son dobles; el llavero, el
ticket, la guarda y la ruta HTTP son de verdad. Los derivados y el fetch-through son dobles (S7b); la integración es T2.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.session_validation import AuthenticatedSession, SessionRejected
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.refresh_session_rate_limit import RefreshSessionRateLimiter
from melora.interfaces.http.routes.media_artwork import build_media_artwork_router
from melora.interfaces.http.routes.server import build_server_router
from melora.media.artwork_servable import ServableArtwork, ServableArtworkReader
from melora.media.artwork_ticket_authorizer import ArtworkTicketAuthorizer
from melora.media.artwork_servable import _MARK_ORIGINAL_MISSING_SQL
from melora.media.derivatives import DerivativeUnavailableError, OriginalMissingError
from melora.media.image_cpu import ImageCpuBusyError
from melora.media.ticket import (
    ARTWORK_TICKET_TTL,
    SESSION_NOT_ALIVE,
    MediaTicketClaims,
    MediaTicketRejected,
    mint_artwork_ticket,
)
from melora.platform.config import HandshakeSettings
from melora.platform.keyring import Keyring
from melora.platform.logging import MediaTicketRedactionFilter

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
_NOW = datetime(2026, 10, 26, 12, 0, 0, tzinfo=timezone.utc)
_USER_ID = uuid.uuid4()
_SESSION_ID = uuid.uuid4()
_ARTWORK_ID = uuid.uuid4()
_SURVIVOR_ID = uuid.uuid4()
_HASH = "ab" * 32
_BEARER = AuthenticatedSession(
    user_id=_USER_ID, session_id=_SESSION_ID, role="listener", remember_device=False
)


def _servable(**overrides: object) -> ServableArtwork:
    fields: dict[str, object] = {
        "survivor_id": _SURVIVOR_ID,
        "internal_state": "available",
        "content_hash": _HASH,
        "is_evicted": False,
        "survivor_is_alias": False,
    }
    fields.update(overrides)
    return ServableArtwork(**fields)  # type: ignore[arg-type]


@dataclass
class _FakeReader:
    artworks: dict[uuid.UUID, ServableArtwork] = field(default_factory=dict)
    calls: list[uuid.UUID] = field(default_factory=list)
    transitions: list[uuid.UUID] = field(default_factory=list)

    async def find(self, artwork_id: uuid.UUID) -> ServableArtwork | None:
        self.calls.append(artwork_id)
        return self.artworks.get(artwork_id)

    async def mark_original_missing(self, artwork_id: uuid.UUID, content_hash: str) -> bool:
        """Imita el `UPDATE ... WHERE state = 'available' AND content_hash = :hash`: sólo la
        primera llamada cambia la fila."""
        for key, artwork in self.artworks.items():
            if (
                artwork.survivor_id == artwork_id
                and artwork.internal_state == "available"
                and artwork.content_hash == content_hash
            ):
                self.artworks[key] = _servable(
                    internal_state="pending", content_hash=None, is_evicted=True
                )
                self.transitions.append(artwork_id)
                return True
        return False


class _FakeDerivatives:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.error: Exception | None = None

    async def render(self, content_hash: str, profile: str) -> bytes:
        self.calls.append((content_hash, profile))
        if self.error is not None:
            raise self.error
        return b"RIFF-fake-webp"


@dataclass
class _FakeLiveness:
    alive: bool = True
    calls: int = 0

    async def require_session_alive(self, claims: MediaTicketClaims):
        self.calls += 1
        return claims if self.alive else MediaTicketRejected(SESSION_NOT_ALIVE)


class _FakeValidator:
    async def validate(self, access_token: str):
        if access_token == "access-token":
            return _BEARER
        return SessionRejected("auth.token_invalid")

    async def touch_last_seen(self, session_id: uuid.UUID) -> None:
        return None


class _FakePermissionStore:
    async def load(self, user_id: uuid.UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=frozenset(), version=1)


@dataclass
class _Harness:
    app: FastAPI
    reader: _FakeReader
    liveness: _FakeLiveness
    derivatives: _FakeDerivatives
    fetch_calls: list[uuid.UUID]


def _harness(
    *,
    artwork: ServableArtwork | None = None,
    session_limiter: RefreshSessionRateLimiter | None = None,
    user_limiter: RefreshSessionRateLimiter | None = None,
    after_fetch: ServableArtwork | None = None,
) -> _Harness:
    reader = _FakeReader(artworks={_ARTWORK_ID: artwork or _servable()})
    derivatives = _FakeDerivatives()
    fetch_calls: list[uuid.UUID] = []

    async def fetch_through(survivor_id: uuid.UUID) -> None:
        fetch_calls.append(survivor_id)
        if after_fetch is not None:
            reader.artworks[_ARTWORK_ID] = after_fetch

    liveness = _FakeLiveness()
    app = FastAPI()
    app.include_router(
        build_media_artwork_router(
            reader,  # type: ignore[arg-type]
            derivatives,  # type: ignore[arg-type]
            fetch_through,
            session_limiter,
            user_limiter,
            clock=lambda: _NOW,
        )
    )
    app.state.artwork_ticket_authorizer = ArtworkTicketAuthorizer(
        keyring_provider=lambda: _KEYRING,
        liveness=liveness,  # type: ignore[arg-type]
        clock=lambda: _NOW,
    )
    app.state.session_validator = _FakeValidator()
    app.state.permission_store = _FakePermissionStore()
    install_error_handlers(app)
    return _Harness(app, reader, liveness, derivatives, fetch_calls)


def _ticket(
    artwork_id: uuid.UUID = _ARTWORK_ID,
    *,
    session_id: uuid.UUID = _SESSION_ID,
    now: datetime = _NOW,
) -> str:
    ticket, _ = mint_artwork_ticket(
        _KEYRING, user_id=_USER_ID, session_id=session_id, artwork_id=str(artwork_id), now=now
    )
    return ticket


async def _get(
    harness: _Harness,
    *,
    artwork_id: str | uuid.UUID = _ARTWORK_ID,
    profile: str = "p2",
    ticket: str | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    params = {"ticket": ticket} if ticket is not None else None
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=harness.app), base_url="http://testserver"
    ) as client:
        return await client.get(
            f"/api/v1/media/artwork/{artwork_id}/{profile}", params=params, headers=headers
        )


# --- Orden: perfil e id antes que el ticket (Aud-C8) ---------------------------


async def test_un_perfil_ajeno_es_404_sin_leer_el_ticket() -> None:
    harness = _harness()

    response = await _get(harness, profile="original", ticket="no-es-un-ticket")

    assert response.status_code == 404
    assert harness.liveness.calls == 0
    assert harness.reader.calls == []


async def test_un_id_mal_formado_es_404_sin_leer_el_ticket() -> None:
    harness = _harness()

    response = await _get(harness, artwork_id="no-es-uuid", ticket="no-es-un-ticket")

    assert response.status_code == 404
    assert harness.reader.calls == []


async def test_un_perfil_valido_con_ticket_malo_si_llega_al_ticket_y_es_401() -> None:
    harness = _harness()

    response = await _get(harness, ticket="no-es-un-ticket")

    assert response.status_code == 401
    assert response.json()["code"] == "media_ticket.invalid_signature"


# --- Sesión viva en cada petición (Aud-C7) -------------------------------------


async def test_un_ticket_vivo_con_la_sesion_cerrada_es_401() -> None:
    harness = _harness()
    harness.liveness.alive = False

    response = await _get(harness, ticket=_ticket())

    assert response.status_code == 401
    assert response.json()["code"] == SESSION_NOT_ALIVE
    assert harness.reader.calls == []


async def test_la_sesion_se_comprueba_en_cada_peticion_con_ticket() -> None:
    harness = _harness()

    await _get(harness, ticket=_ticket())
    await _get(harness, ticket=_ticket())

    assert harness.liveness.calls == 2


# --- Caché: max-age acotado por el ticket, ETag y 304 ---------------------------


async def test_max_age_no_supera_lo_que_le_queda_al_ticket() -> None:
    harness = _harness()
    ticket = _ticket(now=_NOW - ARTWORK_TICKET_TTL + timedelta(hours=1))
    etag = f'"{_HASH}-p2"'

    response = await _get(harness, ticket=ticket, headers={"If-None-Match": etag})

    assert response.status_code == 304
    assert response.headers["cache-control"] == "private, max-age=3600, immutable"


async def test_con_un_ticket_recien_emitido_el_max_age_es_el_del_ticket() -> None:
    harness = _harness()

    response = await _get(
        harness, ticket=_ticket(), headers={"If-None-Match": f'"{_HASH}-p2"'}
    )

    assert response.headers["cache-control"] == "private, max-age=86400, immutable"


async def test_con_bearer_el_max_age_es_86400() -> None:
    harness = _harness()

    response = await _get(
        harness,
        headers={"Authorization": "Bearer access-token", "If-None-Match": f'"{_HASH}-p2"'},
    )

    assert response.status_code == 304
    assert response.headers["cache-control"] == "private, max-age=86400, immutable"


async def test_el_etag_es_hash_mas_perfil_y_if_none_match_da_304() -> None:
    harness = _harness()

    response = await _get(
        harness, profile="p4", ticket=_ticket(), headers={"If-None-Match": f'"{_HASH}-p4"'}
    )

    assert response.status_code == 304
    assert response.headers["etag"] == f'"{_HASH}-p4"'
    assert response.content == b""


async def test_un_etag_de_otro_perfil_no_da_304() -> None:
    harness = _harness()

    response = await _get(
        harness, profile="p4", ticket=_ticket(), headers={"If-None-Match": f'"{_HASH}-p1"'}
    )

    assert response.status_code == 200
    assert harness.derivatives.calls == [(_HASH, "p4")]


# --- Bytes (S7b): derivado, nunca el original -----------------------------------


async def test_available_sirve_el_derivado_webp_con_etag_y_cache() -> None:
    harness = _harness()

    response = await _get(harness, ticket=_ticket())

    assert response.status_code == 200
    assert response.content == b"RIFF-fake-webp"
    assert response.headers["content-type"] == "image/webp"
    assert response.headers["etag"] == f'"{_HASH}-p2"'
    assert response.headers["cache-control"] == "private, max-age=86400, immutable"
    assert harness.derivatives.calls == [(_HASH, "p2")]


async def test_el_304_no_genera_el_derivado() -> None:
    harness = _harness()

    response = await _get(harness, ticket=_ticket(), headers={"If-None-Match": f'"{_HASH}-p2"'})

    assert response.status_code == 304
    assert harness.derivatives.calls == []


async def test_sin_hueco_en_image_cpu_es_404_pending_con_retry_after() -> None:
    harness = _harness()
    harness.derivatives.error = ImageCpuBusyError()

    response = await _get(harness, ticket=_ticket())

    assert response.status_code == 404
    assert response.json()["code"] == "artwork.pending"
    assert response.headers["retry-after"] == "5"


async def test_un_original_ilegible_es_404_pending_y_no_un_500() -> None:
    harness = _harness()
    harness.derivatives.error = DerivativeUnavailableError("sin original")

    response = await _get(harness, ticket=_ticket())

    assert response.status_code == 404
    assert response.headers["retry-after"] == "5"


# --- Autocuración: available sin original en disco (R-M1) ------------------------


async def test_available_sin_original_es_404_pending_y_la_fila_vuelve_a_pending() -> None:
    harness = _harness()
    harness.derivatives.error = OriginalMissingError("sin original")

    response = await _get(harness, ticket=_ticket())

    assert response.status_code == 404
    assert response.json()["code"] == "artwork.pending"
    assert response.headers["retry-after"] == "5"
    assert harness.reader.transitions == [_SURVIVOR_ID]
    assert harness.reader.artworks[_ARTWORK_ID].internal_state == "pending"


async def test_dos_peticiones_simultaneas_sin_original_hacen_una_sola_transicion() -> None:
    harness = _harness()
    harness.derivatives.error = OriginalMissingError("sin original")

    first, second = await asyncio.gather(
        _get(harness, ticket=_ticket()), _get(harness, ticket=_ticket())
    )

    assert first.status_code == second.status_code == 404
    assert harness.reader.transitions == [_SURVIVOR_ID]


async def test_un_original_ilegible_no_devuelve_la_fila_a_pending() -> None:
    harness = _harness()
    harness.derivatives.error = DerivativeUnavailableError("ilegible")

    await _get(harness, ticket=_ticket())

    assert harness.reader.transitions == []


def test_la_transicion_es_condicional_y_la_deja_reclamable_por_el_paso_de_fondo() -> None:
    sql = " ".join(str(_MARK_ORIGINAL_MISSING_SQL).split())

    assert "WHERE id = :artwork_id AND state = 'available' AND content_hash = :content_hash" in sql
    assert "state = 'pending', content_hash = NULL, evicted_at = now()" in sql
    # `last_accessed_at > evicted_at` es lo que el paso 2 exige a una fila desalojada.
    assert "last_accessed_at = now() + interval '1 microsecond'" in sql


# --- Fetch-through (R-M3) -------------------------------------------------------


async def test_pending_dispara_el_fetch_through_de_la_superviviente_y_sirve_si_llega() -> None:
    harness = _harness(
        artwork=_servable(internal_state="pending", content_hash=None), after_fetch=_servable()
    )

    response = await _get(harness, ticket=_ticket())

    assert harness.fetch_calls == [_SURVIVOR_ID]
    assert response.status_code == 200
    assert response.content == b"RIFF-fake-webp"


async def test_si_el_fetch_through_no_llega_a_tiempo_es_404_pending_con_retry_after() -> None:
    harness = _harness(artwork=_servable(internal_state="failed", content_hash=None))

    response = await _get(harness, ticket=_ticket())

    assert harness.fetch_calls == [_SURVIVOR_ID]
    assert response.status_code == 404
    assert response.json()["code"] == "artwork.pending"
    assert response.headers["retry-after"] == "5"
    assert harness.derivatives.calls == []


async def test_available_y_unavailable_no_disparan_fetch_through() -> None:
    available = _harness()
    unavailable = _harness(
        artwork=_servable(internal_state="permanently_unavailable", content_hash=None)
    )

    await _get(available, ticket=_ticket())
    await _get(unavailable, ticket=_ticket())

    assert available.fetch_calls == [] and unavailable.fetch_calls == []


async def test_un_id_desconocido_se_responde_como_pending() -> None:
    harness = _harness()
    unknown = uuid.uuid4()

    response = await _get(harness, artwork_id=unknown, ticket=_ticket(unknown))

    assert response.status_code == 404
    assert response.json()["code"] == "artwork.pending"
    assert response.headers["retry-after"] == "5"


async def test_permanently_unavailable_es_404_unavailable_sin_retry_after() -> None:
    harness = _harness(
        artwork=_servable(internal_state="permanently_unavailable", content_hash=None)
    )

    response = await _get(harness, ticket=_ticket())

    assert response.status_code == 404
    assert response.json()["code"] == "artwork.unavailable"
    assert "retry-after" not in response.headers


async def test_una_fila_desalojada_no_da_304() -> None:
    harness = _harness(artwork=_servable(is_evicted=True))

    response = await _get(
        harness, ticket=_ticket(), headers={"If-None-Match": f'"{_HASH}-p2"'}
    )

    assert response.status_code == 404
    assert response.json()["code"] == "artwork.pending"


async def test_un_content_hash_invalido_no_se_usa_para_el_etag() -> None:
    harness = _harness(artwork=_servable(content_hash="../../etc/passwd"))

    response = await _get(
        harness, ticket=_ticket(), headers={"If-None-Match": '"../../etc/passwd-p2"'}
    )

    assert response.status_code == 404
    assert response.json()["code"] == "artwork.pending"


# --- Alias: un salto, y la superviviente no puede ser alias (L5) ---------------


async def test_se_autoriza_el_id_pedido_y_se_sirve_la_superviviente() -> None:
    harness = _harness()

    response = await _get(
        harness, ticket=_ticket(), headers={"If-None-Match": f'"{_HASH}-p2"'}
    )

    assert response.status_code == 304
    assert harness.reader.calls == [_ARTWORK_ID]  # el lector resuelve el salto, no la ruta


async def test_un_ticket_del_id_superviviente_no_abre_el_alias() -> None:
    harness = _harness()

    response = await _get(harness, ticket=_ticket(_SURVIVOR_ID))

    assert response.status_code == 401
    assert response.json()["code"] == "media_ticket.resource_id_mismatch"


async def test_una_superviviente_que_es_alias_no_se_sirve() -> None:
    harness = _harness(artwork=_servable(survivor_is_alias=True))

    response = await _get(
        harness, ticket=_ticket(), headers={"If-None-Match": f'"{_HASH}-p2"'}
    )

    assert response.status_code == 404
    assert response.json()["code"] == "artwork.pending"


async def test_el_lector_sigue_un_solo_salto_de_alias_en_la_consulta() -> None:
    from melora.media import artwork_servable

    sql = str(artwork_servable._SELECT_SERVABLE_SQL)
    assert "COALESCE(a.merged_into_id, a.id)" in sql
    assert "s.merged_into_id IS NOT NULL AS survivor_is_alias" in sql
    assert ServableArtworkReader is not None


# --- Límites por sesión y por usuario (L2) --------------------------------------


async def test_el_limite_por_sesion_da_429_con_retry_after() -> None:
    harness = _harness(
        session_limiter=RefreshSessionRateLimiter(limit_per_minute=2),
        user_limiter=RefreshSessionRateLimiter(limit_per_minute=1000),
    )

    statuses = [(await _get(harness, ticket=_ticket())).status_code for _ in range(3)]
    third = await _get(harness, ticket=_ticket())

    assert statuses == [200, 200, 429]
    assert third.json()["code"] == "rate_limited"
    assert int(third.headers["retry-after"]) >= 1


async def test_el_limite_por_usuario_suma_todas_sus_sesiones() -> None:
    harness = _harness(
        session_limiter=RefreshSessionRateLimiter(limit_per_minute=1000),
        user_limiter=RefreshSessionRateLimiter(limit_per_minute=3),
    )

    statuses = [
        (await _get(harness, ticket=_ticket(session_id=uuid.uuid4()))).status_code
        for _ in range(4)
    ]

    assert statuses == [200, 200, 200, 429]


async def test_el_limite_de_una_sesion_no_afecta_a_otro_usuario() -> None:
    limiter = RefreshSessionRateLimiter(limit_per_minute=1)
    harness = _harness(
        session_limiter=limiter, user_limiter=RefreshSessionRateLimiter(limit_per_minute=1000)
    )
    await _get(harness, ticket=_ticket())

    other_session = await _get(harness, ticket=_ticket(session_id=uuid.uuid4()))

    assert other_session.status_code == 200


# --- Handshake y registro -------------------------------------------------------


async def test_el_handshake_publica_la_escalera_de_perfiles() -> None:
    app = FastAPI()
    app.include_router(
        build_server_router(HandshakeSettings(minimum_client_version="0.1.0", server_name=None))
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        body = (await client.get("/api/v1/server")).json()

    assert body["artwork_profiles"] == [
        {"name": "p1", "max_px": 192},
        {"name": "p2", "max_px": 320},
        {"name": "p3", "max_px": 480},
        {"name": "p4", "max_px": 720},
        {"name": "p5", "max_px": 1200},
    ]


def test_el_ticket_de_la_ruta_de_caratula_se_tapa_en_el_log_de_acceso() -> None:
    ticket = "eyJhbGciOiJub25lIn0.c2VjcmV0bw"
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", f"/api/v1/media/artwork/{_ARTWORK_ID}/p2?ticket={ticket}", "1.1", 200),
        None,
    )

    MediaTicketRedactionFilter().filter(record)

    assert ticket not in record.getMessage()
    assert "?<redactado>" in record.getMessage()
