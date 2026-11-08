"""Ataca de verdad las guardas *append-only* de `audit_event`.

ADR-0006 §13.6 promete que **la aplicación no puede alterar ni borrar su propio
rastro**. Hasta ahora esa promesa se había leído, nunca ejecutado: la auditoría
de M5b intentó levantar un PostgreSQL de usar y tirar para atacarla y Windows le
negó los puertos, así que devolvió BLOCK con los hallazgos marcados como
inferidos.

Esto los ejecuta, contra `melora_ci` y con los roles reales. Cada ataque imprime
si **pasó** (la promesa no se cumple) o si **fue rechazado**.

    MELORA_DB_NAME=melora_ci .venv/Scripts/python.exe scripts/attack_audit_triggers.py
"""

from __future__ import annotations

import asyncio
import secrets
import sys
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.platform.config import load_settings

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

ROTOS: list[str] = []


def resultado(nombre: str, *, paso: bool, esperado_paso: bool, detalle: str = "") -> None:
    """`paso` = la sentencia se ejecutó sin que la base la rechazara."""
    ok = paso is esperado_paso
    if ok:
        veredicto = "ACEPTADO (correcto)" if paso else "RECHAZADO (correcto)"
        print(f"  OK    {nombre}: {veredicto}")
    else:
        veredicto = "PASÓ y no debía" if paso else "fue rechazado y debía pasar"
        print(f"  ROTO  {nombre}: {veredicto} {detalle}")
        ROTOS.append(nombre)


async def _intentar(engine, sql: str, params: dict | None = None) -> tuple[bool, str]:
    """Ejecuta y dice si la base lo aceptó, sin dejar la transacción abierta."""
    try:
        async with engine.connect() as c:
            async with c.begin():
                await c.execute(text(sql), params or {})
        return True, ""
    except Exception as exc:  # noqa: BLE001 -- aquí el fallo es el resultado
        return False, type(exc).__name__


def _pseudonimo() -> str:
    return "deleted-user:" + "".join(secrets.choice(_CROCKFORD) for _ in range(26))


_PREFIJO_USUARIO = "atkdel-"
_ME_FALTA_ENTRADA = "ME009"
_SIN_PRIVILEGIO = "42501"

_INSERTAR_USUARIO = text(
    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
    "created_at, updated_at, subject_digest, digest_key_version) VALUES (:id, :username, "
    ":username || '@x.test', 'S', "
    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', 'listener', 'active', "
    "now(), now(), sha256(convert_to(:seed, 'UTF8')), 1)"
)
_INSERTAR_BORRADO = text(
    "INSERT INTO audit_event (id, action, outcome, actor_kind, actor_user_id, actor_session_id, "
    "target_user_id, change_summary) VALUES (gen_random_uuid(), 'users.delete', 'succeeded', "
    ":kind, :actor, :session, :target, '{}'::jsonb)"
)
_LLAMAR_BORRADO = text("SELECT * FROM public.delete_user_account(:target, :pseudonym)")


def _sqlstate(exc: Exception) -> str | None:
    original = getattr(exc, "orig", None)
    for candidato in (original, getattr(original, "__cause__", None)):
        estado = getattr(candidato, "sqlstate", None)
        if estado:
            return str(estado)
    return None


async def _transaccion(engine, pasos) -> tuple[bool, str | None]:
    """Una transaccion propia: `pasos(conexion)`; devuelve (acepto, sqlstate del rechazo)."""
    try:
        async with engine.connect() as c:
            async with c.begin():
                await pasos(c)
        return True, None
    except Exception as exc:  # noqa: BLE001 -- aqui el fallo es el resultado
        return False, _sqlstate(exc) or type(exc).__name__


def _motivo(nombre: str, estado: str | None, esperado: str) -> None:
    """Que lo rechace la guarda que toca y no otra cosa (p. ej. un error de mi propia sentencia)."""
    if estado == esperado:
        print(f"        motivo {estado} (correcto)")
    else:
        print(f"  ROTO  {nombre}: rechazado por {estado}, se esperaba {esperado}")
        ROTOS.append(nombre + " (motivo)")


