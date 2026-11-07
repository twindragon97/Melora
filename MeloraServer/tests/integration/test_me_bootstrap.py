"""`GET /api/v1/me/bootstrap` contra PostgreSQL real (M5 §4).

**La prueba que demuestra M5 entero es la segunda**: un Listener creado de
verdad, que inicia sesión de verdad, recibe exactamente los siete permisos de
su paquete y ninguno de administración. Hasta ahora la app suponía que
cualquiera que entrase era Owner; esto es lo que lo sustituye, y con un solo
usuario en la instancia no habría forma de comprobarlo (§11, P1).

Se recorre el camino completo -- crear la cuenta con el mismo comando que
usará el operador, iniciar sesión por HTTP, y pedir el bootstrap con el token
recibido -- porque cada atajo que se tomara aquí eliminaría justo la costura
donde este proyecto ha encontrado ya dos fallos.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.identity.permissions import ROLE_PACKAGES, Permission, Role
from melora.identity.user_provisioning import NewUser, create_user
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING

_BOOTSTRAP_PATH = "/api/v1/me/bootstrap"
_LOGIN_PATH = "/api/v1/auth/login"
_PASSWORD = "correcaminos-azul-42"


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings) -> None:
    await apply_migrations()


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )


async def _cuenta(settings: Settings, role: Role) -> NewUser:
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    nueva = NewUser(
        username=nombre,
        email=f"{nombre}@example.test",
        password=_PASSWORD,
        role=role,
    )
    await create_user(settings, nueva, TEST_KEYRING)
    return nueva


async def _entrar(client: httpx.AsyncClient, cuenta: NewUser) -> str:
    respuesta = await client.post(
        _LOGIN_PATH,
        json={
            "username": cuenta.username,
            "password": _PASSWORD,
            "remember_device": False,
        },
    )
    assert respuesta.status_code == 200, respuesta.json().get("code")
    return respuesta.json()["access_token"]


def _cabecera(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_un_admin_recibe_su_identidad_y_sus_permisos(
    test_db_env: Settings,
) -> None:
    cuenta = await _cuenta(test_db_env, Role.ADMIN)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        respuesta = await client.get(_BOOTSTRAP_PATH, headers=_cabecera(token))

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["user"]["username"] == cuenta.username
    assert cuerpo["user"]["email"] == cuenta.email
    assert cuerpo["user"]["role"] == "admin"
    assert cuerpo["permissions_version"] == 1
    assert cuerpo["server_features"] == []
    assert set(cuerpo["permissions"]) == {
        p.value for p in ROLE_PACKAGES[Role.ADMIN]
    }


async def test_un_listener_no_recibe_ningun_permiso_de_administracion(
    test_db_env: Settings,
) -> None:
    """El corazón de M5.

    No basta con comprobar que el conjunto es el del paquete: se nombran uno
    a uno los permisos que **no** debe traer, porque un error que ampliara el
    paquete de Listener pasaría la primera comprobación si alguien
    "arreglara" también la constante, y no pasaría esta.
    """
    cuenta = await _cuenta(test_db_env, Role.LISTENER)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        respuesta = await client.get(_BOOTSTRAP_PATH, headers=_cabecera(token))

    assert respuesta.status_code == 200
    permisos = set(respuesta.json()["permissions"])
    assert len(permisos) == 7
    for prohibido in (
        Permission.USERS_READ,
        Permission.USERS_MANAGE,
        Permission.USERS_DELETE,
        Permission.INVITATIONS_MANAGE,
        Permission.SERVER_SETTINGS_READ,
        Permission.SERVER_SETTINGS_MANAGE,
        Permission.DOWNLOADS_QUEUE_READ,
        Permission.DOWNLOADS_QUEUE_MANAGE,
        Permission.AUDIT_READ,
        Permission.MEDIA_DELETE,
        Permission.OWNER_TRANSFER,
    ):
        assert prohibido.value not in permisos, prohibido.value


async def test_una_revocacion_individual_se_ve_en_el_bootstrap(
    test_db_env: Settings,
) -> None:
    """D-35: `downloads.request` es retirable individualmente.

    Es el único caso de excepción por usuario que el ADR nombra, y la única
    forma de comprobar que la tabla de concesiones se lee de verdad en vez de
    devolver siempre el paquete del rol.
    """
    cuenta = await _cuenta(test_db_env, Role.LISTENER)
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text(
                        "INSERT INTO user_permission_grant "
                        "(user_id, permission, granted, created_at) "
                        "SELECT id, 'downloads.request', false, now() "
                        "FROM app_user WHERE username = :username"
                    ),
                    {"username": cuenta.username},
                )
    finally:
        await engine.dispose()

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        respuesta = await client.get(_BOOTSTRAP_PATH, headers=_cabecera(token))

    permisos = set(respuesta.json()["permissions"])
    assert Permission.DOWNLOADS_REQUEST.value in {
        p.value for p in ROLE_PACKAGES[Role.LISTENER]
    }
    assert Permission.DOWNLOADS_REQUEST.value not in permisos
    assert Permission.LIBRARY_READ.value in permisos


async def test_una_fila_de_concesion_fuera_del_catalogo_se_ignora(
    test_db_env: Settings,
) -> None:
    """Una fila obsoleta no puede dejar a nadie sin entrar.

    Negar el acceso entero de un usuario por una fila que quedó de una
    versión anterior sería peor que ignorarla; concederle algo que no sabemos
    interpretar sería peor todavía. Se ignora, y el resto de sus permisos
    sigue funcionando.
    """
    cuenta = await _cuenta(test_db_env, Role.LISTENER)
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text(
                        "INSERT INTO user_permission_grant "
                        "(user_id, permission, granted, created_at) "
                        "SELECT id, 'permiso.que.ya.no.existe', true, now() "
                        "FROM app_user WHERE username = :username"
                    ),
                    {"username": cuenta.username},
                )
    finally:
        await engine.dispose()

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        respuesta = await client.get(_BOOTSTRAP_PATH, headers=_cabecera(token))

    assert respuesta.status_code == 200
    assert set(respuesta.json()["permissions"]) == {
        p.value for p in ROLE_PACKAGES[Role.LISTENER]
    }


async def test_sin_credencial_no_se_puede_saber_quien_eres(
    test_db_env: Settings,
) -> None:
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        respuesta = await client.get(_BOOTSTRAP_PATH)

    assert respuesta.status_code == 401
    assert respuesta.json()["code"].startswith("auth.")


async def test_el_bootstrap_no_devuelve_nada_que_huela_a_credencial(
    test_db_env: Settings,
) -> None:
    """Ni el hash de la contraseña, ni tokens, ni el identificador de sesión.

    La respuesta se pinta entera en la app y acaba en cualquier volcado de
    red que alguien haga para depurar.
    """
    cuenta = await _cuenta(test_db_env, Role.ADMIN)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        respuesta = await client.get(_BOOTSTRAP_PATH, headers=_cabecera(token))

    crudo = respuesta.text
    assert "argon2" not in crudo
    assert "password" not in crudo
    assert token not in crudo
    assert set(respuesta.json()["user"]) == {
        "id",
        "username",
        "display_name",
        "email",
        "role",
        "created_at",
        # M24a-1b: versión de la foto, para invalidar la caché del cliente.
        "avatar_version",
    }


async def test_la_fecha_de_alta_es_la_de_la_cuenta_que_pregunta(
    test_db_env: Settings,
) -> None:
    """Se añadió porque el cliente la estaba tomando del usuario de
    demostración: a una cuenta nueva le enseñaba la fecha de otra en su
    propio perfil ("member since"). Un hueco es honesto; un dato de otra
    persona, no.
    """
    cuenta = await _cuenta(test_db_env, Role.LISTENER)
    app = create_app(settings=test_db_env)

    async with _client(app) as client:
        token = await _entrar(client, cuenta)
        respuesta = await client.get(_BOOTSTRAP_PATH, headers=_cabecera(token))

    creada = respuesta.json()["user"]["created_at"]
    # RFC 3339 en UTC (ADR-0011 §1), y de hoy: la cuenta se acaba de crear.
    assert creada.endswith("Z")
    assert creada.startswith(datetime.now(timezone.utc).strftime("%Y-%m-%d"))
