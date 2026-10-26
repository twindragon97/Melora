"""`POST /api/v1/media/tickets` (M17 P2), sin base real.

`PlayableAssets` se sustituye por un doble; el llavero es uno de verdad, para
verificar el ticket devuelto con `verify_media_ticket` y no con una copia de su
formato. La integración contra PostgreSQL es otra pieza.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

from melora.identity.permission_store import EffectivePermissions
from melora.identity.permissions import Permission
from melora.identity.session_validation import AuthenticatedSession
from melora.interfaces.http.authentication import require_session
from melora.interfaces.http.error_handlers import install_error_handlers
from melora.interfaces.http.routes.media_tickets import (
    MAX_REFERENCES_PER_REQUEST,
    build_media_tickets_router,
)
from melora.media.artwork_states import ArtworkWireStatus, wire_status
from melora.media.ticket import MediaResource, MediaTicketClaims, verify_media_ticket
from melora.platform.errors import DatabaseUnavailableError, KeyringUnavailableError
from melora.platform.keyring import Keyring

_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
_NOW = datetime(2026, 10, 12, 12, 0, 0, tzinfo=timezone.utc)
_USER_ID = uuid.uuid4()
_SESSION = AuthenticatedSession(
    user_id=_USER_ID, session_id=uuid.uuid4(), role="listener", remember_device=False
)
_ASSET_A = uuid.uuid4()
_ASSET_B = uuid.uuid4()


class _FakePermissionStore:
    def __init__(self, permissions: frozenset[Permission]) -> None:
        self._permissions = permissions

    async def load(self, user_id: UUID, role: object) -> EffectivePermissions:
        return EffectivePermissions(permissions=self._permissions, version=1)


@dataclass
class _FakePlayableAssets:
    playable: frozenset[UUID] = frozenset()
    failure: Exception | None = None
    calls: list[list[UUID]] = field(default_factory=list)

    async def filter_playable(self, asset_ids: list[UUID]) -> frozenset[UUID]:
        self.calls.append(list(asset_ids))
        if self.failure is not None:
            raise self.failure
        return self.playable & set(asset_ids)


@dataclass
class _FakeArtworkStates:
    known: dict[UUID, ArtworkWireStatus] = field(default_factory=dict)
    calls: list[list[UUID]] = field(default_factory=list)

    async def resolve(self, artwork_ids: list[UUID]) -> dict[UUID, ArtworkWireStatus]:
        self.calls.append(list(artwork_ids))
        return {i: self.known[i] for i in artwork_ids if i in self.known}


def _app(
    assets: _FakePlayableAssets,
    *,
    artworks: _FakeArtworkStates | None = None,
    permissions: frozenset[Permission] = frozenset({Permission.PLAYBACK_USE}),
    keyring_provider=lambda: _KEYRING,
    interest=None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(
        build_media_tickets_router(  # type: ignore[arg-type]
            assets,
            artworks or _FakeArtworkStates(),
            keyring_provider,
            clock=lambda: _NOW,
            interest=interest,
        )
    )
    app.state.permission_store = _FakePermissionStore(permissions)
    app.dependency_overrides[require_session] = lambda: _SESSION
    install_error_handlers(app)
    return app


async def _post(app: FastAPI, body: object) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        return await client.post("/api/v1/media/tickets", json=body)


def _item(asset_id: UUID, profile: str = "original") -> dict[str, str]:
    return {"kind": "audio", "asset_id": str(asset_id), "profile": profile}


async def test_emite_un_ticket_por_referencia_ligado_al_usuario_y_la_sesion() -> None:
    assets = _FakePlayableAssets(playable=frozenset({_ASSET_A, _ASSET_B}))

    response = await _post(
        _app(assets), {"items": [_item(_ASSET_A), _item(_ASSET_B, "high")]}
    )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    tickets = response.json()["tickets"]
    assert [(t["asset_id"], t["profile"]) for t in tickets] == [
        (str(_ASSET_A), "original"),
        (str(_ASSET_B), "high"),
    ]
    for entry in tickets:
        claims = verify_media_ticket(
            _KEYRING,
            entry["ticket"],
            expected_resource=MediaResource.AUDIO,
            expected_resource_id=entry["asset_id"],
            expected_profile=entry["profile"],
            now=_NOW,
        )
        assert isinstance(claims, MediaTicketClaims)
        assert claims.user_id == _USER_ID
        assert claims.session_id == _SESSION.session_id


async def test_un_ticket_no_sirve_para_otro_asset() -> None:
    assets = _FakePlayableAssets(playable=frozenset({_ASSET_A}))
    response = await _post(_app(assets), {"items": [_item(_ASSET_A)]})

    ticket = response.json()["tickets"][0]["ticket"]
    outcome = verify_media_ticket(
        _KEYRING,
        ticket,
        expected_resource=MediaResource.AUDIO,
        expected_resource_id=str(_ASSET_B),
        expected_profile="original",
        now=_NOW,
    )

    assert not isinstance(outcome, MediaTicketClaims)


async def test_el_cuerpo_no_puede_pedir_un_ticket_para_otro_usuario() -> None:
    assets = _FakePlayableAssets(playable=frozenset({_ASSET_A}))

    response = await _post(
        _app(assets), {"items": [_item(_ASSET_A)], "user_id": str(uuid.uuid4())}
    )

    assert response.status_code == 422
    assert assets.calls == []


async def test_el_asset_no_reproducible_va_en_unavailable_sin_ticket() -> None:
    assets = _FakePlayableAssets(playable=frozenset({_ASSET_A}))

    response = await _post(_app(assets), {"items": [_item(_ASSET_A), _item(_ASSET_B)]})

    body = response.json()
    assert [t["asset_id"] for t in body["tickets"]] == [str(_ASSET_A)]
    assert body["unavailable"] == [_item(_ASSET_B)]


async def test_sin_playback_use_responde_403_y_no_consulta_ni_firma() -> None:
    assets = _FakePlayableAssets(playable=frozenset({_ASSET_A}))

    response = await _post(
        _app(assets, permissions=frozenset()), {"items": [_item(_ASSET_A)]}
    )

    assert response.status_code == 403
    assert assets.calls == []
    assert "ticket" not in response.text


async def test_la_url_usa_la_grafia_de_adr_0008_con_prefijo_y_parametro_ticket() -> None:
    assets = _FakePlayableAssets(playable=frozenset({_ASSET_A}))

    entry = (await _post(_app(assets), {"items": [_item(_ASSET_A, "high")]})).json()[
        "tickets"
    ][0]

    url = urlsplit(entry["url"])
    assert url.path == f"/api/v1/media/audio/{_ASSET_A}"
    assert parse_qs(url.query) == {"prf": ["high"], "ticket": [entry["ticket"]]}


async def test_la_caducidad_viaja_en_rfc3339_utc() -> None:
    assets = _FakePlayableAssets(playable=frozenset({_ASSET_A}))

    entry = (await _post(_app(assets), {"items": [_item(_ASSET_A)]})).json()["tickets"][0]

    assert entry["expires_at"] == "2026-10-12T18:00:00Z"


async def test_los_pares_repetidos_se_firman_una_sola_vez() -> None:
    assets = _FakePlayableAssets(playable=frozenset({_ASSET_A}))

    response = await _post(_app(assets), {"items": [_item(_ASSET_A), _item(_ASSET_A)]})

    assert len(response.json()["tickets"]) == 1
    assert assets.calls == [[_ASSET_A]]


@pytest.mark.parametrize(
    "body",
    [
        {"items": []},
        {"items": [_item(_ASSET_A, "compat_aac")]},
        {"items": [{"kind": "artwork", "asset_id": str(_ASSET_A)}]},
        {"items": [{"kind": "audio", "asset_id": "no-es-un-uuid"}]},
        {"items": [_item(uuid.uuid4()) for _ in range(MAX_REFERENCES_PER_REQUEST + 1)]},
    ],
)
async def test_cuerpos_invalidos_responden_422(body: object) -> None:
    assets = _FakePlayableAssets(playable=frozenset({_ASSET_A}))

    response = await _post(_app(assets), body)

    assert response.status_code == 422
    assert assets.calls == []


async def test_base_caida_responde_503_con_retry_after() -> None:
    assets = _FakePlayableAssets(failure=DatabaseUnavailableError("sin base"))

    response = await _post(_app(assets), {"items": [_item(_ASSET_A)]})

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"


async def test_llavero_no_disponible_responde_503_sin_emitir() -> None:
    def broken() -> Keyring:
        raise KeyringUnavailableError("/ruta/secreta/clave")

    assets = _FakePlayableAssets(playable=frozenset({_ASSET_A}))

    response = await _post(_app(assets, keyring_provider=broken), {"items": [_item(_ASSET_A)]})

    assert response.status_code == 503
    assert "secreta" not in response.text


async def test_el_ticket_nunca_se_registra_en_un_log(caplog: pytest.LogCaptureFixture) -> None:
    assets = _FakePlayableAssets(playable=frozenset({_ASSET_A}))
    with caplog.at_level(logging.DEBUG):
        response = await _post(_app(assets), {"items": [_item(_ASSET_A)]})

    ticket = response.json()["tickets"][0]["ticket"]
    assert ticket not in caplog.text


# --- Carátulas (M27 S6b) --------------------------------------------------

_ART_A = uuid.uuid4()
_ART_B = uuid.uuid4()
_ART_UNKNOWN = uuid.uuid4()
_ART_ALIAS = uuid.uuid4()


def _art_body(ids: list[UUID]) -> dict[str, object]:
    return {"items": [{"kind": "artwork", "artwork_ids": [str(i) for i in ids]}]}


def _artworks() -> _FakeArtworkStates:
    return _FakeArtworkStates(
        known={
            _ART_A: ArtworkWireStatus(state="available", blurhash="LEHV6nWB2yk8"),
            _ART_B: ArtworkWireStatus(state="unavailable", blurhash=None),
            # El almacén ya devuelve el alias resuelto al estado de su superviviente.
            _ART_ALIAS: ArtworkWireStatus(state="available", blurhash="SURV"),
        }
    )


async def test_caratulas_un_elemento_por_id_con_url_plantilla_y_ticket_valido() -> None:
    response = await _post(
        _app(_FakePlayableAssets(), artworks=_artworks()), _art_body([_ART_A])
    )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    [element] = response.json()["artworks"]
    assert set(element) == {"artwork_id", "state", "blurhash", "url", "expires_at"}
    assert element["artwork_id"] == str(_ART_A)
    assert (element["state"], element["blurhash"]) == ("available", "LEHV6nWB2yk8")
    assert element["expires_at"] == "2026-10-13T12:00:00Z"
    assert element["url"].startswith(f"/api/v1/media/artwork/{_ART_A}/{{profile}}?ticket=")
    ticket = parse_qs(urlsplit(element["url"]).query)["ticket"][0]
    claims = verify_media_ticket(
        _KEYRING,
        ticket,
        expected_resource=MediaResource.ARTWORK,
        expected_resource_id=str(_ART_A),
        expected_profile="thumb",
        now=_NOW,
    )
    assert isinstance(claims, MediaTicketClaims)
    assert (claims.user_id, claims.session_id) == (_USER_ID, _SESSION.session_id)


async def test_caratulas_conserva_el_orden_y_quita_duplicados() -> None:
    artworks = _artworks()
    response = await _post(
        _app(_FakePlayableAssets(), artworks=artworks),
        _art_body([_ART_B, _ART_A, _ART_B, _ART_UNKNOWN, _ART_A]),
    )

    assert [e["artwork_id"] for e in response.json()["artworks"]] == [
        str(_ART_B),
        str(_ART_A),
        str(_ART_UNKNOWN),
    ]
    assert artworks.calls == [[_ART_B, _ART_A, _ART_UNKNOWN]]


async def test_caratulas_id_desconocido_es_pending_sin_blurhash_y_con_url_firmada() -> None:
    response = await _post(
        _app(_FakePlayableAssets(), artworks=_artworks()), _art_body([_ART_UNKNOWN])
    )

    [element] = response.json()["artworks"]
    assert (element["state"], element["blurhash"]) == ("pending", None)
    assert "ticket=" in element["url"]
    assert element["expires_at"] is not None


async def test_caratulas_un_id_con_alias_trae_el_estado_de_su_superviviente() -> None:
    response = await _post(
        _app(_FakePlayableAssets(), artworks=_artworks()), _art_body([_ART_ALIAS])
    )

    [element] = response.json()["artworks"]
    assert element["artwork_id"] == str(_ART_ALIAS)
    assert (element["state"], element["blurhash"]) == ("available", "SURV")


async def test_caratulas_unavailable_no_lleva_url_ni_ticket() -> None:
    response = await _post(
        _app(_FakePlayableAssets(), artworks=_artworks()), _art_body([_ART_B])
    )

    [element] = response.json()["artworks"]
    assert (element["state"], element["url"], element["expires_at"]) == (
        "unavailable",
        None,
        None,
    )


@pytest.mark.parametrize(
    ("internal_state", "is_evicted", "expected"),
    [
        ("available", False, "available"),
        ("available", True, "pending"),
        ("pending", False, "pending"),
        ("failed", False, "pending"),
        ("missing", False, "pending"),
        ("permanently_unavailable", False, "unavailable"),
    ],
)
def test_tabla_de_estados_de_la_red(internal_state: str, is_evicted: bool, expected: str) -> None:
    assert wire_status(internal_state, is_evicted=is_evicted, blurhash=None).state == expected


async def test_caratulas_no_exigen_playback_use() -> None:
    response = await _post(
        _app(_FakePlayableAssets(), artworks=_artworks(), permissions=frozenset()),
        _art_body([_ART_A]),
    )
    assert response.status_code == 200


async def test_audio_sigue_exigiendo_playback_use() -> None:
    response = await _post(
        _app(_FakePlayableAssets(playable=frozenset({_ASSET_A})), permissions=frozenset()),
        {"items": [_item(_ASSET_A)]},
    )
    assert response.status_code == 403


@pytest.mark.parametrize(
    "body",
    [
        {"items": [_item(_ASSET_A), {"kind": "artwork", "artwork_ids": [str(_ART_A)]}]},
        {"items": [{"kind": "artwork", "artwork_ids": [str(_ART_A)]}, _item(_ASSET_A)]},
        {
            "items": [
                {"kind": "artwork", "artwork_ids": [str(_ART_A)]},
                {"kind": "artwork", "artwork_ids": [str(_ART_B)]},
            ]
        },
        {"items": [{"kind": "artwork", "artwork_ids": []}]},
        {"items": [{"kind": "artwork", "artwork_ids": [str(_ART_A)], "extra": 1}]},
        {"items": [{"kind": "artwork", "artwork_ids": ["no-es-uuid"]}]},
    ],
)
async def test_caratulas_peticiones_mal_formadas_dan_422(body: object) -> None:
    response = await _post(_app(_FakePlayableAssets(), artworks=_artworks()), body)
    assert response.status_code == 422


async def test_caratulas_tope_de_ids() -> None:
    app = _app(_FakePlayableAssets(), artworks=_artworks())
    at_cap = [uuid.uuid4() for _ in range(200)]

    assert (await _post(app, _art_body(at_cap))).status_code == 200
    assert (await _post(app, _art_body([*at_cap, uuid.uuid4()]))).status_code == 422


async def test_audio_sin_cambios_responde_la_misma_forma() -> None:
    response = await _post(
        _app(_FakePlayableAssets(playable=frozenset({_ASSET_A}))), {"items": [_item(_ASSET_A)]}
    )

    assert response.status_code == 200
    assert set(response.json()) == {"tickets", "unavailable"}
