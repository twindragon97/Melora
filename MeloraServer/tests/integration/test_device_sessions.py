"""D-96: una sola sesión viva por usuario y aparato (M5 §6).

El owner vio dos entradas de su mismo PC en la lista de dispositivos y pidió
lo que hace Discord: una fila por aparato. Propuso la dirección MAC; se
descartó por escrito (`docs/discovery/open-questions.md` D-96) y se eligió un
identificador que genera la propia app.

**La prueba que más importa es la tercera.** La clave es
`(user_id, device_id)` y no `device_id` a secas: con la clave simple, dos
usuarios del mismo PC se expulsarían mutuamente al entrar, y en un servidor
doméstico compartido -- el caso de uso del producto -- eso no es una molestia,
es un fallo de aislamiento multiusuario.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.permissions import Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING

_LOGIN_PATH = "/api/v1/auth/login"
_PASSWORD = "correcaminos-azul-42"


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings) -> None:
    await apply_migrations()


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )


async def _cuenta(settings: Settings) -> NewUser:
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    nueva = NewUser(
        username=nombre,
        email=f"{nombre}@example.test",
        password=_PASSWORD,
        role=Role.LISTENER,
    )
    await create_user(settings, nueva, TEST_KEYRING)
    return nueva


async def _entrar(
    client: httpx.AsyncClient, cuenta: NewUser, device_id: str | None
) -> str:
    cuerpo: dict[str, object] = {
        "username": cuenta.username,
        "password": _PASSWORD,
        "remember_device": True,
    }
    if device_id is not None:
        cuerpo["device_id"] = device_id
    respuesta = await client.post(_LOGIN_PATH, json=cuerpo)
    assert respuesta.status_code == 200, respuesta.json().get("code")
    return respuesta.json()["session_id"]


async def _sesiones_vivas(settings: Settings, username: str) -> list[dict]:
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            filas = (
                await connection.execute(
                    text(
                        "SELECT s.id, s.device_id, s.revoked_at, s.revoke_reason "
                        "FROM session s JOIN app_user u ON u.id = s.user_id "
                        "WHERE u.username = :username ORDER BY s.created_at"
                    ),
                    {"username": username},
                )
            ).mappings().all()
    finally:
        await engine.dispose()
    return [dict(f) for f in filas]


async def test_entrar_dos_veces_desde_el_mismo_aparato_deja_una_sola_sesion(
    test_db_env: Settings,
) -> None:
    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)
    aparato = "device-" + uuid.uuid4().hex

    async with _client(app) as client:
        primera = await _entrar(client, cuenta, aparato)
        segunda = await _entrar(client, cuenta, aparato)

    filas = await _sesiones_vivas(test_db_env, cuenta.username)
    vivas = [f for f in filas if f["revoked_at"] is None]

    assert len(vivas) == 1
    assert str(vivas[0]["id"]) == segunda
    revocada = next(f for f in filas if str(f["id"]) == primera)
    assert revocada["revoke_reason"] == "superseded_by_same_device"


async def test_dos_aparatos_distintos_conviven(test_db_env: Settings) -> None:
    """Lo contrario del caso anterior, y hace falta decirlo: la revocación
    tiene que ser del **mismo** aparato, no de cualquiera.
    """
    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        await _entrar(client, cuenta, "device-movil-" + uuid.uuid4().hex)
        await _entrar(client, cuenta, "device-pc-" + uuid.uuid4().hex)

    vivas = [
        f
        for f in await _sesiones_vivas(test_db_env, cuenta.username)
        if f["revoked_at"] is None
    ]
    assert len(vivas) == 2


async def test_dos_usuarios_en_el_mismo_aparato_no_se_expulsan(
    test_db_env: Settings,
) -> None:
    """**El caso que decide la forma de la clave.**

    Un PC de casa compartido por dos personas. Si la revocación fuera por
    `device_id` a secas, entrar con la segunda cuenta cerraría la sesión de
    la primera: un usuario podría echar a otro de su sesión sin proponérselo
    y sin ninguna autorización. La clave es `(user_id, device_id)`.
    """
    uno = await _cuenta(test_db_env)
    otro = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)
    aparato_compartido = "device-" + uuid.uuid4().hex

    async with _client(app) as client:
        await _entrar(client, uno, aparato_compartido)
        await _entrar(client, otro, aparato_compartido)

    vivas_uno = [
        f
        for f in await _sesiones_vivas(test_db_env, uno.username)
        if f["revoked_at"] is None
    ]
    vivas_otro = [
        f
        for f in await _sesiones_vivas(test_db_env, otro.username)
        if f["revoked_at"] is None
    ]

    assert len(vivas_uno) == 1, "la sesión del primer usuario no debe morir"
    assert len(vivas_otro) == 1


async def test_sin_identificador_de_aparato_no_se_revoca_nada(
    test_db_env: Settings,
) -> None:
    """Un cliente antiguo -- o uno que no pudo guardar su identificador --
    sigue entrando, y acumula sesiones como antes de D-96. Es el precio de
    que el campo sea opcional, y es obligatorio que lo sea (ADR-0011 §5).
    """
    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        await _entrar(client, cuenta, None)
        await _entrar(client, cuenta, None)

    vivas = [
        f
        for f in await _sesiones_vivas(test_db_env, cuenta.username)
        if f["revoked_at"] is None
    ]
    assert len(vivas) == 2
    assert all(f["device_id"] is None for f in vivas)


@pytest.mark.parametrize("vacio", ["", "   "])
async def test_un_identificador_vacio_cuenta_como_ausente(
    test_db_env: Settings, vacio: str
) -> None:
    """Y esto no es un detalle de limpieza.

    Si una cadena vacía se guardara tal cual, **todos** los clientes que "no
    tienen" identificador serían el mismo aparato, y cada login de cualquier
    plataforma cerraría la sesión de las demás del mismo usuario.
    """
    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        await _entrar(client, cuenta, vacio)
        await _entrar(client, cuenta, vacio)

    vivas = [
        f
        for f in await _sesiones_vivas(test_db_env, cuenta.username)
        if f["revoked_at"] is None
    ]
    assert len(vivas) == 2
    assert all(f["device_id"] is None for f in vivas)


async def test_un_identificador_demasiado_largo_no_impide_entrar(
    test_db_env: Settings,
) -> None:
    """Se ignora, no se rechaza.

    El tope semántico estaba en la validación del cuerpo, así que un
    identificador más largo del que este servidor entiende producía un `422`
    y **dejaba al cliente fuera**. Un cliente futuro con identificadores más
    largos no podría iniciar sesión, cuando el servidor ya sabe tratar
    perfectamente el caso "sin identificador".
    """
    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        respuesta = await client.post(
            _LOGIN_PATH,
            json={
                "username": cuenta.username,
                "password": _PASSWORD,
                "remember_device": False,
                "device_id": "d" * 500,
            },
        )

    assert respuesta.status_code == 200, respuesta.json().get("code")
    vivas = [
        f
        for f in await _sesiones_vivas(test_db_env, cuenta.username)
        if f["revoked_at"] is None
    ]
    assert len(vivas) == 1
    assert vivas[0]["device_id"] is None, "un identificador ilegible no se guarda"


async def test_la_sesion_suplantada_se_lleva_su_familia_de_tokens(
    test_db_env: Settings,
) -> None:
    """Revocar una sesión son **dos** escrituras, siempre juntas.

    Esta era la cuarta revocación del sistema y la única que hacía solo una
    mitad: la sesión quedaba muerta y sus `refresh_token` seguían con
    `status='active'` para siempre. No era un agujero de acceso -- el
    refresco comprueba que la sesión siga viva y la rechaza igual --, pero
    dejaba tokens vivos colgando de sesiones que ya no existen, y quien
    confiara después en `status` como fuente de verdad (la auditoría de M5b,
    una limpieza, una consulta de operador) leería algo falso.

    Encontrado en la revisión de M5.
    """
    cuenta = await _cuenta(test_db_env)
    app = create_app(settings=test_db_env)
    aparato = "device-" + uuid.uuid4().hex

    async with _client(app) as client:
        primera = await _entrar(client, cuenta, aparato)
        await _entrar(client, cuenta, aparato)

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            filas = (
                await connection.execute(
                    text(
                        "SELECT status, revoke_reason FROM refresh_token "
                        "WHERE session_id = :session_id"
                    ),
                    {"session_id": uuid.UUID(primera)},
                )
            ).mappings().all()
    finally:
        await engine.dispose()

    assert filas, "la sesión suplantada tenía que tener al menos un token"
    for fila in filas:
        assert fila["status"] == "revoked"
        assert fila["revoke_reason"] == "superseded_by_same_device"
