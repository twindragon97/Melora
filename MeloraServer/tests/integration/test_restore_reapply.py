"""Paso 4b de la reconciliacion: reaplicar estado y rol del diario (M25 P4 ronda 2, B2-b).

`melora_ci` es compartida: cada prueba trabaja dentro de una transaccion del dueno que se deshace siempre. Los
registros del diario se construyen a mano con la forma que emite `read_journal_fields`.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from melora.audit.tombstone import compute_subject_digest
from melora.backup.reconciliation_reapply import ReapplyError, reapply_security_state
from melora.data.migrate import apply_migrations
from melora.platform.config import Settings
from melora.platform.keyring import Keyring
from melora.platform.security_journal.reconcile import JournalReconciliationError

pytestmark = pytest.mark.asyncio

_KEYRING = Keyring(active_version=2, keys_by_version={1: bytes(range(32)), 2: bytes(range(32, 64))})


@pytest.fixture(autouse=True)
async def _migrated(test_db_env: Settings):
    await apply_migrations()


@pytest.fixture
async def connection(test_db_env: Settings):
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT current_database()"))).scalar_one() == test_db_env.db_name
        try:
            yield conn
        finally:
            await conn.rollback()
    await engine.dispose()


async def _insert_user(
    connection: AsyncConnection, role: str = "listener", status: str = "active", key_version: int = 1
) -> uuid.UUID:
    user_id = uuid.uuid4()
    suffix = user_id.hex[:12]
    await connection.execute(
        text(
            "INSERT INTO app_user (id, username, email, display_name, password_hash, "
            "role, status, created_at, updated_at, subject_digest, digest_key_version) "
            "VALUES (:id, :username, :email, 'Reaplicar', "
            "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
            ":role, :status, now(), now(), sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), :key_version)"
        ),
        {"id": user_id, "username": f"reaplicar-{suffix}", "email": f"reaplicar-{suffix}@example.test",
         "role": role, "status": status, "key_version": key_version},
    )
    return user_id


async def _clear_owners(connection: AsyncConnection) -> None:
    """La base compartida puede tener un Owner; el indice unico no admite dos."""
    await connection.execute(text("UPDATE app_user SET role = 'admin' WHERE role = 'owner'"))


async def _seed_owner(connection: AsyncConnection) -> None:
    """Una base restaurada siempre tiene Owner; sin uno, el cierre del paso falla cerrado y no es lo que se prueba."""
    await _clear_owners(connection)
    await _insert_user(connection, role="owner")


async def _counter(connection: AsyncConnection) -> int:
    return (await connection.execute(text("SELECT journal_generation FROM security_journal_state"))).scalar_one()


async def _mirror_rows(connection: AsyncConnection) -> int:
    return (await connection.execute(text("SELECT count(*) FROM security_journal_entry"))).scalar_one()


async def _role_and_status(connection: AsyncConnection, user_id: uuid.UUID) -> tuple[str, str]:
    row = (await connection.execute(
        text("SELECT role, status FROM app_user WHERE id = :id"), {"id": user_id}
    )).one()
    return row.role, row.status


def _line(generation: int, kind: str, user_id: uuid.UUID, version: int, payload: dict) -> dict:
    return _line_with(_KEYRING, generation, kind, user_id, version, payload)


def _line_with(
    keyring: Keyring, generation: int, kind: str, user_id: uuid.UUID, version: int, payload: dict
) -> dict:
    return {
        "generation": generation,
        "kind": kind,
        "subject_digest": compute_subject_digest(keyring, user_id, key_version=version).hex(),
        "digest_key_version": version,
        "payload": payload,
    }


async def test_un_role_changed_posterior_al_contador_se_reaplica(connection: AsyncConnection) -> None:
    await _seed_owner(connection)
    user = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    lines = [_line(base + 1, "role_changed", user, 2, {"from": "admin", "to": "listener"})]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert await _role_and_status(connection, user) == ("listener", "active")
    assert result.roles_applied == 1


async def test_un_user_disabled_posterior_deja_disabled(connection: AsyncConnection) -> None:
    await _seed_owner(connection)
    user = await _insert_user(connection)
    base = await _counter(connection)
    lines = [_line(base + 1, "user_disabled", user, 1, {"via": "admin"})]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert await _role_and_status(connection, user) == ("listener", "disabled")
    assert result.statuses_applied == 1


async def test_lo_anterior_al_contador_no_se_reaplica(connection: AsyncConnection) -> None:
    await _seed_owner(connection)
    user = await _insert_user(connection)
    base = await _counter(connection)
    lines = [_line(base, "user_disabled", user, 1, {"via": "admin"})]

    await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert await _role_and_status(connection, user) == ("listener", "active")


async def test_el_traspaso_degrada_al_saliente_y_promueve_al_destino_sin_violar_el_indice(
    connection: AsyncConnection,
) -> None:
    await _clear_owners(connection)
    outgoing = await _insert_user(connection, role="owner")
    incoming = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    to_digest = compute_subject_digest(_KEYRING, incoming, key_version=2).hex()
    lines = [_line(base + 1, "owner_transferred", outgoing, 2, {"to_digest": to_digest})]

    await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert (await _role_and_status(connection, outgoing))[0] == "admin"
    assert (await _role_and_status(connection, incoming))[0] == "owner"


async def test_el_destino_con_otra_version_de_clave_que_la_del_sujeto_se_resuelve(
    connection: AsyncConnection,
) -> None:
    """Tras una rotacion las versiones divergen por diseño: el diario no dice la del destino."""
    await _clear_owners(connection)
    outgoing = await _insert_user(connection, role="owner")
    incoming = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    # Sujeto de la linea con la version 2; destino calculado con la 1.
    to_digest = compute_subject_digest(_KEYRING, incoming, key_version=1).hex()
    lines = [_line(base + 1, "owner_transferred", outgoing, 2, {"to_digest": to_digest})]

    await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert (await _role_and_status(connection, incoming))[0] == "owner"
    assert (await _role_and_status(connection, outgoing))[0] == "admin"


async def test_un_traspaso_cuyo_destino_no_existe_se_omite_entero_y_el_saliente_sigue_siendo_owner(
    connection: AsyncConnection,
) -> None:
    """Restaurar una copia anterior al alta del destino: media transferencia dejaria cero Owner en cada arranque."""
    await _clear_owners(connection)
    outgoing = await _insert_user(connection, role="owner")
    base = await _counter(connection)
    to_digest = compute_subject_digest(_KEYRING, uuid.uuid4(), key_version=2).hex()
    lines = [_line(base + 1, "owner_transferred", outgoing, 2, {"to_digest": to_digest})]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert (await _role_and_status(connection, outgoing))[0] == "owner"
    assert result.roles_applied == 0
    assert result.skipped_unknown_subject == 1


async def test_traspaso_a_destino_inexistente_con_el_owner_de_la_copia_resucitado_falla_cerrado_en_el_4b(
    connection: AsyncConnection,
) -> None:
    """ALTA-1, la interseccion: copia con X unico Owner; despues Y alta, X le traspasa y X se borra. Y no existe en la
    base restaurada y X esta resucitado: nada degrada a X, y la purga chocaria con ME008 en cada arranque."""
    await _clear_owners(connection)
    resurrected_owner = await _insert_user(connection, role="owner")
    base = await _counter(connection)
    to_digest = compute_subject_digest(_KEYRING, uuid.uuid4(), key_version=2).hex()
    lines = [_line(base + 1, "owner_transferred", resurrected_owner, 2, {"to_digest": to_digest})]

    with pytest.raises(ReapplyError, match="break-glass") as raised:
        await reapply_security_state(connection, _KEYRING, lines, frozenset({resurrected_owner}))

    assert str(resurrected_owner) not in str(raised.value)
    assert to_digest not in str(raised.value)


async def test_un_traspaso_cuyo_to_digest_no_casa_con_ningun_usuario_se_omite_entero(
    connection: AsyncConnection,
) -> None:
    """El `to_digest` esta fabricado con una version de clave ajena al llavero, asi que no casa con ningun usuario:
    el traspaso se omite entero (tampoco se aplica la mitad que si se resolveria). El destino esta almacenado con la
    version por omision; un destino almacenado con una version ausente del llavero haria fallar cerrado la guarda
    global del paso 4b antes de llegar aqui (ver la prueba siguiente)."""
    await _clear_owners(connection)
    outgoing = await _insert_user(connection, role="owner")
    incoming = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    other_keyring = Keyring(active_version=3, keys_by_version={3: bytes(range(64, 96))})
    to_digest = compute_subject_digest(other_keyring, incoming, key_version=3).hex()
    lines = [_line(base + 1, "owner_transferred", outgoing, 2, {"to_digest": to_digest})]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert (await _role_and_status(connection, outgoing))[0] == "owner"
    assert (await _role_and_status(connection, incoming))[0] == "admin"
    assert result.roles_applied == 0
    assert result.skipped_unknown_subject == 1


async def test_un_usuario_con_version_de_clave_ausente_del_llavero_hace_fallar_el_paso_aunque_la_linea_sea_impecable(
    connection: AsyncConnection,
) -> None:
    """Ese usuario no puede casar nunca: "no se resuelve" seria ambiguo y las omisiones, silenciosas."""
    await _seed_owner(connection)
    stranger = await _insert_user(connection, key_version=3)
    survivor = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    lines = [_line(base + 1, "role_changed", survivor, 2, {"from": "admin", "to": "listener"})]

    with pytest.raises(ReapplyError) as raised:
        await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert str(stranger) not in str(raised.value)
    assert stranger.hex not in str(raised.value)
    assert await _role_and_status(connection, survivor) == ("admin", "active")


async def test_una_cuenta_sin_digest_falla_cerrado_con_su_propio_error_y_no_como_version_ausente(
    connection: AsyncConnection,
) -> None:
    """BAJA-10: el relleno de digests no ha corrido; no es lo mismo que un llavero sin la version."""
    user = await _insert_user(connection)
    # Los disparadores de M24a N3 impiden hoy crear o dejar una cuenta sin digest (existian filas anteriores a 0055).
    # Se apagan solo dentro de esta transaccion, que se deshace siempre, para reproducir ese estado heredado.
    await connection.execute(text("ALTER TABLE app_user DISABLE TRIGGER USER"))
    await connection.execute(
        text("UPDATE app_user SET subject_digest = NULL, digest_key_version = NULL WHERE id = :id"), {"id": user}
    )

    with pytest.raises(ReapplyError, match="relleno de digests"):
        await reapply_security_state(connection, _KEYRING, [], frozenset())


async def test_un_sujeto_inexistente_se_omite_y_se_cuenta(connection: AsyncConnection) -> None:
    await _seed_owner(connection)
    survivor = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    lines = [
        _line(base + 1, "user_disabled", uuid.uuid4(), 2, {"via": "admin"}),
        _line(base + 2, "role_changed", survivor, 2, {"from": "admin", "to": "listener"}),
    ]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert result.skipped_unknown_subject == 1
    assert (await _role_and_status(connection, survivor))[0] == "listener"


async def test_una_version_de_clave_que_el_llavero_no_tiene_falla_cerrado_y_no_se_omite(
    connection: AsyncConnection,
) -> None:
    """Sin la clave no se distingue un usuario borrado de uno vivo: omitirla lo dejaria activo en silencio."""
    await _seed_owner(connection)
    victim = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    # Un llavero de otro dia, con una version 3 que el de la restauracion no tiene.
    other_keyring = Keyring(active_version=3, keys_by_version={3: bytes(range(64, 96))})
    lines = [_line_with(other_keyring, base + 1, "user_disabled", victim, 3, {"via": "admin"})]

    with pytest.raises(ReapplyError) as raised:
        await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert str(victim) not in str(raised.value)
    assert victim.hex not in str(raised.value)
    assert await _role_and_status(connection, victim) == ("admin", "active")


async def test_una_identidad_resucitada_no_recibe_estado_pero_si_se_la_degrada(
    connection: AsyncConnection,
) -> None:
    await _clear_owners(connection)
    resurrected = await _insert_user(connection, role="owner", status="disabled")
    base = await _counter(connection)
    lines = [
        _line(base + 1, "user_enabled", resurrected, 2, {"via": "admin"}),
        _line(base + 2, "role_changed", resurrected, 2, {"from": "owner", "to": "admin"}),
    ]
    bystander = await _insert_user(connection, role="admin")
    to_digest = compute_subject_digest(_KEYRING, bystander, key_version=2).hex()
    lines.append(_line(base + 3, "owner_transferred", resurrected, 2, {"to_digest": to_digest}))

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset({resurrected}))

    assert await _role_and_status(connection, resurrected) == ("admin", "disabled")
    assert (await _role_and_status(connection, bystander))[0] == "owner"
    assert result.skipped_resurrected == 1


async def test_falla_cerrado_si_no_queda_ningun_owner(connection: AsyncConnection) -> None:
    await _clear_owners(connection)
    only_owner = await _insert_user(connection, role="owner")
    base = await _counter(connection)
    lines = [_line(base + 1, "role_changed", only_owner, 2, {"from": "owner", "to": "listener"})]

    with pytest.raises(ReapplyError):
        await reapply_security_state(connection, _KEYRING, lines, frozenset())


async def test_desactivar_a_c_y_despues_traspasarle_la_propiedad_falla_cerrado_en_vez_de_dejar_un_owner_desactivado(
    connection: AsyncConnection,
) -> None:
    """`write_role` solo toca `role`: el traspaso a un C ya desactivado dejaba la instancia sin Owner utilizable."""
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner")
    user_c = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    to_c = compute_subject_digest(_KEYRING, user_c, key_version=2).hex()
    lines = [
        _line(base + 1, "user_disabled", user_c, 2, {"via": "admin"}),
        _line(base + 2, "owner_transferred", user_a, 2, {"to_digest": to_c}),
    ]

    with pytest.raises(ReapplyError, match="desactivado") as raised:
        await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert "break-glass" in str(raised.value)
    assert str(user_c) not in str(raised.value)


async def test_un_user_disabled_sobre_el_unico_owner_sin_traspasos_falla_cerrado(
    connection: AsyncConnection,
) -> None:
    await _clear_owners(connection)
    only_owner = await _insert_user(connection, role="owner")
    base = await _counter(connection)
    lines = [_line(base + 1, "user_disabled", only_owner, 2, {"via": "admin"})]

    with pytest.raises(ReapplyError, match="desactivado") as raised:
        await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert "break-glass" in str(raised.value)
    assert str(only_owner) not in str(raised.value)


async def test_la_ausencia_de_owner_y_la_de_un_owner_activo_se_distinguen_en_el_mensaje(
    connection: AsyncConnection,
) -> None:
    await _clear_owners(connection)
    only_owner = await _insert_user(connection, role="owner")
    base = await _counter(connection)
    lines = [_line(base + 1, "role_changed", only_owner, 2, {"from": "owner", "to": "listener"})]

    with pytest.raises(ReapplyError, match="ningún Owner|ningun Owner") as raised:
        await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert "desactivado" not in str(raised.value)


async def test_cadena_de_traspasos_con_el_intermedio_resucitado_deja_un_unico_owner_y_es_c(
    connection: AsyncConnection,
) -> None:
    """A->B, B->C, borrado de B: el traspaso a B se omite; el de B->C no puede dejar a A como Owner a la vez."""
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner")
    user_b = await _insert_user(connection, role="admin")
    user_c = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    to_b = compute_subject_digest(_KEYRING, user_b, key_version=2).hex()
    to_c = compute_subject_digest(_KEYRING, user_c, key_version=2).hex()
    lines = [
        _line(base + 1, "owner_transferred", user_a, 2, {"to_digest": to_b}),
        _line(base + 2, "owner_transferred", user_b, 2, {"to_digest": to_c}),
        _line(base + 3, "user_deleted", user_b, 2, {}),
    ]

    await reapply_security_state(connection, _KEYRING, lines, frozenset({user_b}))

    assert (await _role_and_status(connection, user_c))[0] == "owner"
    assert (await _role_and_status(connection, user_a))[0] != "owner"


async def test_traspaso_omitido_y_despues_role_changed_del_saliente_no_deja_la_instancia_sin_owner(
    connection: AsyncConnection,
) -> None:
    """B no existe en la copia: el traspaso se omite entero y A sigue siendo Owner; el diario no puede dejar cero."""
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner")
    base = await _counter(connection)
    to_b = compute_subject_digest(_KEYRING, uuid.uuid4(), key_version=2).hex()
    lines = [
        _line(base + 1, "owner_transferred", user_a, 2, {"to_digest": to_b}),
        _line(base + 2, "role_changed", user_a, 2, {"from": "owner", "to": "listener"}),
    ]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert (await _role_and_status(connection, user_a))[0] == "owner"
    # El traspaso omitido por sujeto ausente y el `role_changed` retenido por Owner protegido NO se confunden.
    assert result.skipped_unknown_subject == 1
    assert result.skipped_protected_owner == 1
    assert result.roles_applied == 0


async def test_traspaso_omitido_y_despues_user_disabled_del_saliente_arranca(
    connection: AsyncConnection,
) -> None:
    """Variante informativa: el tipo real del diario es `user_disabled` (no existe `account_disabled`)."""
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner")
    base = await _counter(connection)
    to_b = compute_subject_digest(_KEYRING, uuid.uuid4(), key_version=2).hex()
    lines = [
        _line(base + 1, "owner_transferred", user_a, 2, {"to_digest": to_b}),
        _line(base + 2, "user_disabled", user_a, 2, {"via": "admin"}),
    ]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    # El par completo: un Owner desactivado no se autentica y permissions.py impide a cualquiera reactivarlo (H-A).
    assert await _role_and_status(connection, user_a) == ("owner", "active")
    assert result.skipped_protected_owner == 1
    assert result.skipped_unknown_subject == 1
    assert result.statuses_applied == 0


async def test_traspaso_omitido_y_despues_diff_de_permisos_del_saliente_no_toca_al_owner(
    connection: AsyncConnection,
) -> None:
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner")
    base = await _counter(connection)
    to_b = compute_subject_digest(_KEYRING, uuid.uuid4(), key_version=2).hex()
    lines = [
        _line(base + 1, "owner_transferred", user_a, 2, {"to_digest": to_b}),
        _line(base + 2, "permissions_changed", user_a, 2, {"revoked": [_PERM_A], "restored": []}),
    ]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert result.skipped_protected_owner == 1
    assert result.skipped_unknown_subject == 1
    assert result.permission_diffs_applied == 0


async def test_alta1_una_activacion_nunca_se_omite_y_el_destino_desactivado_acaba_owner_activo(
    connection: AsyncConnection,
) -> None:
    """C esta desactivado en la copia; el diario lo activa (g+1) y despues le traspasa la propiedad (g+2)."""
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner")
    user_c = await _insert_user(connection, role="admin", status="disabled")
    base = await _counter(connection)
    to_c = compute_subject_digest(_KEYRING, user_c, key_version=2).hex()
    lines = [
        _line(base + 1, "user_enabled", user_c, 2, {"via": "admin"}),
        _line(base + 2, "owner_transferred", user_a, 2, {"to_digest": to_c}),
    ]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert await _role_and_status(connection, user_c) == ("owner", "active")
    assert result.skipped_protected_owner == 0


async def test_alta1_nunca_se_omite_una_activacion_del_owner_protegido_aunque_sea_posterior(
    connection: AsyncConnection,
) -> None:
    """Traspaso omitido (destino inexistente): el Owner de la base esta protegido en todo, pero activar solo mejora."""
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner", status="disabled")
    base = await _counter(connection)
    to_b = compute_subject_digest(_KEYRING, uuid.uuid4(), key_version=2).hex()
    lines = [
        _line(base + 1, "owner_transferred", user_a, 2, {"to_digest": to_b}),
        _line(base + 2, "user_enabled", user_a, 2, {"via": "admin"}),
    ]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert await _role_and_status(connection, user_a) == ("owner", "active")
    assert result.statuses_applied == 1
    assert result.skipped_protected_owner == 0


async def test_alta1_un_role_changed_anterior_al_traspaso_no_incrementa_el_contador_de_retenciones(
    connection: AsyncConnection,
) -> None:
    """Flujo normal: C pasa de listener a admin y despues recibe la propiedad. No se retuvo nada contra el diario."""
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner")
    user_c = await _insert_user(connection, role="listener")
    base = await _counter(connection)
    to_c = compute_subject_digest(_KEYRING, user_c, key_version=2).hex()
    lines = [
        _line(base + 1, "role_changed", user_c, 2, {"from": "listener", "to": "admin"}),
        _line(base + 2, "owner_transferred", user_a, 2, {"to_digest": to_c}),
    ]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert await _role_and_status(connection, user_c) == ("owner", "active")
    assert (await _role_and_status(connection, user_a))[0] != "owner"
    assert result.skipped_protected_owner == 0


async def test_regresion_alta1_a_cede_a_b_b_asciende_a_c_y_b_cede_a_c_deja_a_c_como_owner(
    connection: AsyncConnection,
) -> None:
    """Forma normal de un traspaso (el destino debe ser admin): el ascenso de C cae ENTRE los dos traspasos."""
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner")
    user_b = await _insert_user(connection, role="admin")
    user_c = await _insert_user(connection, role="listener")
    base = await _counter(connection)
    to_b = compute_subject_digest(_KEYRING, user_b, key_version=2).hex()
    to_c = compute_subject_digest(_KEYRING, user_c, key_version=2).hex()
    lines = [
        _line(base + 1, "owner_transferred", user_a, 2, {"to_digest": to_b}),
        _line(base + 2, "role_changed", user_c, 2, {"from": "listener", "to": "admin"}),
        _line(base + 3, "owner_transferred", user_b, 2, {"to_digest": to_c}),
    ]

    await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert await _role_and_status(connection, user_c) == ("owner", "active")
    assert (await _role_and_status(connection, user_a))[0] != "owner"
    assert (await _role_and_status(connection, user_b))[0] != "owner"


async def test_un_owner_desactivado_heredado_de_la_copia_no_bloquea_una_linea_de_estado_sobre_otro_usuario(
    connection: AsyncConnection,
) -> None:
    """El invariante final solo juzga al Owner que este paso toco; un estado heredado de la copia no lo causo."""
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner", status="disabled")
    user_b = await _insert_user(connection, role="listener")
    base = await _counter(connection)
    lines = [_line(base + 1, "user_disabled", user_b, 2, {"via": "admin"})]

    await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert await _role_and_status(connection, user_b) == ("listener", "disabled")
    assert await _role_and_status(connection, user_a) == ("owner", "disabled")


async def test_regresion_alta1_a_cede_a_c_degradan_a_a_y_c_se_la_devuelve_deja_a_a_como_owner(
    connection: AsyncConnection,
) -> None:
    """El Owner final es A, que ya lo es en la base: el `role_changed` de A entre los traspasos se aplica igualmente."""
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner")
    user_c = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    to_a = compute_subject_digest(_KEYRING, user_a, key_version=2).hex()
    to_c = compute_subject_digest(_KEYRING, user_c, key_version=2).hex()
    lines = [
        _line(base + 1, "owner_transferred", user_a, 2, {"to_digest": to_c}),
        _line(base + 2, "role_changed", user_a, 2, {"from": "admin", "to": "listener"}),
        _line(base + 3, "owner_transferred", user_c, 2, {"to_digest": to_a}),
    ]

    await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert await _role_and_status(connection, user_a) == ("owner", "active")
    assert (await _role_and_status(connection, user_c))[0] != "owner"


async def test_media2_una_version_de_clave_ausente_en_un_traspaso_no_se_diagnostica_como_diario_forjado(
    connection: AsyncConnection,
) -> None:
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner")
    user_c = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    other_keyring = Keyring(active_version=3, keys_by_version={3: bytes(range(64, 96))})
    to_c = compute_subject_digest(_KEYRING, user_c, key_version=2).hex()
    lines = [_line_with(other_keyring, base + 1, "owner_transferred", user_a, 3, {"to_digest": to_c})]

    with pytest.raises(ReapplyError) as raised:
        await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert "version de clave" in str(raised.value)
    assert "desde quien no era el Owner" not in str(raised.value)


async def test_cadena_incoherente_a_b_y_luego_c_d_falla_cerrado_y_d_no_es_owner(
    connection: AsyncConnection,
) -> None:
    """C nunca fue Owner: A->B y C->D no es una cadena. Un to_digest forjado no basta para nombrar un Owner (H-B)."""
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner")
    user_b = await _insert_user(connection, role="admin")
    user_c = await _insert_user(connection, role="admin")
    user_d = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    to_b = compute_subject_digest(_KEYRING, user_b, key_version=2).hex()
    to_d = compute_subject_digest(_KEYRING, user_d, key_version=2).hex()
    lines = [
        _line(base + 1, "owner_transferred", user_a, 2, {"to_digest": to_b}),
        _line(base + 2, "owner_transferred", user_c, 2, {"to_digest": to_d}),
    ]

    with pytest.raises(ReapplyError) as raised:
        await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert str(user_d) not in str(raised.value)
    assert (await _role_and_status(connection, user_d))[0] != "owner"


async def test_cadena_coherente_con_un_intermedio_inexistente_en_la_base_no_se_rompe(
    connection: AsyncConnection,
) -> None:
    """A->X (X no existe) y X->C: la continuidad se comprueba en digests, asi que X ausente no rompe la cadena."""
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner")
    user_c = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    missing = uuid.uuid4()
    to_x = compute_subject_digest(_KEYRING, missing, key_version=2).hex()
    to_c = compute_subject_digest(_KEYRING, user_c, key_version=2).hex()
    lines = [
        _line(base + 1, "owner_transferred", user_a, 2, {"to_digest": to_x}),
        _line(base + 2, "owner_transferred", missing, 2, {"to_digest": to_c}),
    ]

    await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert (await _role_and_status(connection, user_c))[0] == "owner"


async def test_a2_cadena_o_a_x_con_x_ausente_falla_cerrado_y_a_no_es_owner(connection: AsyncConnection) -> None:
    """A-2: el diario dice que A dejo de ser Owner. Promoverlo como retroceso lo dejaria Owner contra el diario."""
    await _clear_owners(connection)
    user_o = await _insert_user(connection, role="owner")
    user_a = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    missing = uuid.uuid4()
    to_a = compute_subject_digest(_KEYRING, user_a, key_version=2).hex()
    to_x = compute_subject_digest(_KEYRING, missing, key_version=2).hex()
    lines = [
        _line(base + 1, "owner_transferred", user_o, 2, {"to_digest": to_a}),
        _line(base + 2, "owner_transferred", user_a, 2, {"to_digest": to_x}),
    ]

    with pytest.raises(ReapplyError, match="break-glass") as raised:
        await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert str(user_a) not in str(raised.value)
    assert (await _role_and_status(connection, user_a))[0] != "owner"


async def test_a2_cadena_o_a_x_con_x_resucitado_falla_cerrado_y_a_no_es_owner(connection: AsyncConnection) -> None:
    await _clear_owners(connection)
    user_o = await _insert_user(connection, role="owner")
    user_a = await _insert_user(connection, role="admin")
    user_x = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    to_a = compute_subject_digest(_KEYRING, user_a, key_version=2).hex()
    to_x = compute_subject_digest(_KEYRING, user_x, key_version=2).hex()
    lines = [
        _line(base + 1, "owner_transferred", user_o, 2, {"to_digest": to_a}),
        _line(base + 2, "owner_transferred", user_a, 2, {"to_digest": to_x}),
    ]

    with pytest.raises(ReapplyError, match="break-glass"):
        await reapply_security_state(connection, _KEYRING, lines, frozenset({user_x}))

    assert (await _role_and_status(connection, user_a))[0] != "owner"


async def test_a3_sin_owner_en_la_base_un_traspaso_no_se_acepta_a_ciegas(connection: AsyncConnection) -> None:
    """A-3: sin Owner en la base el primer salto no se podia validar y una linea con un to_digest arbitrario promovia."""
    await _clear_owners(connection)
    user_b = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    to_b = compute_subject_digest(_KEYRING, user_b, key_version=2).hex()
    lines = [_line(base + 1, "owner_transferred", uuid.uuid4(), 2, {"to_digest": to_b})]

    with pytest.raises(ReapplyError):
        await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert (await _role_and_status(connection, user_b))[0] != "owner"


#: El unico permiso retirable (`REVOCABLE_PERMISSIONS`); el plan rechaza cualquier otro en una linea del diario.
_PERM_A = "downloads.request"


async def _revoked(connection: AsyncConnection, user_id: uuid.UUID) -> set[str]:
    rows = await connection.execute(
        text("SELECT permission FROM user_permission_grant WHERE user_id = :id AND granted = false"),
        {"id": user_id},
    )
    return {row.permission for row in rows}


async def _revoke_in_db(connection: AsyncConnection, user_id: uuid.UUID, *permissions: str) -> None:
    for permission in permissions:
        await connection.execute(
            text("INSERT INTO user_permission_grant (user_id, permission, created_at) VALUES (:id, :p, now())"),
            {"id": user_id, "p": permission},
        )


async def test_un_permissions_changed_posterior_restituye_un_permiso_retirado(connection: AsyncConnection) -> None:
    await _seed_owner(connection)
    user = await _insert_user(connection)
    await _revoke_in_db(connection, user, _PERM_A)
    base = await _counter(connection)
    lines = [_line(base + 1, "permissions_changed", user, 2, {"revoked": [], "restored": [_PERM_A]})]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert await _revoked(connection, user) == set()
    assert result.permission_diffs_applied == 1


async def test_un_permissions_changed_posterior_retira_un_permiso(connection: AsyncConnection) -> None:
    await _seed_owner(connection)
    user = await _insert_user(connection)
    base = await _counter(connection)
    lines = [_line(base + 1, "permissions_changed", user, 1, {"revoked": [_PERM_A], "restored": []})]

    await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert await _revoked(connection, user) == {_PERM_A}


async def test_dos_diferencias_se_aplican_en_orden_de_generacion_no_en_orden_de_lista(
    connection: AsyncConnection,
) -> None:
    """Con un unico permiso retirable, lo que distingue es el orden: retirar y luego devolver deja el permiso vigente."""
    await _seed_owner(connection)
    user = await _insert_user(connection)
    base = await _counter(connection)
    lines = [
        _line(base + 2, "permissions_changed", user, 2, {"revoked": [], "restored": [_PERM_A]}),
        _line(base + 1, "permissions_changed", user, 2, {"revoked": [_PERM_A], "restored": []}),
    ]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert result.permission_diffs_applied == 2
    assert await _revoked(connection, user) == set()


async def test_un_permiso_desconocido_falla_cerrado_sin_datos_personales(connection: AsyncConnection) -> None:
    await _seed_owner(connection)
    user = await _insert_user(connection)
    base = await _counter(connection)
    forged = "no.existe.nunca\n" + "ab" * 32
    lines = [_line(base + 1, "permissions_changed", user, 2, {"revoked": [forged], "restored": []})]

    with pytest.raises(JournalReconciliationError) as raised:
        await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert str(user) not in str(raised.value)
    assert "no.existe.nunca" not in str(raised.value)
    assert "ab" * 32 not in str(raised.value)


async def test_una_identidad_resucitada_no_recibe_permisos(connection: AsyncConnection) -> None:
    await _seed_owner(connection)
    resurrected = await _insert_user(connection)
    base = await _counter(connection)
    lines = [_line(base + 1, "permissions_changed", resurrected, 2, {"revoked": [_PERM_A], "restored": []})]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset({resurrected}))

    assert await _revoked(connection, resurrected) == set()
    assert result.skipped_resurrected == 1 and result.permission_diffs_applied == 0


async def test_las_diferencias_de_permisos_no_escriben_en_el_diario(connection: AsyncConnection) -> None:
    await _seed_owner(connection)
    user = await _insert_user(connection)
    base = await _counter(connection)
    mirror_before = await _mirror_rows(connection)
    lines = [_line(base + 1, "permissions_changed", user, 2, {"revoked": [_PERM_A], "restored": []})]

    await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert await _counter(connection) == base
    assert await _mirror_rows(connection) == mirror_before


async def test_un_permissions_changed_forjado_que_retira_lo_exclusivo_del_owner_falla_cerrado_sin_traspasos(
    connection: AsyncConnection,
) -> None:
    """Melora no escribe esa linea nunca (`check_permission_changes`): la rechaza el plan, antes de tocar la base."""
    await _clear_owners(connection)
    only_owner = await _insert_user(connection, role="owner")
    base = await _counter(connection)
    lines = [_line(base + 1, "permissions_changed", only_owner, 2, {"revoked": ["owner.transfer"], "restored": []})]

    with pytest.raises(JournalReconciliationError, match="no retirable") as raised:
        await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert str(only_owner) not in str(raised.value)
    assert await _revoked(connection, only_owner) == set()


async def test_un_destino_con_lo_exclusivo_retirado_en_la_copia_falla_cerrado_y_no_deja_nada_escrito(
    connection: AsyncConnection,
) -> None:
    """Tercera mitad del invariante final: la retirada viene de la base restaurada, no de una linea del diario.

    El plan no la ve (no hay `permissions_changed`); solo el traspaso hace que el paso toque al destino y lo juzgue.
    El paso real corre en `engine.begin()`, asi que un fallo revierte: aqui se reproduce con un savepoint, que
    conserva la siembra y deshace lo que escribio el paso.
    """
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner")
    user_c = await _insert_user(connection, role="admin")
    await _revoke_in_db(connection, user_c, "owner.transfer")
    base = await _counter(connection)
    to_c = compute_subject_digest(_KEYRING, user_c, key_version=2).hex()
    lines = [_line(base + 1, "owner_transferred", user_a, 2, {"to_digest": to_c})]

    with pytest.raises(ReapplyError, match="no conserva los permisos") as raised:
        async with connection.begin_nested():
            await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert "break-glass" in str(raised.value)
    assert str(user_c) not in str(raised.value)
    assert user_c.hex not in str(raised.value)
    assert str(user_a) not in str(raised.value)
    assert await _role_and_status(connection, user_a) == ("owner", "active")
    assert await _role_and_status(connection, user_c) == ("admin", "active")
    assert await _revoked(connection, user_c) == {"owner.transfer"}


async def test_retirar_a_un_owner_un_permiso_no_exclusivo_se_aplica_y_no_bloquea(
    connection: AsyncConnection,
) -> None:
    await _clear_owners(connection)
    only_owner = await _insert_user(connection, role="owner")
    base = await _counter(connection)
    lines = [_line(base + 1, "permissions_changed", only_owner, 2, {"revoked": [_PERM_A], "restored": []})]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert result.permission_diffs_applied == 1
    assert await _revoked(connection, only_owner) == {_PERM_A}


async def test_un_destino_que_recibe_la_retirada_de_lo_exclusivo_antes_del_traspaso_falla_cerrado(
    connection: AsyncConnection,
) -> None:
    """Antes cazaba el invariante final; ahora el plan rechaza la linea forjada antes de aplicar el traspaso."""
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner")
    user_c = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    to_c = compute_subject_digest(_KEYRING, user_c, key_version=2).hex()
    lines = [
        _line(base + 1, "permissions_changed", user_c, 2, {"revoked": ["owner.transfer"], "restored": []}),
        _line(base + 2, "owner_transferred", user_a, 2, {"to_digest": to_c}),
    ]

    with pytest.raises(JournalReconciliationError, match="no retirable"):
        await reapply_security_state(connection, _KEYRING, lines, frozenset())


async def test_frontera_de_la_ventana_una_entrada_en_la_generacion_inmediatamente_posterior_al_traspaso_se_omite(
    connection: AsyncConnection,
) -> None:
    """`generation > protected_after_generation`: la entrada en g+1 del traspaso esta del lado que se omite."""
    await _clear_owners(connection)
    user_a = await _insert_user(connection, role="owner")
    user_c = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    to_c = compute_subject_digest(_KEYRING, user_c, key_version=2).hex()
    lines = [
        _line(base + 1, "owner_transferred", user_a, 2, {"to_digest": to_c}),
        _line(base + 2, "role_changed", user_c, 2, {"from": "owner", "to": "listener"}),
    ]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert await _role_and_status(connection, user_c) == ("owner", "active")
    assert result.skipped_protected_owner == 1


async def test_no_escribe_en_el_diario(connection: AsyncConnection) -> None:
    """Reutilizar el servicio completo movería el espejo y el paso 8 fallaria cerrado."""
    await _clear_owners(connection)
    owner = await _insert_user(connection, role="owner")
    other = await _insert_user(connection, role="admin")
    base = await _counter(connection)
    mirror_before = await _mirror_rows(connection)
    lines = [
        _line(base + 1, "user_disabled", other, 2, {"via": "admin"}),
        _line(base + 2, "role_changed", other, 2, {"from": "admin", "to": "listener"}),
        _line(base + 3, "user_enabled", owner, 2, {"via": "admin"}),
    ]

    result = await reapply_security_state(connection, _KEYRING, lines, frozenset())

    assert result.statuses_applied + result.roles_applied == 3
    assert await _counter(connection) == base
    assert await _mirror_rows(connection) == mirror_before
