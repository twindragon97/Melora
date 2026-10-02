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
                await c.execute(text("TRUNCATE audit_event, user_tombstone"))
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
