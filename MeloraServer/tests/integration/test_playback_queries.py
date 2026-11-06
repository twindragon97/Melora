"""Las SQL de reproducción de M17 con datos sembrados, contra PostgreSQL real.

Las pruebas unitarias de estas piezas usan un motor falso: comprueban qué se
hace con el resultado, no qué devuelve la consulta. Aquí se siembran filas de
verdad y se afirma el comportamiento -- sobre todo el desempate de
`load_playable_assets`, que ha de ser determinista.

Se consulta con el motor de `melora_app` (el de producción) y se siembra con
`melora_owner`, porque así se comprueban también los permisos de lectura.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from melora.catalog.availability import PlayableAsset, load_playable_assets
from melora.data.engine import create_app_engine
from melora.data.migrate import apply_migrations
from melora.identity.permissions import Permission
from melora.media.playable_assets import PlayableAssets
from melora.media.servable_audio import ServableAudioReader
from melora.media.session_liveness import MediaSessionLiveness
from melora.media.ticket import (
    SESSION_NOT_ALIVE,
    MediaResource,
    MediaTicketClaims,
    MediaTicketRejected,
)
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM
from tests.integration.seed_playback import (
    enlazar,
    insertar_asset,
    insertar_pista,
    motor_propietario,
    vaciar_catalogo,
)

_ESTADOS_NO_REPRODUCIBLES = ("downloading", "validating", "quarantined", "missing", "superseded")
_BASE = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
_HASH_DE_CONTRASENA = "$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo"


@pytest.fixture(autouse=True)
async def _base_migrada(test_db_env: Settings):
    await apply_migrations()
    await vaciar_catalogo(test_db_env)
    yield
    await vaciar_catalogo(test_db_env)


@pytest.fixture
async def motor_app(test_db_env: Settings):
    engine = create_app_engine(test_db_env)
    yield engine
    await engine.dispose()


# --- PlayableAssets ---------------------------------------------------------


async def test_playable_assets_solo_devuelve_los_available(
    test_db_env: Settings, motor_app
) -> None:
    owner = motor_propietario(test_db_env)
    try:
        async with owner.connect() as connection:
            async with connection.begin():
                disponible = await insertar_asset(connection, state="available")
                otros = {
                    estado: await insertar_asset(connection, state=estado)
                    for estado in _ESTADOS_NO_REPRODUCIBLES
                }
    finally:
        await owner.dispose()
    inexistente = uuid.uuid4()

    resultado = await PlayableAssets(motor_app).filter_playable(
        [disponible, *otros.values(), inexistente]
    )

    assert resultado == frozenset({disponible})


# --- load_playable_assets: el desempate ----------------------------------


async def _consultar_tras_sembrar(test_db_env: Settings, motor_app, sembrar):
    """Siembra con `sembrar(connection)` -> lista de pistas y consulta con `melora_app`."""
    owner = motor_propietario(test_db_env)
    try:
        async with owner.connect() as connection:
            async with connection.begin():
                pistas = await sembrar(connection)
    finally:
        await owner.dispose()
    async with motor_app.connect() as connection:
        return await load_playable_assets(connection, pistas)


def _jugable(asset_id: uuid.UUID, *, duration_ms_measured: int = 200_000) -> PlayableAsset:
    """`PlayableAsset` esperado para un asset sembrado con `insertar_asset`.

    `200_000` es el `duration_ms` por defecto de `insertar_asset`
    (`seed_playback.py`); ninguna prueba de este bloque lo sobreescribe.
    """
    return PlayableAsset(asset_id=asset_id, duration_ms_measured=duration_ms_measured)


async def test_gana_el_primario_aunque_sea_el_mas_antiguo(
    test_db_env: Settings, motor_app
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def sembrar(connection):
        pista = await insertar_pista(connection)
        ids["pista"] = pista
        ids["primario"] = await insertar_asset(connection)
        ids["reciente"] = await insertar_asset(connection)
        await enlazar(connection, pista, ids["primario"], is_primary=True, bound_at=_BASE)
        await enlazar(
            connection,
            pista,
            ids["reciente"],
            is_primary=False,
            bound_at=_BASE + timedelta(days=30),
        )
        return [pista]

    resultado = await _consultar_tras_sembrar(test_db_env, motor_app, sembrar)

    assert resultado == {ids["pista"]: _jugable(ids["primario"])}


async def test_sin_primario_gana_el_enlazado_mas_recientemente(
    test_db_env: Settings, motor_app
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def sembrar(connection):
        pista = await insertar_pista(connection)
        ids["pista"] = pista
        antiguo = await insertar_asset(connection)
        medio = await insertar_asset(connection)
        ids["reciente"] = await insertar_asset(connection)
        # El orden de inserción no coincide con el de `bound_at`: así la prueba
        # no pasa por casualidad con "el último insertado" o "el primero".
        await enlazar(
            connection, pista, ids["reciente"], is_primary=False,
            bound_at=_BASE + timedelta(days=2),
        )
        await enlazar(connection, pista, antiguo, is_primary=False, bound_at=_BASE)
        await enlazar(
            connection, pista, medio, is_primary=False, bound_at=_BASE + timedelta(days=1)
        )
        return [pista]

    resultado = await _consultar_tras_sembrar(test_db_env, motor_app, sembrar)

    assert resultado == {ids["pista"]: _jugable(ids["reciente"])}


async def test_con_el_mismo_bound_at_gana_el_id_menor_en_cualquier_orden_de_insercion(
    test_db_env: Settings, motor_app
) -> None:
    menor = uuid.UUID("00000000-0000-4000-8000-000000000001")
    mayor = uuid.UUID("ffffffff-ffff-4fff-8fff-ffffffffffff")
    ids: dict[str, uuid.UUID] = {}

    async def sembrar(connection):
        pista = await insertar_pista(connection)
        ids["pista"] = pista
        # El de id mayor se inserta y enlaza primero: ni el orden físico ni el
        # de enlace pueden decidir el empate.
        await insertar_asset(connection, asset_id=mayor)
        await insertar_asset(connection, asset_id=menor)
        await enlazar(connection, pista, mayor, is_primary=False, bound_at=_BASE)
        await enlazar(connection, pista, menor, is_primary=False, bound_at=_BASE)
        return [pista]

    resultado = await _consultar_tras_sembrar(test_db_env, motor_app, sembrar)

    assert resultado == {ids["pista"]: _jugable(menor)}


async def test_un_primario_no_disponible_no_gana_al_no_primario_disponible(
    test_db_env: Settings, motor_app
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def sembrar(connection):
        pista = await insertar_pista(connection)
        ids["pista"] = pista
        primario_caido = await insertar_asset(connection, state="missing")
        ids["disponible"] = await insertar_asset(connection)
        await enlazar(
            connection, pista, primario_caido, is_primary=True,
            bound_at=_BASE + timedelta(days=5),
        )
        await enlazar(connection, pista, ids["disponible"], is_primary=False, bound_at=_BASE)
        return [pista]

    resultado = await _consultar_tras_sembrar(test_db_env, motor_app, sembrar)

    assert resultado == {ids["pista"]: _jugable(ids["disponible"])}


async def test_la_eleccion_es_independiente_por_pista_y_omite_las_sin_audio(
    test_db_env: Settings, motor_app
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def sembrar(connection):
        con_primario = await insertar_pista(connection)
        con_dos = await insertar_pista(connection)
        solo_caido = await insertar_pista(connection)
        sin_nada = await insertar_pista(connection)
        ids.update(con_primario=con_primario, con_dos=con_dos)

        ids["asset_primario"] = await insertar_asset(connection)
        await enlazar(
            connection, con_primario, ids["asset_primario"], is_primary=True, bound_at=_BASE
        )

        viejo = await insertar_asset(connection)
        ids["asset_nuevo"] = await insertar_asset(connection)
        await enlazar(connection, con_dos, viejo, is_primary=False, bound_at=_BASE)
        await enlazar(
            connection, con_dos, ids["asset_nuevo"], is_primary=False,
            bound_at=_BASE + timedelta(hours=1),
        )

        caido = await insertar_asset(connection, state="quarantined")
        await enlazar(connection, solo_caido, caido, is_primary=True, bound_at=_BASE)
        return [con_primario, con_dos, solo_caido, sin_nada]

    resultado = await _consultar_tras_sembrar(test_db_env, motor_app, sembrar)

    assert resultado == {
        ids["con_primario"]: _jugable(ids["asset_primario"]),
        ids["con_dos"]: _jugable(ids["asset_nuevo"]),
    }


async def test_un_mismo_asset_compartido_por_dos_pistas_se_resuelve_para_ambas(
    test_db_env: Settings, motor_app
) -> None:
    ids: dict[str, uuid.UUID] = {}

    async def sembrar(connection):
        una = await insertar_pista(connection)
        otra = await insertar_pista(connection)
        ids["asset"] = await insertar_asset(connection)
        await enlazar(connection, una, ids["asset"], is_primary=True, bound_at=_BASE)
        await enlazar(connection, otra, ids["asset"], is_primary=True, bound_at=_BASE)
        ids.update(una=una, otra=otra)
        return [una, otra]

    resultado = await _consultar_tras_sembrar(test_db_env, motor_app, sembrar)

    assert resultado == {ids["una"]: _jugable(ids["asset"]), ids["otra"]: _jugable(ids["asset"])}


# --- ServableAudioReader ----------------------------------------------------


async def test_el_lector_devuelve_la_fila_de_un_asset_available(
    test_db_env: Settings, motor_app
) -> None:
    owner = motor_propietario(test_db_env)
    try:
        async with owner.connect() as connection:
            async with connection.begin():
                asset_id = await insertar_asset(
                    connection,
                    storage_ref="audio/ab/cd/abcd.mp3",
                    byte_size=4321,
                    container="mp3",
                    content_sha256="abcd" + "0" * 60,
                    duration_ms=187000,
                )
    finally:
        await owner.dispose()

    audio = await ServableAudioReader(motor_app).find_available(asset_id)

    assert audio is not None
    assert audio.storage_ref == "audio/ab/cd/abcd.mp3"
    assert audio.byte_size == 4321
    assert audio.container == "mp3"
    assert audio.content_type == "audio/mpeg"
    assert audio.codec == "aac"
    assert audio.bitrate_bps == 128000
    assert audio.sample_rate_hz == 44100
    assert audio.channels == 2
    assert audio.content_sha256 == "abcd" + "0" * 60
    assert audio.duration_ms == 187000


async def test_el_lector_no_devuelve_assets_que_no_estan_available_ni_inexistentes(
    test_db_env: Settings, motor_app
) -> None:
    owner = motor_propietario(test_db_env)
    try:
        async with owner.connect() as connection:
            async with connection.begin():
                caidos = [
                    await insertar_asset(connection, state=estado)
                    for estado in _ESTADOS_NO_REPRODUCIBLES
                ]
    finally:
        await owner.dispose()

    lector = ServableAudioReader(motor_app)

    for asset_id in [*caidos, uuid.uuid4()]:
        assert await lector.find_available(asset_id) is None


# --- MediaSessionLiveness ---------------------------------------------------


async def _insertar_usuario_y_sesion(
    settings: Settings,
    *,
    status: str = "active",
    expires_at: datetime | None = None,
    revoked_at: datetime | None = None,
) -> tuple[uuid.UUID, uuid.UUID]:
    ahora = datetime.now(timezone.utc)
    user_id, session_id = uuid.uuid4(), uuid.uuid4()
    nombre = f"u-{user_id.hex[:12]}"
    owner = motor_propietario(settings)
    try:
        async with owner.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text(
                        "INSERT INTO app_user (id, username, email, display_name, "
                        "password_hash, role, status, created_at, updated_at, "
                        "subject_digest, digest_key_version) "
                        "VALUES (:id, :username, :email, :username, :password_hash, "
                        f"'listener', :status, :now, :now, {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
                    ),
                    {
                        "id": user_id,
                        "username": nombre,
                        "email": f"{nombre}@example.test",
                        "password_hash": _HASH_DE_CONTRASENA,
                        "status": status,
                        "now": ahora,
                    },
                )
                await connection.execute(
                    text(
                        "INSERT INTO session (id, user_id, access_token_hash, "
                        "access_token_expires_at, device_name, platform, remember_device, "
                        "created_at, last_seen_at, expires_at, absolute_expires_at, "
                        "revoked_at) "
                        "VALUES (:id, :user_id, :hash, :now, 'Test', 'unknown', false, "
                        ":now, :now, :expires_at, '2999-01-01T00:00:00Z', :revoked_at)"
                    ),
                    {
                        "id": session_id,
                        "user_id": user_id,
                        "hash": uuid.uuid4().bytes,
                        "now": ahora,
                        "expires_at": expires_at or ahora + timedelta(days=1),
                        "revoked_at": revoked_at,
                    },
                )
    finally:
        await owner.dispose()
    return user_id, session_id


def _claims(user_id: uuid.UUID, session_id: uuid.UUID) -> MediaTicketClaims:
    return MediaTicketClaims(
        user_id=user_id,
        session_id=session_id,
        resource=MediaResource.AUDIO,
        resource_id=str(uuid.uuid4()),
        profile="original",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=6),
    )


async def test_sesion_viva_devuelve_los_mismos_claims(test_db_env: Settings, motor_app) -> None:
    user_id, session_id = await _insertar_usuario_y_sesion(test_db_env)
    claims = _claims(user_id, session_id)

    assert await MediaSessionLiveness(engine=motor_app).require_alive(claims) is claims


@pytest.mark.parametrize(
    "variante",
    ["revocada", "caducada", "usuario_desactivado", "sesion_inexistente", "sesion_de_otro"],
)
async def test_sesion_no_viva_se_rechaza_con_session_not_alive(
    test_db_env: Settings, motor_app, variante: str
) -> None:
    ahora = datetime.now(timezone.utc)
    if variante == "revocada":
        user_id, session_id = await _insertar_usuario_y_sesion(
            test_db_env, revoked_at=ahora - timedelta(seconds=1)
        )
    elif variante == "caducada":
        user_id, session_id = await _insertar_usuario_y_sesion(
            test_db_env, expires_at=ahora - timedelta(seconds=1)
        )
    elif variante == "usuario_desactivado":
        user_id, session_id = await _insertar_usuario_y_sesion(test_db_env, status="disabled")
    elif variante == "sesion_inexistente":
        user_id, session_id = uuid.uuid4(), uuid.uuid4()
    else:
        # El `sid` existe y vive, pero es de otro: el `sub` del ticket no es su dueño.
        _, session_id = await _insertar_usuario_y_sesion(test_db_env)
        user_id = uuid.uuid4()

    veredicto = await MediaSessionLiveness(engine=motor_app).require_alive(
        _claims(user_id, session_id)
    )

    assert veredicto == MediaTicketRejected(SESSION_NOT_ALIVE)


async def test_la_caducidad_de_la_sesion_se_mide_con_el_reloj_inyectado(
    test_db_env: Settings, motor_app
) -> None:
    ahora = datetime.now(timezone.utc)
    user_id, session_id = await _insertar_usuario_y_sesion(
        test_db_env, expires_at=ahora + timedelta(hours=1)
    )
    claims = _claims(user_id, session_id)
    antes = MediaSessionLiveness(engine=motor_app, clock=lambda: ahora)
    despues = MediaSessionLiveness(engine=motor_app, clock=lambda: ahora + timedelta(hours=2))

    assert await antes.require_alive(claims) is claims
    assert await despues.require_alive(claims) == MediaTicketRejected(SESSION_NOT_ALIVE)


# --- D-121: retirar `playback.use` corta la reproducción ---------------------
#
# Las pruebas unitarias de esto usan un motor falso, así que el `LEFT JOIN` con
# `user_permission_grant` solo devuelve filas de concesión reales aquí.


async def _conceder(
    settings: Settings, user_id: uuid.UUID, permission: Permission, *, granted: bool
) -> None:
    """Inserta una fila en `user_permission_grant`; `granted=False` es una revocación."""
    owner = motor_propietario(settings)
    try:
        async with owner.connect() as connection:
            async with connection.begin():
                await connection.execute(
                    text(
                        "INSERT INTO user_permission_grant "
                        "(user_id, permission, granted, created_at) "
                        "VALUES (:user_id, :permission, :granted, :now)"
                    ),
                    {
                        "user_id": user_id,
                        "permission": permission.value,
                        "granted": granted,
                        "now": datetime.now(timezone.utc),
                    },
                )
    finally:
        await owner.dispose()


async def test_revocar_playback_use_corta_la_sesion_que_antes_vivia(
    test_db_env: Settings, motor_app
) -> None:
    user_id, session_id = await _insertar_usuario_y_sesion(test_db_env)
    claims = _claims(user_id, session_id)
    liveness = MediaSessionLiveness(engine=motor_app)
    # Control: sin ninguna fila de concesión, el paquete del rol basta para reproducir.
    assert await liveness.require_alive(claims) is claims

    await _conceder(test_db_env, user_id, Permission.PLAYBACK_USE, granted=False)

    assert await liveness.require_alive(claims) == MediaTicketRejected(SESSION_NOT_ALIVE)


async def test_revocar_otro_permiso_no_corta_la_sesion(test_db_env: Settings, motor_app) -> None:
    user_id, session_id = await _insertar_usuario_y_sesion(test_db_env)
    claims = _claims(user_id, session_id)
    # Una revocación y una concesión de permisos que no son `playback.use`:
    # el `JOIN` devuelve dos filas y ninguna debe leerse como pérdida del permiso.
    await _conceder(test_db_env, user_id, Permission.LIBRARY_READ, granted=False)
    await _conceder(test_db_env, user_id, Permission.USERS_READ, granted=True)

    assert await MediaSessionLiveness(engine=motor_app).require_alive(claims) is claims


async def test_revocar_playback_use_a_otro_usuario_no_afecta_a_este(
    test_db_env: Settings, motor_app
) -> None:
    user_id, session_id = await _insertar_usuario_y_sesion(test_db_env)
    otro_id, otra_sesion_id = await _insertar_usuario_y_sesion(test_db_env)
    await _conceder(test_db_env, otro_id, Permission.PLAYBACK_USE, granted=False)
    liveness = MediaSessionLiveness(engine=motor_app)

    assert await liveness.require_alive(_claims(otro_id, otra_sesion_id)) == MediaTicketRejected(
        SESSION_NOT_ALIVE
    )
    claims = _claims(user_id, session_id)
    assert await liveness.require_alive(claims) is claims
