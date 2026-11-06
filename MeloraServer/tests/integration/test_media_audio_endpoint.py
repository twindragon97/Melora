"""`GET /api/v1/media/audio/{asset_id}` de extremo a extremo (M17 P4).

Une las piezas que las pruebas unitarias prueban por separado: la cuenta real y
su login, `POST /api/v1/media/tickets` (el camino real del cliente), el lector
de `audio_asset`, la comprobación de la sesión contra la tabla `session` y un
fichero de verdad en disco bajo una raíz de medios temporal.

Los bytes del fichero no se repiten (cada posición vale `i % 251`), de modo que
una prueba que afirma **qué** bytes devuelve un rango no puede pasar por
casualidad con un rango desplazado.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.media.ticket import (
    RESOURCE_ID_MISMATCH,
    SESSION_NOT_ALIVE,
    mint_audio_ticket,
)
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from tests.integration.seed_playback import (
    enlazar,
    insertar_asset,
    insertar_pista,
    motor_propietario,
    vaciar_catalogo,
)
from tests.support.subject_digest import TEST_KEYRING
from tests.integration.test_catalog_routes import (
    _insert_album,
    _insert_artist,
    _link_album_track,
    _link_track_artist,
)

_LOGIN_PATH = "/api/v1/auth/login"
_LOGOUT_PATH = "/api/v1/auth/logout"
_TICKETS_PATH = "/api/v1/media/tickets"
_PASSWORD = "correcaminos-azul-42"
_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
_TAMANO = 5000
_BYTES = bytes(i % 251 for i in range(_TAMANO))


@pytest.fixture(autouse=True)
async def _base_migrada(test_db_env: Settings):
    await apply_migrations()
    await vaciar_catalogo(test_db_env)
    yield
    await vaciar_catalogo(test_db_env)


@pytest.fixture
async def cliente(test_db_env: Settings, tmp_path: Path):
    app = create_app(settings=test_db_env, keyring=_KEYRING, media_root=tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        yield client
    await app.state.login_service.aclose()


async def _cuenta_y_sesion(
    cliente: httpx.AsyncClient, settings: Settings
) -> tuple[dict[str, str], uuid.UUID, uuid.UUID]:
    """Crea una cuenta, entra y devuelve `(cabecera, user_id, session_id)`."""
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    await create_user(
        settings,
        NewUser(
            username=nombre,
            email=f"{nombre}@example.test",
            password=_PASSWORD,
            role=Role.LISTENER,
        ),
        TEST_KEYRING,
    )
    respuesta = await cliente.post(
        _LOGIN_PATH, json={"username": nombre, "password": _PASSWORD, "remember_device": False}
    )
    assert respuesta.status_code == 200, respuesta.json().get("code")
    owner = motor_propietario(settings)
    try:
        async with owner.connect() as connection:
            fila = (
                await connection.execute(
                    text(
                        "SELECT s.user_id, s.id FROM session s "
                        "JOIN app_user u ON u.id = s.user_id WHERE u.username = :nombre"
                    ),
                    {"nombre": nombre},
                )
            ).one()
    finally:
        await owner.dispose()
    cabecera = {"Authorization": f"Bearer {respuesta.json()['access_token']}"}
    return cabecera, fila[0], fila[1]


async def _sembrar_audio(
    settings: Settings,
    media_root: Path,
    *,
    escribir_fichero: bool = True,
    state: str = "available",
    storage_ref: str | None = None,
    byte_size: int = _TAMANO,
) -> uuid.UUID:
    """Un asset con su fichero real en `media_root`; devuelve el id del asset."""
    sha256 = hashlib.sha256(_BYTES + uuid.uuid4().bytes).hexdigest()
    ref = storage_ref or f"audio/{sha256[0:2]}/{sha256[2:4]}/{sha256}.mp3"
    if escribir_fichero:
        destino = media_root / ref
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(_BYTES)
    owner = motor_propietario(settings)
    try:
        async with owner.connect() as connection:
            async with connection.begin():
                return await insertar_asset(
                    connection,
                    state=state,
                    storage_ref=ref,
                    byte_size=byte_size,
                    container="mp3",
                    content_sha256=sha256,
                )
    finally:
        await owner.dispose()


async def _pedir_ticket(
    cliente: httpx.AsyncClient, cabecera: dict[str, str], asset_id: uuid.UUID
) -> str:
    """Pide el ticket por la API y devuelve la URL relativa lista para usar."""
    respuesta = await cliente.post(
        _TICKETS_PATH,
        json={"items": [{"kind": "audio", "asset_id": str(asset_id)}]},
        headers=cabecera,
    )
    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["unavailable"] == []
    return cuerpo["tickets"][0]["url"]


# --- Rango real y seek con el mismo ticket ----------------------------------


async def test_un_range_real_devuelve_exactamente_esos_bytes(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    cabecera, _, _ = await _cuenta_y_sesion(cliente, test_db_env)
    asset_id = await _sembrar_audio(test_db_env, tmp_path)
    url = await _pedir_ticket(cliente, cabecera, asset_id)

    respuesta = await cliente.get(url, headers={"Range": "bytes=100-199"})

    assert respuesta.status_code == 206
    assert respuesta.content == _BYTES[100:200]
    assert respuesta.headers["content-range"] == f"bytes 100-199/{_TAMANO}"
    assert respuesta.headers["content-length"] == "100"
    assert respuesta.headers["content-type"] == "audio/mpeg"
    assert respuesta.headers["accept-ranges"] == "bytes"
    assert respuesta.headers["cache-control"].startswith("private")


async def test_el_seek_con_el_mismo_ticket_devuelve_los_bytes_del_nuevo_rango(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    cabecera, _, _ = await _cuenta_y_sesion(cliente, test_db_env)
    asset_id = await _sembrar_audio(test_db_env, tmp_path)
    url = await _pedir_ticket(cliente, cabecera, asset_id)

    # La firma no cubre el rango (ADR-0006 §9.6): cuatro rangos distintos, un
    # mismo ticket, hacia delante, hacia atrás, con sufijo y abierto.
    pedidos = {
        "bytes=0-9": _BYTES[0:10],
        "bytes=4000-4099": _BYTES[4000:4100],
        "bytes=50-59": _BYTES[50:60],
        "bytes=-25": _BYTES[-25:],
        "bytes=4990-": _BYTES[4990:],
    }
    for rango, esperado in pedidos.items():
        respuesta = await cliente.get(url, headers={"Range": rango})
        assert respuesta.status_code == 206, rango
        assert respuesta.content == esperado, rango


async def test_sin_range_devuelve_el_fichero_entero_y_head_no_lleva_cuerpo(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    cabecera, _, _ = await _cuenta_y_sesion(cliente, test_db_env)
    asset_id = await _sembrar_audio(test_db_env, tmp_path)
    url = await _pedir_ticket(cliente, cabecera, asset_id)

    completa = await cliente.get(url)
    cabeceras = await cliente.head(url)

    assert completa.status_code == 200
    assert completa.content == _BYTES
    assert completa.headers["content-length"] == str(_TAMANO)
    assert cabeceras.status_code == 200
    assert cabeceras.content == b""
    assert cabeceras.headers["content-length"] == str(_TAMANO)
    assert cabeceras.headers["etag"] == completa.headers["etag"]


async def test_un_rango_fuera_del_fichero_da_416_con_el_tamano_real(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    cabecera, _, _ = await _cuenta_y_sesion(cliente, test_db_env)
    asset_id = await _sembrar_audio(test_db_env, tmp_path)
    url = await _pedir_ticket(cliente, cabecera, asset_id)

    respuesta = await cliente.get(url, headers={"Range": f"bytes={_TAMANO}-"})

    assert respuesta.status_code == 416
    assert respuesta.headers["content-range"] == f"bytes */{_TAMANO}"


async def test_if_none_match_con_el_etag_recibido_da_304_sin_cuerpo(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    cabecera, _, _ = await _cuenta_y_sesion(cliente, test_db_env)
    asset_id = await _sembrar_audio(test_db_env, tmp_path)
    url = await _pedir_ticket(cliente, cabecera, asset_id)
    etag = (await cliente.head(url)).headers["etag"]

    respuesta = await cliente.get(url, headers={"If-None-Match": etag})

    assert respuesta.status_code == 304
    assert respuesta.content == b""


# --- Qué ticket sirve para qué ----------------------------------------------


async def test_un_ticket_de_otro_asset_no_sirve(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    cabecera, _, _ = await _cuenta_y_sesion(cliente, test_db_env)
    asset_a = await _sembrar_audio(test_db_env, tmp_path)
    asset_b = await _sembrar_audio(test_db_env, tmp_path)
    url_de_a = await _pedir_ticket(cliente, cabecera, asset_a)
    ticket_de_a = url_de_a.split("ticket=")[1]

    respuesta = await cliente.get(
        f"/api/v1/media/audio/{asset_b}", params={"prf": "original", "ticket": ticket_de_a}
    )

    assert respuesta.status_code == 401
    assert respuesta.json()["code"] == RESOURCE_ID_MISMATCH
    assert respuesta.content != _BYTES


async def test_un_ticket_cuyo_sid_es_de_otro_usuario_no_sirve(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    _, usuario_a, _ = await _cuenta_y_sesion(cliente, test_db_env)
    _, _, sesion_de_b = await _cuenta_y_sesion(cliente, test_db_env)
    asset_id = await _sembrar_audio(test_db_env, tmp_path)
    # Firmado con la clave buena pero con el `sub` de A y el `sid` de B: lo que
    # un servidor con un fallo de emisión podría producir. No es de nadie.
    ticket, _ = mint_audio_ticket(
        _KEYRING,
        user_id=usuario_a,
        session_id=sesion_de_b,
        asset_id=str(asset_id),
        profile="original",
        now=datetime.now(timezone.utc),
    )

    respuesta = await cliente.get(
        f"/api/v1/media/audio/{asset_id}", params={"prf": "original", "ticket": ticket}
    )

    assert respuesta.status_code == 401
    assert respuesta.json()["code"] == SESSION_NOT_ALIVE


async def test_el_ticket_de_cada_usuario_va_ligado_a_su_propia_sesion(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    cabecera_a, _, _ = await _cuenta_y_sesion(cliente, test_db_env)
    cabecera_b, _, _ = await _cuenta_y_sesion(cliente, test_db_env)
    asset_id = await _sembrar_audio(test_db_env, tmp_path)
    url_a = await _pedir_ticket(cliente, cabecera_a, asset_id)
    url_b = await _pedir_ticket(cliente, cabecera_b, asset_id)

    assert url_a != url_b
    cierre = await cliente.post(_LOGOUT_PATH, headers=cabecera_a)
    assert cierre.status_code == 204

    assert (await cliente.get(url_a, headers={"Range": "bytes=0-9"})).status_code == 401
    # La sesión de B no se entera de que A cerró la suya.
    de_b = await cliente.get(url_b, headers={"Range": "bytes=0-9"})
    assert de_b.status_code == 206
    assert de_b.content == _BYTES[0:10]


# --- Cerrar la sesión corta la reproducción ---------------------------------


async def test_cerrar_la_sesion_corta_la_reproduccion_con_el_ticket_aun_sin_caducar(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    cabecera, _, _ = await _cuenta_y_sesion(cliente, test_db_env)
    asset_id = await _sembrar_audio(test_db_env, tmp_path)
    url = await _pedir_ticket(cliente, cabecera, asset_id)
    antes = await cliente.get(url, headers={"Range": "bytes=0-9"})
    assert antes.status_code == 206

    cierre = await cliente.post(_LOGOUT_PATH, headers=cabecera)
    assert cierre.status_code == 204
    despues = await cliente.get(url, headers={"Range": "bytes=10-19"})

    assert despues.status_code == 401
    assert despues.json()["code"] == SESSION_NOT_ALIVE
    assert despues.content != _BYTES[10:20]


async def test_desactivar_al_usuario_corta_la_reproduccion(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    cabecera, usuario, _ = await _cuenta_y_sesion(cliente, test_db_env)
    asset_id = await _sembrar_audio(test_db_env, tmp_path)
    url = await _pedir_ticket(cliente, cabecera, asset_id)
    owner = motor_propietario(test_db_env)
    try:
        async with owner.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text("UPDATE app_user SET status = 'disabled' WHERE id = :id"),
                    {"id": usuario},
                )
    finally:
        await owner.dispose()

    respuesta = await cliente.get(url, headers={"Range": "bytes=0-9"})

    assert respuesta.status_code == 401
    assert respuesta.json()["code"] == SESSION_NOT_ALIVE


# --- Asset en la base pero no servible --------------------------------------


async def test_un_asset_available_cuyo_fichero_no_esta_en_disco_da_404(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    cabecera, _, _ = await _cuenta_y_sesion(cliente, test_db_env)
    asset_id = await _sembrar_audio(test_db_env, tmp_path, escribir_fichero=False)
    url = await _pedir_ticket(cliente, cabecera, asset_id)

    respuesta = await cliente.get(url, headers={"Range": "bytes=0-9"})

    assert respuesta.status_code == 404
    assert respuesta.json()["code"] == "not_found"
    assert "content-range" not in respuesta.headers
    assert respuesta.headers["content-type"].startswith("application/problem+json")


async def test_un_fichero_de_tamano_distinto_al_de_la_fila_da_404(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    cabecera, _, _ = await _cuenta_y_sesion(cliente, test_db_env)
    asset_id = await _sembrar_audio(test_db_env, tmp_path, byte_size=_TAMANO + 1)
    url = await _pedir_ticket(cliente, cabecera, asset_id)

    respuesta = await cliente.get(url)

    assert respuesta.status_code == 404


async def test_un_storage_ref_que_se_sale_de_la_raiz_de_medios_da_404(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    cabecera, _, _ = await _cuenta_y_sesion(cliente, test_db_env)
    fuera = tmp_path.parent / f"fuera-{uuid.uuid4().hex}.mp3"
    fuera.write_bytes(_BYTES)
    try:
        asset_id = await _sembrar_audio(
            test_db_env,
            tmp_path,
            escribir_fichero=False,
            storage_ref=f"../{fuera.name}",
        )
        url = await _pedir_ticket(cliente, cabecera, asset_id)

        respuesta = await cliente.get(url)
    finally:
        fuera.unlink(missing_ok=True)

    assert respuesta.status_code == 404
    assert respuesta.content != _BYTES


async def test_un_asset_que_deja_de_estar_available_tras_emitir_el_ticket_da_404(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    cabecera, _, _ = await _cuenta_y_sesion(cliente, test_db_env)
    asset_id = await _sembrar_audio(test_db_env, tmp_path)
    url = await _pedir_ticket(cliente, cabecera, asset_id)
    assert (await cliente.get(url, headers={"Range": "bytes=0-9"})).status_code == 206
    owner = motor_propietario(test_db_env)
    try:
        async with owner.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text("UPDATE audio_asset SET state = 'quarantined' WHERE id = :id"),
                    {"id": asset_id},
                )
    finally:
        await owner.dispose()

    respuesta = await cliente.get(url, headers={"Range": "bytes=0-9"})

    assert respuesta.status_code == 404


# --- Emisión de tickets sobre SQL real --------------------------------------


async def test_un_asset_no_disponible_o_inexistente_no_recibe_ticket(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    cabecera, _, _ = await _cuenta_y_sesion(cliente, test_db_env)
    disponible = await _sembrar_audio(test_db_env, tmp_path)
    caido = await _sembrar_audio(test_db_env, tmp_path, state="missing")
    inexistente = uuid.uuid4()

    respuesta = await cliente.post(
        _TICKETS_PATH,
        json={
            "items": [
                {"kind": "audio", "asset_id": str(disponible)},
                {"kind": "audio", "asset_id": str(caido)},
                {"kind": "audio", "asset_id": str(inexistente)},
            ]
        },
        headers=cabecera,
    )

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert [t["asset_id"] for t in cuerpo["tickets"]] == [str(disponible)]
    assert {u["asset_id"] for u in cuerpo["unavailable"]} == {str(caido), str(inexistente)}
    assert respuesta.headers["cache-control"] == "no-store"


# --- La referencia de audio de la fila, unida con el endpoint de bytes -------


async def test_la_referencia_de_audio_del_album_es_el_asset_primario_y_sus_bytes_se_sirven(
    cliente: httpx.AsyncClient, test_db_env: Settings, tmp_path: Path
) -> None:
    cabecera, _, _ = await _cuenta_y_sesion(cliente, test_db_env)
    primario = await _sembrar_audio(test_db_env, tmp_path)
    mas_reciente = await _sembrar_audio(test_db_env, tmp_path)
    base = datetime(2026, 10, 1, tzinfo=timezone.utc)
    owner = motor_propietario(test_db_env)
    try:
        async with owner.connect() as connection:
            async with connection.begin():
                artista = await _insert_artist(connection, "Artista de Prueba")
                album = await _insert_album(connection, artista, title="Álbum de Prueba")
                pista = await insertar_pista(connection)
                await _link_album_track(connection, album, pista)
                await _link_track_artist(connection, pista, artista)
                await enlazar(connection, pista, primario, is_primary=True, bound_at=base)
                await enlazar(
                    connection, pista, mas_reciente, is_primary=False,
                    bound_at=base + timedelta(days=9),
                )
    finally:
        await owner.dispose()

    album_respuesta = await cliente.get(f"/api/v1/albums/{album}", headers=cabecera)

    assert album_respuesta.status_code == 200
    audio = album_respuesta.json()["items"][0]["audio"]
    # D-126: `duration_ms` es el `duration_ms_measured` que `insertar_asset`
    # (`seed_playback.py`) siembra por defecto, no el `duration_ms_canonical`
    # del catálogo.
    assert audio == {"asset_id": str(primario), "duration_ms": 200000}
    url = await _pedir_ticket(cliente, cabecera, uuid.UUID(audio["asset_id"]))
    servido = await cliente.get(url, headers={"Range": "bytes=7-16"})
    assert servido.status_code == 206
    assert servido.content == _BYTES[7:17]
