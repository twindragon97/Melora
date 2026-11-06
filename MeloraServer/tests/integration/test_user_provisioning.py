"""`melora create-user` contra PostgreSQL real (M5 §11, P1).

La prueba que justifica el comando entero es la primera: una cuenta creada
así **puede iniciar sesión**. Sin eso, el comando produciría filas bonitas y
usuarios que no entran, y la verificación de M5 —que un Listener ve menos que
el Owner— se apoyaría en una cuenta que no existe de verdad.

Es exactamente el motivo por el que se descartó insertar la fila a mano: un
`INSERT` se salta el hasheo Argon2id, así que el usuario resultante no podría
autenticarse y la prueba sería falsa sin parecerlo.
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
from melora.identity.user_provisioning import (
    NewUser,
    UserProvisioningError,
    create_user,
    validate_new_user,
)
from melora.interfaces.http.app import create_app
from melora.platform.config import Settings
from tests.support.subject_digest import TEST_KEYRING

_LOGIN_PATH = "/api/v1/auth/login"

# No contiene el nombre del producto ni el de la instancia, que es lo que la
# política de M3 rechaza por subcadena.
_PASSWORD = "correcaminos-azul-42"


@pytest.fixture(autouse=True)
async def _migrated_database(test_db_env: Settings) -> None:
    await apply_migrations()


def _nuevo(role: Role = Role.LISTENER) -> NewUser:
    nombre = f"user-{uuid.uuid4().hex[:12]}"
    return NewUser(
        username=nombre,
        email=f"{nombre}@example.test",
        password=_PASSWORD,
        role=role,
    )


def _client(app: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )


async def test_una_cuenta_creada_con_el_comando_puede_iniciar_sesion(
    test_db_env: Settings,
) -> None:
    """La razón de ser del comando, y la única forma de demostrarla."""
    nuevo = _nuevo()

    await create_user(test_db_env, nuevo, TEST_KEYRING)

    app = create_app(settings=test_db_env)
    async with _client(app) as client:
        respuesta = await client.post(
            _LOGIN_PATH,
            json={
                "username": nuevo.username,
                "password": _PASSWORD,
                "remember_device": False,
            },
        )

    assert respuesta.status_code == 200, respuesta.json().get("code")
    assert respuesta.json()["user"]["username"] == nuevo.username


async def test_la_contrasena_se_guarda_hasheada_con_argon2id(
    test_db_env: Settings,
) -> None:
    nuevo = _nuevo()

    user_id = await create_user(test_db_env, nuevo, TEST_KEYRING)

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            fila = (
                await connection.execute(
                    text(
                        "SELECT password_hash, role, status, permissions_version "
                        "FROM app_user WHERE id = :id"
                    ),
                    {"id": user_id},
                )
            ).mappings().first()
    finally:
        await engine.dispose()

    assert fila is not None
    assert fila["password_hash"].startswith("$argon2id$")
    assert _PASSWORD not in fila["password_hash"]
    assert fila["role"] == "listener"
    assert fila["status"] == "active"
    assert fila["permissions_version"] == 1


async def test_se_puede_crear_un_admin(test_db_env: Settings) -> None:
    user_id = await create_user(test_db_env, _nuevo(Role.ADMIN), TEST_KEYRING)

    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            rol = await connection.scalar(
                text("SELECT role FROM app_user WHERE id = :id"), {"id": user_id}
            )
    finally:
        await engine.dispose()

    assert rol == "admin"


async def test_un_nombre_de_usuario_repetido_se_rechaza_con_un_motivo(
    test_db_env: Settings,
) -> None:
    """Y se rechaza **sin distinguir mayúsculas**, como el índice único.

    `ux_app_user_username` es sobre `lower(username)`, así que "Joel" y "joel"
    chocan. Sin decirlo, el mensaje resultaría desconcertante: un nombre que
    en pantalla se ve distinto y que la base rechaza igual.
    """
    primero = _nuevo()
    await create_user(test_db_env, primero, TEST_KEYRING)

    with pytest.raises(UserProvisioningError) as excinfo:
        await create_user(
            test_db_env,
            NewUser(
                username=primero.username.upper(),
                email=f"otro-{uuid.uuid4().hex[:8]}@example.test",
                password=_PASSWORD,
                role=Role.LISTENER,
            ),
            TEST_KEYRING,
        )

    assert "Ya existe" in str(excinfo.value)


async def test_no_se_puede_crear_un_segundo_owner(test_db_env: Settings) -> None:
    """El Owner nace en el arranque y hay como mucho uno (ADR-0006 §7).

    Se rechaza **antes** de tocar la base: el índice único parcial lo pararía
    igual, pero con un error de integridad que no explica nada a quien
    ejecuta el comando.
    """
    with pytest.raises(UserProvisioningError) as excinfo:
        validate_new_user(
            NewUser(
                username="segundo-owner",
                email="segundo@example.test",
                password=_PASSWORD,
                role=Role.OWNER,
            )
        )

    assert "Owner" in str(excinfo.value)


@pytest.mark.parametrize(
    ("campo", "valor", "esperado"),
    [
        ("username", "con espacio", "nombre de usuario"),
        ("username", "12345", "nombre de usuario"),
        ("email", "sin-arroba", "correo"),
        ("email", "dos@@arrobas", "correo"),
        ("password", "melora2077", "contraseña"),
        ("password", "password", "contraseña"),
    ],
)
async def test_las_reglas_de_forma_se_aplican_antes_de_escribir(
    test_db_env: Settings, campo: str, valor: str, esperado: str
) -> None:
    """Las mismas reglas que el arranque del Owner, y por el mismo camino.

    Viven en `identity/account_rules.py` justamente para que no puedan
    divergir: dos copias de una regla no se separan el día que se escriben,
    sino el día que alguien arregla una sola.
    """
    base = _nuevo()
    datos = {
        "username": base.username,
        "email": base.email,
        "password": base.password,
        "role": base.role,
    }
    datos[campo] = valor

    with pytest.raises(UserProvisioningError) as excinfo:
        validate_new_user(NewUser(**datos))

    assert esperado in str(excinfo.value).lower()
    assert valor not in str(excinfo.value) or campo != "password"


async def test_el_mensaje_de_una_contrasena_rechazada_no_la_contiene(
    test_db_env: Settings,
) -> None:
    """Acaba en el historial del terminal y en los registros del operador."""
    debil = "melora2077"

    with pytest.raises(UserProvisioningError) as excinfo:
        validate_new_user(
            NewUser(
                username="alguien",
                email="alguien@example.test",
                password=debil,
                role=Role.LISTENER,
            )
        )

    assert debil not in str(excinfo.value)
