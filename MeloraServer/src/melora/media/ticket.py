"""MediaTicket con `res=audio`: emitir y verificar (ADR-0006 §9, ADR-0008 §5).

Domain puro (ADR-0010 §1.4): nada de FastAPI/Starlette/Pydantic aquí, y nada
de base de datos. Que el `sid` siga vivo se comprueba aparte
(`media/session_liveness.py`), porque eso sí necesita la base.

Formato: `base64url(payload) + "." + base64url(HMAC-SHA256(k_media, payload))`,
con el payload en JSON compacto. El HMAC se calcula sobre los **bytes del
payload**, no sobre su base64: quien verifica comprueba la firma antes de
interpretar nada.

La firma cubre `res`, `rid` y `prf` porque están dentro del payload. **No**
cubre nada de `Range` (ADR-0006 §9.6): es lo que permite el seek y los
reintentos parciales sin romper la autorización. Esta función no acepta
cabeceras de rango y no debe aceptarlas.

Para el cliente el ticket es un valor opaco. Nada aquí lo escribe en un log,
ni la firma, ni la subclave (ADR-0006 §10).

Verificación con la clave **activa** del llavero: un ticket firmado con una
versión anterior de la clave maestra se rechaza como firma inválida. Con TTL
de 6 h el coste de una rotación es que el cliente pida otra referencia
(ADR-0008 §5, política ante `401`); no se acepta una clave retirada.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Union
from uuid import UUID

from melora.platform.keyring import Keyring, KeyPurpose

#: Versión del formato del payload. Un ticket firmado con otra versión se
#: rechaza aunque la firma sea válida: no se interpreta lo que no se conoce.
TICKET_VERSION = 1

#: 6 h (ADR-0006 §9.3): una pista larga, con pausas y reintentos de `Range`,
#: no puede quedarse sin autorización a mitad. `artwork` y `mosaic` (24 h)
#: tienen su propia pieza; aquí solo se emite `audio`.
AUDIO_TICKET_TTL = timedelta(hours=6)

#: 24 h (ADR-0006 §9): una carátula se cachea en el cliente y no tiene pausas.
ARTWORK_TICKET_TTL = timedelta(hours=24)

#: Valor de `prf` de los tickets de carátula (M27 §1.8, DA-1). Solo lo trata
#: como comodín la rama de `ARTWORK` de `verify_media_ticket`.
ARTWORK_PROFILE = "*"

_NONCE_ENTROPY_BYTES = 12


class MediaResource(StrEnum):
    """Los `res` que define el formato. Hoy solo se emite `AUDIO`.

    Los otros dos existen para que un ticket de artwork bien firmado
    presentado en la ruta de audio se rechace como `RESOURCE_KIND_MISMATCH`
    y no como basura.
    """

    AUDIO = "audio"
    ARTWORK = "artwork"
    MOSAIC = "mosaic"


# Motivos de rechazo. Códigos propios y estables: la capa HTTP decide cómo
# traducirlos, pero los registros y las pruebas distinguen cada uno.
INVALID_SIGNATURE = "media_ticket.invalid_signature"
EXPIRED = "media_ticket.expired"
RESOURCE_KIND_MISMATCH = "media_ticket.resource_kind_mismatch"
RESOURCE_ID_MISMATCH = "media_ticket.resource_id_mismatch"
PROFILE_MISMATCH = "media_ticket.profile_mismatch"
SESSION_NOT_ALIVE = "media_ticket.session_not_alive"
UNKNOWN_VERSION = "media_ticket.unknown_version"


@dataclass(frozen=True, slots=True)
class MediaTicketClaims:
    """Lo que afirma un ticket cuya firma y alcance ya se comprobaron."""

    user_id: UUID
    session_id: UUID
    resource: MediaResource
    resource_id: str
    profile: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class MediaTicketRejected:
    """Un ticket que no autoriza lo pedido. Solo lleva el motivo, nunca el ticket."""

    code: str


MediaTicketVerification = Union[MediaTicketClaims, MediaTicketRejected]


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes | None:
    """Decodifica base64url sin relleno. `None` si no es base64url canónico.

    Estricto: `urlsafe_b64decode` ignora en silencio caracteres fuera del
    alfabeto, y un ticket con basura intercalada no debe darse por el mismo
    ticket que la firma cubrió. Re-codificar y comparar lo cierra.
    """
    try:
        raw = text.encode("ascii")
        decoded = base64.urlsafe_b64decode(raw + b"=" * (-len(raw) % 4))
    except (UnicodeEncodeError, binascii.Error, ValueError):
        return None
    if _b64url_encode(decoded) != text:
        return None
    return decoded


def _sign(keyring: Keyring, payload: bytes) -> bytes:
    key = keyring.derive(KeyPurpose.MEDIA)
    return hmac.new(key, payload, hashlib.sha256).digest()


def mint_audio_ticket(
    keyring: Keyring,
    *,
    user_id: UUID,
    session_id: UUID,
    asset_id: str,
    profile: str,
    now: datetime,
) -> tuple[str, datetime]:
    """Emite un ticket de audio para un asset y un usuario. Devuelve `(ticket, exp)`.

    `profile` es el perfil de reproducción que el ticket autoriza; la firma lo
    cubre, así que un ticket de un perfil no sirve para otro. `exp` se
    redondea a segundos, que es lo que viaja en el payload.
    """
    if profile == ARTWORK_PROFILE:
        # `"*"` es la marca de los tickets de carátula; un ticket de audio con
        # ella sería uno que sirve para cualquier perfil.
        raise ValueError("Un ticket de audio no puede llevar el perfil reservado de carátula.")
    return _mint(
        keyring,
        user_id=user_id,
        session_id=session_id,
        resource=MediaResource.AUDIO,
        resource_id=asset_id,
        profile=profile,
        ttl=AUDIO_TICKET_TTL,
        now=now,
    )


def mint_artwork_ticket(
    keyring: Keyring,
    *,
    user_id: UUID,
    session_id: UUID,
    artwork_id: str,
    now: datetime,
) -> tuple[str, datetime]:
    """Emite un ticket de carátula. No recibe perfil: vale para todos (`prf="*"`)."""
    return _mint(
        keyring,
        user_id=user_id,
        session_id=session_id,
        resource=MediaResource.ARTWORK,
        resource_id=artwork_id,
        profile=ARTWORK_PROFILE,
        ttl=ARTWORK_TICKET_TTL,
        now=now,
    )


def _mint(
    keyring: Keyring,
    *,
    user_id: UUID,
    session_id: UUID,
    resource: MediaResource,
    resource_id: str,
    profile: str,
    ttl: timedelta,
    now: datetime,
) -> tuple[str, datetime]:
    expires_at = datetime.fromtimestamp(int((now + ttl).timestamp()), tz=timezone.utc)
    payload = json.dumps(
        {
            "v": TICKET_VERSION,
            "sub": str(user_id),
            "sid": str(session_id),
            "res": resource.value,
            "rid": resource_id,
            "prf": profile,
            "exp": int(expires_at.timestamp()),
            "nonce": secrets.token_urlsafe(_NONCE_ENTROPY_BYTES),
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    ticket = f"{_b64url_encode(payload)}.{_b64url_encode(_sign(keyring, payload))}"
    return ticket, expires_at


def verify_media_ticket(
    keyring: Keyring,
    ticket: str,
    *,
    expected_resource: MediaResource,
    expected_resource_id: str,
    expected_profile: str,
    now: datetime,
) -> MediaTicketVerification:
    """Comprueba firma, versión, caducidad y alcance, en ese orden.

    El orden importa: nada del payload se interpreta antes de que la firma
    cuadre, y la caducidad se mira antes del alcance para que un ticket viejo
    siempre diga `EXPIRED` (el cliente refresca la referencia) y no
    `*_MISMATCH` (que apunta a un cliente confundido).

    No comprueba que la sesión siga viva: eso es
    `MediaSessionLiveness.require_alive`.
    """
    payload_text, separator, signature_text = ticket.partition(".")
    if not separator:
        return MediaTicketRejected(INVALID_SIGNATURE)
    payload = _b64url_decode(payload_text)
    presented_signature = _b64url_decode(signature_text)
    if payload is None or presented_signature is None:
        return MediaTicketRejected(INVALID_SIGNATURE)
    if not hmac.compare_digest(presented_signature, _sign(keyring, payload)):
        return MediaTicketRejected(INVALID_SIGNATURE)

    fields = _parse_signed_payload(payload)
    # La firma es nuestra; si aun así el contenido no tiene esta forma, solo
    # puede ser un formato que este código no conoce.
    if fields is None or fields.get("v") != TICKET_VERSION:
        return MediaTicketRejected(UNKNOWN_VERSION)
    claims = _claims_from_fields(fields)
    if claims is None:
        return MediaTicketRejected(UNKNOWN_VERSION)

    if now >= claims.expires_at:
        return MediaTicketRejected(EXPIRED)
    if claims.resource != expected_resource:
        return MediaTicketRejected(RESOURCE_KIND_MISMATCH)
    if not _equal_text(claims.resource_id, expected_resource_id):
        return MediaTicketRejected(RESOURCE_ID_MISMATCH)
    if expected_resource == MediaResource.ARTWORK:
        # Única rama que conoce `"*"`. Se decide por el recurso de la **ruta**,
        # nunca por `claims.resource`, `expected_profile` ni la query: una
        # carátula sirve en todos los perfiles, pero su ticket debe llevar la
        # marca exacta (no vale un ticket con otro perfil).
        if claims.profile != ARTWORK_PROFILE:
            return MediaTicketRejected(PROFILE_MISMATCH)
        return claims
    if not _equal_text(claims.profile, expected_profile):
        return MediaTicketRejected(PROFILE_MISMATCH)
    return claims


def _equal_text(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def _parse_signed_payload(payload: bytes) -> dict[str, object] | None:
    try:
        parsed = json.loads(payload)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _claims_from_fields(fields: dict[str, object]) -> MediaTicketClaims | None:
    """Convierte el payload firmado en `MediaTicketClaims`; `None` si le falta algo."""
    sub, sid, res, rid, prf, exp = (
        fields.get(name) for name in ("sub", "sid", "res", "rid", "prf", "exp")
    )
    if not (
        isinstance(sub, str)
        and isinstance(sid, str)
        and isinstance(res, str)
        and isinstance(rid, str)
        and isinstance(prf, str)
    ):
        return None
    if not isinstance(exp, int) or isinstance(exp, bool):
        return None
    try:
        return MediaTicketClaims(
            user_id=UUID(sub),
            session_id=UUID(sid),
            resource=MediaResource(res),
            resource_id=rid,
            profile=prf,
            expires_at=datetime.fromtimestamp(exp, tz=timezone.utc),
        )
    except (ValueError, OverflowError, OSError):
        return None