async def _sembrar_usuario(owner) -> uuid.UUID:
    identificador = uuid.uuid4()
    async with owner.connect() as c:
        async with c.begin():
            await c.execute(
                _INSERTAR_USUARIO,
                {
                    "id": identificador,
                    "username": _PREFIJO_USUARIO + identificador.hex[:12],
                    "seed": str(identificador),
                },
            )
    return identificador


async def _limpiar_borrado(owner) -> None:
    async with owner.connect() as c:
        async with c.begin():
            await c.execute(text("TRUNCATE audit_event, user_tombstone, security_journal_entry"))
            await c.execute(
                text("DELETE FROM app_user WHERE username LIKE :p"), {"p": _PREFIJO_USUARIO + "%"}
            )


async def _escribir_borrado(c, objetivo, *, kind: str = "user") -> None:
    es_usuario = kind == "user"
    await c.execute(
        _INSERTAR_BORRADO,
        {
            "kind": kind,
            "actor": objetivo if es_usuario else None,
            "session": uuid.uuid4() if es_usuario else None,
            "target": objetivo,
        },
    )


async def _llamar_borrado(c, objetivo) -> None:
    await c.execute(_LLAMAR_BORRADO, {"target": objetivo, "pseudonym": _pseudonimo()})


async def _atacar_borrado_de_cuentas(owner, app, worker) -> None:
    """M24a-5: `public.delete_user_account` (0064) solo borra con una entrada `users.delete` en la misma tx."""
    print("\n== M24a-5: borrado de cuentas (delete_user_account) ==")
    await _limpiar_borrado(owner)
    x = await _sembrar_usuario(owner)
    y = await _sembrar_usuario(owner)

    async def sin_entrada(c):
        await _llamar_borrado(c, x)

    paso, estado = await _transaccion(app, sin_entrada)
    resultado("app llama a la funcion sin entrada users.delete", paso=paso, esperado_paso=False)
    if not paso:
        _motivo("app llama a la funcion sin entrada users.delete", estado, _ME_FALTA_ENTRADA)

    async def entrada_de_sistema(c):
        await _escribir_borrado(c, x, kind="system")
        await _llamar_borrado(c, x)

    paso, estado = await _transaccion(app, entrada_de_sistema)
    resultado("app usa una entrada actor_kind=system", paso=paso, esperado_paso=False)
    if not paso:
        _motivo("app usa una entrada actor_kind=system", estado, _ME_FALTA_ENTRADA)

    async def solo_entrada(c):
        await _escribir_borrado(c, x)

    async def solo_llamada(c):
        await _llamar_borrado(c, x)

    paso_entrada, _ = await _transaccion(app, solo_entrada)
    paso, estado = await _transaccion(app, solo_llamada)
    resultado(
        "entrada confirmada en otra transaccion",
        paso=paso,
        esperado_paso=False,
        detalle=f"(entrada escrita: {paso_entrada})",
    )
    if not paso:
        _motivo("entrada confirmada en otra transaccion", estado, _ME_FALTA_ENTRADA)

    async def entrada_de_x_llamada_sobre_y(c):
        await _escribir_borrado(c, x)
        await _llamar_borrado(c, y)

    paso, estado = await _transaccion(app, entrada_de_x_llamada_sobre_y)
    resultado("entrada valida sobre X, llamada sobre Y", paso=paso, esperado_paso=False)
    if not paso:
        _motivo("entrada valida sobre X, llamada sobre Y", estado, _ME_FALTA_ENTRADA)

    async def tabla_sombra(c):
        await c.execute(text("CREATE TEMP TABLE audit_event (id uuid)"))

    paso, estado = await _transaccion(app, tabla_sombra)
    resultado("app crea una tabla temporal sombra audit_event", paso=paso, esperado_paso=False)
    if not paso:
        _motivo("app crea una tabla temporal sombra audit_event", estado, _SIN_PRIVILEGIO)

    async def worker_llama(c):
        await _llamar_borrado(c, x)

    paso, estado = await _transaccion(worker, worker_llama)
    resultado("worker llama a la funcion", paso=paso, esperado_paso=False)
    if not paso:
        _motivo("worker llama a la funcion", estado, _SIN_PRIVILEGIO)

    # Firma real, para que el rechazo sea por propiedad y no por un desajuste de firma o de tipo.
    async with owner.connect() as c:
        fila = (
            await c.execute(
                text(
                    "SELECT pg_get_function_arguments(p.oid), pg_get_function_result(p.oid) "
                    "FROM pg_proc p WHERE p.oid = 'public.delete_user_account(uuid, text)'::regprocedure"
                )
            )
        ).one()
    argumentos, retorno = fila

    async def reemplazar(c):
        await c.execute(
            text(
                f"CREATE OR REPLACE FUNCTION public.delete_user_account({argumentos}) "
                f"RETURNS {retorno} LANGUAGE sql AS $$ SELECT NULL $$"
            )
        )

    paso, estado = await _transaccion(app, reemplazar)
    resultado("app hace CREATE OR REPLACE de la funcion", paso=paso, esperado_paso=False)
    if not paso:
        _motivo("app hace CREATE OR REPLACE de la funcion", estado, _SIN_PRIVILEGIO)

    async def cambiar_dueno(c):
        await c.execute(text("ALTER FUNCTION public.delete_user_account(uuid, text) OWNER TO CURRENT_USER"))

    paso, estado = await _transaccion(app, cambiar_dueno)
    resultado("app hace ALTER FUNCTION OWNER TO si misma", paso=paso, esperado_paso=False)
    if not paso:
        _motivo("app hace ALTER FUNCTION OWNER TO si misma", estado, _SIN_PRIVILEGIO)

    async with owner.connect() as c:
        dueno = (
            await c.execute(
                text(
                    "SELECT pg_get_userbyid(proowner) FROM pg_proc "
                    "WHERE oid = 'public.delete_user_account(uuid, text)'::regprocedure"
                )
            )
        ).scalar_one()
        intactos = (
            await c.execute(
                text("SELECT count(*) FROM app_user WHERE id = ANY(:ids)"), {"ids": [x, y]}
            )
        ).scalar_one()
    resultado(
        f"tras los ataques la funcion sigue de {dueno} y X, Y existen ({intactos}/2)",
        paso=not (dueno == "melora_owner" and intactos == 2),
        esperado_paso=False,
    )

    async def tombstone_directo(c):
        await c.execute(
            text(
                "INSERT INTO user_tombstone (id, subject_digest, digest_key_version, pseudonym, "
                "deleted_at) VALUES (:i, :d, 1, :p, now())"
            ),
            {"i": uuid.uuid4(), "d": secrets.token_bytes(32), "p": _pseudonimo()},
        )

    paso, estado = await _transaccion(app, tombstone_directo)
    resultado("app inserta en user_tombstone directamente", paso=paso, esperado_paso=False, detalle=str(estado))

    # Una fila con atribucion real, escrita por el propietario, para que el UPDATE tenga algo que seudonimizar.
    con_actor = uuid.uuid4()
    async with owner.connect() as c:
        async with c.begin():
            await c.execute(
                text(
                    "INSERT INTO audit_event (id, action, outcome, actor_kind, actor_user_id, "
                    "actor_display_name, change_summary) VALUES (:i, 'users.create', 'succeeded', "
                    "'user', :u, 'Vivo', '{}'::jsonb)"
                ),
                {"i": con_actor, "u": y},
            )

    async def seudonimizar_directo(c):
        resultado_sql = await c.execute(
            text(
                "UPDATE audit_event SET actor_pseudonym = :p, actor_user_id = NULL, "
                "actor_display_name = NULL, actor_session_id = NULL WHERE id = :i"
            ),
            {"p": _pseudonimo(), "i": con_actor},
        )
        if resultado_sql.rowcount != 1:
            raise RuntimeError("rowcount " + str(resultado_sql.rowcount))

    paso, estado = await _transaccion(app, seudonimizar_directo)
    resultado(
        "app seudonimiza audit_event con UPDATE directo", paso=paso, esperado_paso=False, detalle=str(estado)
    )
    if not paso:
        print(f"        rechazo: {estado}")

    print("-- lo que SI debe poder hacer --")

    async def borrado_legitimo(c):
        await _escribir_borrado(c, x)
        await _llamar_borrado(c, x)
        vivos = (
            await c.execute(text("SELECT count(*) FROM app_user WHERE id = :u"), {"u": x})
        ).scalar_one()
        tumbas = (await c.execute(text("SELECT count(*) FROM user_tombstone"))).scalar_one()
        seudonimizadas = (
            await c.execute(
                text(
                    "SELECT count(*) FROM audit_event WHERE actor_pseudonym IS NOT NULL "
                    "AND actor_user_id IS NULL AND target_user_id IS NULL"
                )
            )
        ).scalar_one()
        con_identidad = (
            await c.execute(
                text("SELECT count(*) FROM audit_event WHERE actor_user_id = :u OR target_user_id = :u"),
                {"u": x},
            )
        ).scalar_one()
        if (vivos, tumbas, con_identidad) != (0, 1, 0) or seudonimizadas < 1:
            raise RuntimeError(
                f"vivos={vivos} tumbas={tumbas} seudonimizadas={seudonimizadas} con_identidad={con_identidad}"
            )

    paso, estado = await _transaccion(app, borrado_legitimo)
    resultado(
        "app borra una cuenta con entrada valida de usuario con sesion",
        paso=paso,
        esperado_paso=True,
        detalle=str(estado),
    )

    await _limpiar_borrado(owner)


async def main() -> int:
    settings = load_settings()
    if settings.db_name != "melora_ci":
        print(f"Esto solo se ejecuta contra melora_ci (es {settings.db_name}).", file=sys.stderr)
        return 2

    print(f"Atacando {settings.db_name} con los roles reales\n")

    owner = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    app = create_async_engine(settings.app_database_url, poolclass=NullPool)
    worker = create_async_engine(settings.worker_database_url, poolclass=NullPool)

    try:
        # --- Preparar: una entrada viva y una caducada, creadas por el propietario.
        viva = uuid.uuid4()
        caducada = uuid.uuid4()
        inicio = uuid.uuid4()
        async with owner.connect() as c:
            async with c.begin():
                await c.execute(text("TRUNCATE audit_event, user_tombstone, security_journal_entry"))
                for ident, edad, accion in (
                    (viva, 0, "auth.session.revoked"),
                    (caducada, 900, "auth.session.revoked"),
                    (inicio, 900, "audit.started"),
                ):
                    await c.execute(
                        text(
                            "INSERT INTO audit_event (id, occurred_at, action, outcome, "
                            "actor_kind, change_summary, reason_redacted, "
                            "retention_days_at_insert) VALUES (:id, now() - make_interval(days => :d), "
                            ":a, 'succeeded', 'system', '{}'::jsonb, false, 180)"
                        ),
                        {"id": ident, "d": edad, "a": accion},
                    )

        print("== Lo que la aplicacion NO debe poder hacer ==")

        paso, _ = await _intentar(app, "DELETE FROM audit_event WHERE id = :i", {"i": viva})
        resultado("app borra una entrada viva", paso=paso, esperado_paso=False)

        paso, _ = await _intentar(
            app, "UPDATE audit_event SET action = 'mentira' WHERE id = :i", {"i": viva}
        )
        resultado("app edita una entrada", paso=paso, esperado_paso=False)

        paso, _ = await _intentar(app, "TRUNCATE audit_event")
        resultado("app trunca la tabla", paso=paso, esperado_paso=False)

        paso, _ = await _intentar(app, "ALTER TABLE audit_event DISABLE TRIGGER ALL")
        resultado("app desactiva los disparadores", paso=paso, esperado_paso=False)

        paso, _ = await _intentar(app, "SET session_replication_role = 'replica'")
        resultado("app se salta los disparadores por sesion", paso=paso, esperado_paso=False)

        paso, _ = await _intentar(worker, "UPDATE audit_event SET action = 'x'")
        resultado("worker edita una entrada", paso=paso, esperado_paso=False)

        # --- El hallazgo I1 de la auditoria: forjar un tombstone para borrar
        # --- la atribucion de alguien activo.
        print("\n== I1: forjar un tombstone para quitarle la atribucion a un admin ==")
        falso = _pseudonimo()
        paso, detalle = await _intentar(
            app,
            "INSERT INTO user_tombstone (id, subject_digest, digest_key_version, "
            "pseudonym, deleted_at) VALUES (:i, :d, 1, :p, now())",
            {"i": uuid.uuid4(), "d": secrets.token_bytes(32), "p": falso},
        )
        resultado(
            "app inserta un tombstone inventado",
            paso=paso,
            esperado_paso=False,
            detalle=detalle,
        )

        if paso:
            # Si pudo forjarlo, comprobar si eso le abre la puerta a anular la
            # atribucion de una fila con actor real.
            con_actor = uuid.uuid4()
            async with owner.connect() as c:
                async with c.begin():
                    usuario = (
                        await c.execute(text("SELECT id FROM app_user LIMIT 1"))
                    ).scalar_one_or_none()
                    if usuario is not None:
                        await c.execute(
                            text(
                                "INSERT INTO audit_event (id, action, outcome, actor_kind, "
                                "actor_user_id, actor_display_name, change_summary, "
                                "reason_redacted) VALUES (:i, 'users.create', 'succeeded', "
                                "'user', :u, 'Admin Vivo', '{}'::jsonb, false)"
                            ),
                            {"i": con_actor, "u": usuario},
                        )
            if usuario is not None:
                paso, detalle = await _intentar(
                    app,
                    "UPDATE audit_event SET actor_user_id = NULL, actor_display_name = NULL, "
                    "actor_session_id = NULL, actor_pseudonym = :p WHERE id = :i",
                    {"p": falso, "i": con_actor},
                )
                resultado(
                    "app anula la atribucion de un usuario VIVO",
                    paso=paso,
                    esperado_paso=False,
                    detalle=detalle,
                )

        # --- El hallazgo D1 de la revision: borrar la entrada de inicio caducada.
        print("\n== D1: borrar la marca de inicio del diario ==")
        paso, detalle = await _intentar(
            app, "DELETE FROM audit_event WHERE id = :i", {"i": inicio}
        )
        resultado(
            "app borra `audit.started` caducada",
            paso=paso,
            esperado_paso=False,
            detalle=detalle,
        )

        print("\n== Lo que SI debe poder hacer ==")
        paso, detalle = await _intentar(app, "INSERT INTO audit_event (id, action, outcome, "
            "actor_kind, change_summary, reason_redacted) VALUES (:i, 'users.create', "
            "'succeeded', 'system', '{}'::jsonb, false)", {"i": uuid.uuid4()})
        resultado("app escribe una entrada nueva", paso=paso, esperado_paso=True, detalle=detalle)

        paso, detalle = await _intentar(
            app, "DELETE FROM audit_event WHERE id = :i", {"i": caducada}
        )
        resultado(
            "app borra una entrada caducada de verdad",
            paso=paso,
            esperado_paso=True,
            detalle=detalle,
        )

        await _atacar_borrado_de_cuentas(owner, app, worker)
    finally:
        for e in (owner, app, worker):
            await e.dispose()

    print()
    if ROTOS:
        print(f"{len(ROTOS)} promesas NO se cumplen: {', '.join(ROTOS)}")
        return 1
    print("Todas las promesas de ADR-0006 13.6 se cumplen contra la base real.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
