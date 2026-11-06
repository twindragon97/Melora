"""`PostgresSignalStore` contra PostgreSQL real (M23a S6i): el SQL de las señales de Last.fm.

El store se ejecuta con el rol del worker, que es quien lo usará: si le faltara un permiso (por
ejemplo el `UPDATE` de columna que exige `FOR SHARE` sobre `lastfm_link`) fallaría aquí. El propietario
siembra y lee.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.lastfm.signal_policy import EMPTY_RETRY, INCOMPLETE_SWEEP_RETRY, MAX_LOVED_SWEEP_PAGES, SignalRow
from melora.lastfm.signal_store import LinkGuard, PostgresSignalStore
from melora.platform.config import Settings
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM, TEST_DIGEST_VERSION

NOW = datetime(2026, 10, 31, 12, 0, tzinfo=timezone.utc)
DUE = NOW + timedelta(hours=6)
KEY = "alguien"


def artist(key: str, kind: str = "top_artist", period: str = "1month", playcount: int = 5) -> SignalRow:
    return SignalRow(kind, period, key, "", key.title(), None, playcount, 1, None)


def track(key: str, title: str, kind: str = "top_track", period: str = "1month") -> SignalRow:
    return SignalRow(kind, period, key, title, key.title(), title.title(), 3, 1, None)


def loved(key: str, title: str) -> SignalRow:
    return SignalRow("loved", "", key, title, key.title(), title.title(), None, None, NOW)


class Harness:
    def __init__(self, owner, store) -> None:
        self.owner = owner
        self.store = store
        self.user_ids: list[uuid.UUID] = []

    async def user(self, *, username_key: str = KEY, status: str = "linked") -> LinkGuard:
        user_id = uuid.uuid4()
        tag = user_id.hex[:10]
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
                    "created_at, updated_at, subject_digest, digest_key_version) "
                    "VALUES (:id, :n, :e, 'Signals', "
                    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                    f"'listener', 'active', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, "
                    f"{TEST_DIGEST_VERSION})"
                ),
                {"id": user_id, "n": f"s6i-{tag}", "e": f"s6i-{tag}@example.test"},
            )
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                    "session_key_ciphertext, session_key_key_version, status) "
                    "VALUES (:u, :n, :k, :c, 1, :s)"
                ),
                {"u": user_id, "n": username_key.title(), "k": username_key, "c": b"\x01sk", "s": status},
            )
        self.user_ids.append(user_id)
        return LinkGuard(user_id, username_key)

    async def rows(self, guard: LinkGuard, where: str = "true") -> set[tuple]:
        async with self.owner.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT kind, period, artist_key, title_key FROM personalization_signal "
                    f"WHERE user_id = :u AND {where}"
                ),
                {"u": guard.user_id},
            )
            return {tuple(r) for r in result}

    async def sync(self, guard: LinkGuard, signal: str):
        async with self.owner.connect() as connection:
            return (
                await connection.execute(
                    text("SELECT * FROM lastfm_signal_sync WHERE user_id = :u AND signal = :s"),
                    {"u": guard.user_id, "s": signal},
                )
            ).mappings().first()

    async def seed_rows(self, guard: LinkGuard, rows: list[SignalRow], seen_pass: int = 0) -> None:
        async with self.owner.begin() as connection:
            for row in rows:
                await connection.execute(
                    text(
                        "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, "
                        "artist_name, seen_pass, normalizer_version) "
                        "VALUES (:u, :k, :p, :a, :t, 'X', :sp, 1)"
                    ),
                    {"u": guard.user_id, "k": row.kind, "p": row.period, "a": row.artist_key,
                     "t": row.title_key, "sp": seen_pass},
                )

    async def replace(self, guard: LinkGuard, signal: str, rows: list[SignalRow], **kwargs):
        return await self.store.replace_signal(guard, signal, rows, now=NOW, next_due_at=DUE, **kwargs)


@pytest.fixture
async def h(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    worker = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    harness = Harness(owner, PostgresSignalStore(worker))
    try:
        yield harness
    finally:
        async with owner.begin() as connection:
            await connection.execute(
                text("DELETE FROM app_user WHERE id = ANY(:ids)"), {"ids": harness.user_ids}
            )
        await owner.dispose()
        await worker.dispose()


# 1. Guardia ---------------------------------------------------------------------------------------


async def test_unlink_concurrente_descarta_la_escritura(h: Harness) -> None:
    guard = await h.user()
    async with h.owner.connect() as unlinker:
        tx = await unlinker.begin()
        await unlinker.execute(text("DELETE FROM lastfm_link WHERE user_id = :u"), {"u": guard.user_id})
        write = asyncio.create_task(h.replace(guard, "top_artists_1month", [artist("a")]))
        await asyncio.sleep(1.0)
        assert not write.done(), "la escritura debía esperar al FOR UPDATE del unlink"
        await tx.commit()
    result = await asyncio.wait_for(write, 10)
    assert result.applied is False
    assert await h.rows(guard) == set()
    assert await h.sync(guard, "top_artists_1month") is None


async def test_escritura_en_curso_retiene_el_unlink_y_gana_la_guardia_despues(h: Harness) -> None:
    """La otra ordenacion: la escritura va primero y el unlink espera; no se pierde nada ni se bloquea."""
    guard = await h.user()
    result = await h.replace(guard, "top_artists_1month", [artist("a")])
    assert result.applied is True
    async with h.owner.begin() as connection:
        await connection.execute(text("DELETE FROM lastfm_link WHERE user_id = :u"), {"u": guard.user_id})
    assert (await h.replace(guard, "top_artists_1month", [artist("b")])).applied is False
    assert await h.rows(guard) == {("top_artist", "1month", "a", "")}


async def test_otra_cuenta_descarta(h: Harness) -> None:
    guard = await h.user(username_key="cuenta1")
    stale = LinkGuard(guard.user_id, "cuenta0")
    assert (await h.replace(stale, "top_artists_1month", [artist("a")])).applied is False
    assert (await h.store.merge_loved_incremental(stale, [loved("a", "x")], now=NOW, next_due_at=DUE)).applied is False
    assert await h.store.start_loved_sweep(stale, next_due_at=DUE) is None
    failure = await h.store.record_failure(stale, "recent", "transient", now=NOW, next_due_at=DUE)
    assert failure.applied is False
    assert await h.rows(guard) == set()
    assert await h.sync(guard, "recent") is None


async def test_vinculo_no_linked_descarta(h: Harness) -> None:
    guard = await h.user(status="auth_error")
    assert (await h.replace(guard, "top_artists_1month", [artist("a")])).applied is False
    assert await h.rows(guard) == set()


# 2. Regla del vacio (DM-7) --------------------------------------------------------------------------


async def test_primer_vacio_conserva_segundo_borra(h: Harness) -> None:
    guard = await h.user()
    await h.replace(guard, "top_artists_1month", [artist("a"), artist("b")])
    first = await h.replace(guard, "top_artists_1month", [])
    assert first.applied and first.replaced is False and first.outcome == "empty"
    assert len(await h.rows(guard)) == 2
    sync = await h.sync(guard, "top_artists_1month")
    assert sync["consecutive_empty"] == 1
    assert sync["next_due_at"] == NOW + EMPTY_RETRY
    assert sync["last_outcome"] == "empty"
    second = await h.replace(guard, "top_artists_1month", [])
    assert second.replaced is True
    assert await h.rows(guard) == set()
    assert (await h.sync(guard, "top_artists_1month"))["consecutive_empty"] == 2


async def test_el_primer_vacio_no_pisa_observed_total_y_el_que_reemplaza_pone_cero(h: Harness) -> None:
    guard = await h.user()
    await h.replace(guard, "top_artists_1month", [artist("a")], observed_total=7)
    await h.replace(guard, "top_artists_1month", [], observed_total=0)
    assert (await h.sync(guard, "top_artists_1month"))["observed_total"] == 7, "CF6: el vacío que conserva no pisa"
    await h.replace(guard, "top_artists_1month", [], observed_total=0)
    assert (await h.sync(guard, "top_artists_1month"))["observed_total"] == 0


async def test_ok_en_medio_reinicia_el_vacio(h: Harness) -> None:
    guard = await h.user()
    await h.replace(guard, "top_artists_1month", [artist("a")])
    await h.replace(guard, "top_artists_1month", [])
    await h.replace(guard, "top_artists_1month", [artist("b")])
    sync = await h.sync(guard, "top_artists_1month")
    assert sync["consecutive_empty"] == 0 and sync["next_due_at"] == DUE
    await h.replace(guard, "top_artists_1month", [])
    assert await h.rows(guard) == {("top_artist", "1month", "b", "")}


async def test_vacio_sin_datos_previos_no_escribe_filas(h: Harness) -> None:
    guard = await h.user()
    result = await h.replace(guard, "top_artists_1month", [])
    assert result.applied and result.replaced is False
    assert await h.rows(guard) == set()
    sync = await h.sync(guard, "top_artists_1month")
    assert sync["consecutive_empty"] == 1 and sync["next_due_at"] == DUE


# 3. replace_signal ----------------------------------------------------------------------------------


async def test_replace_reemplaza_y_guarda_observed_total(h: Harness) -> None:
    guard = await h.user()
    await h.replace(guard, "top_artists_1month", [artist("a"), artist("b")], observed_total=7)
    await h.replace(guard, "top_artists_1month", [artist("c")])
    assert await h.rows(guard) == {("top_artist", "1month", "c", "")}
    # Un total no informado conserva el anterior (COALESCE).
    assert (await h.sync(guard, "top_artists_1month"))["observed_total"] == 7


async def test_aislamiento_entre_usuarios(h: Harness) -> None:
    one, two = await h.user(), await h.user(username_key="otro")
    await h.replace(one, "top_artists_1month", [artist("a")])
    await h.replace(two, "top_artists_1month", [artist("z")])
    await h.replace(one, "top_artists_1month", [artist("b")])
    assert await h.rows(one) == {("top_artist", "1month", "b", "")}
    assert await h.rows(two) == {("top_artist", "1month", "z", "")}
    await h.replace(one, "top_artists_1month", [])
    await h.replace(one, "top_artists_1month", [])
    assert await h.rows(two) == {("top_artist", "1month", "z", "")}
    assert (await h.sync(two, "top_artists_1month"))["consecutive_empty"] == 0


async def test_no_toca_otro_kind_ni_period(h: Harness) -> None:
    guard = await h.user()
    await h.replace(guard, "top_artists_overall", [artist("o", period="overall")])
    await h.replace(guard, "top_tracks_1month", [track("t", "uno")])
    await h.replace(guard, "top_artists_1month", [artist("a")])
    await h.replace(guard, "top_artists_1month", [artist("b")])
    assert await h.rows(guard) == {
        ("top_artist", "overall", "o", ""),
        ("top_track", "1month", "t", "uno"),
        ("top_artist", "1month", "b", ""),
    }
    # Y un vacio doble sobre 1month tampoco toca overall.
    await h.replace(guard, "top_artists_1month", [])
    await h.replace(guard, "top_artists_1month", [])
    assert ("top_artist", "overall", "o", "") in await h.rows(guard)


async def test_atomicidad_si_una_fila_viola_el_check_no_se_borra_lo_previo(h: Harness) -> None:
    guard = await h.user()
    await h.replace(guard, "top_artists_1month", [artist("a")])
    bad = SignalRow("top_artist", "1month", "x", "titulo-no-vacio", "X", None, 1, 1, None)  # CHECK title/kind
    with pytest.raises(IntegrityError):
        await h.replace(guard, "top_artists_1month", [artist("n"), bad])
    assert await h.rows(guard) == {("top_artist", "1month", "a", "")}
    assert (await h.sync(guard, "top_artists_1month"))["last_outcome"] == "ok"
    assert (await h.sync(guard, "top_artists_1month"))["consecutive_empty"] == 0


async def test_check_period_y_playcount_con_filas_reales(h: Harness) -> None:
    guard = await h.user()
    for bad in (
        SignalRow("top_artist", "", "x", "", "X", None, 1, 1, None),  # top_* exige period
        SignalRow("top_track", "1month", "x", "", "X", None, 1, 1, None),  # pista sin title_key
        SignalRow("top_artist", "1month", "x", "", "X", None, -1, 1, None),  # playcount negativo
        SignalRow("recent_artist", "1month", "x", "", "X", None, 1, 1, None),  # recent no lleva period
    ):
        with pytest.raises(IntegrityError):
            await h.replace(guard, "top_artists_1month", [bad])
    assert await h.rows(guard) == set()


async def test_recent_reemplaza_artista_y_pista_a_la_vez(h: Harness) -> None:
    guard = await h.user()
    await h.replace(
        guard, "recent",
        [artist("a", "recent_artist", ""), track("a", "uno", "recent_track", "")],
    )
    await h.replace(
        guard, "recent",
        [artist("b", "recent_artist", ""), track("b", "dos", "recent_track", "")],
    )
    assert await h.rows(guard) == {("recent_artist", "", "b", ""), ("recent_track", "", "b", "dos")}
    # Vacio doble: ambos kinds se van juntos.
    await h.replace(guard, "recent", [])
    assert len(await h.rows(guard)) == 2
    await h.replace(guard, "recent", [])
    assert await h.rows(guard) == set()


# 4. record_failure ----------------------------------------------------------------------------------


async def test_fallo_no_borra_ni_cambia_empty_y_cuenta(h: Harness) -> None:
    guard = await h.user()
    await h.replace(guard, "top_artists_1month", [artist("a")])
    await h.replace(guard, "top_artists_1month", [])  # consecutive_empty = 1
    later = NOW + timedelta(minutes=5)
    await h.store.record_failure(guard, "top_artists_1month", "transient", now=NOW, next_due_at=DUE)
    first = await h.sync(guard, "top_artists_1month")
    assert first["consecutive_failures"] == 1 and first["consecutive_empty"] == 1
    assert first["failing_since"] == NOW and first["last_outcome"] == "transient"
    await h.store.record_failure(guard, "top_artists_1month", "malformed", now=later, next_due_at=DUE)
    second = await h.sync(guard, "top_artists_1month")
    assert second["consecutive_failures"] == 2 and second["consecutive_empty"] == 1
    assert second["failing_since"] == NOW  # se conserva
    assert len(await h.rows(guard)) == 1
    # Una lectura buena limpia el estado de fallo.
    await h.replace(guard, "top_artists_1month", [artist("b")])
    clean = await h.sync(guard, "top_artists_1month")
    assert clean["consecutive_failures"] == 0 and clean["failing_since"] is None


async def test_fallo_sobre_senal_sin_fila_la_crea(h: Harness) -> None:
    guard = await h.user()
    await h.store.record_failure(guard, "recent", "unreadable", now=NOW, next_due_at=DUE)
    sync = await h.sync(guard, "recent")
    assert sync["consecutive_failures"] == 1 and sync["failing_since"] == NOW
    assert sync["consecutive_empty"] == 0 and sync["next_due_at"] == DUE


async def test_un_29_sin_contar_no_suma(h: Harness) -> None:
    guard = await h.user()
    await h.store.record_failure(
        guard, "recent", "transient", now=NOW, next_due_at=DUE, counts_as_failure=False
    )
    sync = await h.sync(guard, "recent")
    assert sync["consecutive_failures"] == 0 and sync["failing_since"] is None
    assert sync["last_outcome"] == "transient"
    await h.store.record_failure(guard, "recent", "transient", now=NOW, next_due_at=DUE)
    await h.store.record_failure(
        guard, "recent", "transient", now=NOW, next_due_at=DUE, counts_as_failure=False
    )
    assert (await h.sync(guard, "recent"))["consecutive_failures"] == 1


async def test_unknown_user_marca_failing_since_aunque_no_cuente(h: Harness) -> None:
    guard = await h.user()
    await h.store.record_failure(
        guard, "recent", "unknown_user", now=NOW, next_due_at=DUE, counts_as_failure=False
    )
    sync = await h.sync(guard, "recent")
    assert sync["failing_since"] == NOW and sync["consecutive_failures"] == 0


# 5. Barrido de loved --------------------------------------------------------------------------------


async def sweep(h: Harness, guard: LinkGuard, pages: list[list[SignalRow]]) -> list:
    total = sum(len(rows) for rows in pages)
    sweep_pass = await h.store.start_loved_sweep(guard, next_due_at=DUE)
    assert sweep_pass is not None
    results = []
    for number, page_rows in enumerate(pages, start=1):
        results.append(
            await h.store.record_loved_page(
                guard, sweep_pass=sweep_pass, page=number, total_pages=len(pages), total=total,
                rows=page_rows, now=NOW, next_due_at=DUE,
            )
        )
    return results


def loved_keys(keys: list[str]) -> set[tuple]:
    return {("loved", "", k, "t") for k in keys}


async def test_barrido_de_tres_paginas_y_lo_quitado_desaparece(h: Harness) -> None:
    guard = await h.user()
    await h.seed_rows(guard, [loved("viejo", "t"), loved("a", "t")])
    results = await sweep(h, guard, [[loved("a", "t")], [loved("b", "t")], [loved("c", "t")]])
    assert [r.applied for r in results] == [True, True, True]
    assert [r.sweep_finished for r in results] == [False, False, True]
    assert results[-1].replaced is True
    assert await h.rows(guard) == loved_keys(["a", "b", "c"])
    sync = await h.sync(guard, "loved_full")
    assert sync["last_outcome"] == "ok" and sync["page_cursor"] is None and sync["consecutive_empty"] == 0


async def test_pagina_repetida_y_pasada_vieja_se_descartan(h: Harness) -> None:
    guard = await h.user()
    sweep_pass = await h.store.start_loved_sweep(guard, next_due_at=DUE)

    async def page(number: int, rows, pass_number: int = sweep_pass):
        return await h.store.record_loved_page(
            guard, sweep_pass=pass_number, page=number, total_pages=3, total=3, rows=rows, now=NOW, next_due_at=DUE
        )

    assert (await page(1, [loved("a", "t")])).applied is True
    assert (await page(1, [loved("repetida", "t")])).applied is False  # el cursor ya va por la 2
    assert (await page(3, [loved("salto", "t")])).applied is False
    newer = await h.store.start_loved_sweep(guard, next_due_at=DUE)
    assert newer == sweep_pass + 1
    assert (await page(2, [loved("vieja", "t")])).applied is False  # pasada vieja
    assert await h.rows(guard) == loved_keys(["a"])


async def test_amado_incremental_durante_el_barrido_sobrevive(h: Harness) -> None:
    guard = await h.user()
    await h.seed_rows(guard, [loved("viejo", "t")])
    sweep_pass = await h.store.start_loved_sweep(guard, next_due_at=DUE)
    await h.store.record_loved_page(
        guard, sweep_pass=sweep_pass, page=1, total_pages=2, total=2, rows=[loved("a", "t")], now=NOW, next_due_at=DUE
    )
    await h.store.merge_loved_incremental(guard, [loved("nuevo", "t")], now=NOW, next_due_at=DUE)
    done = await h.store.record_loved_page(
        guard, sweep_pass=sweep_pass, page=2, total_pages=2, total=2, rows=[loved("b", "t")], now=NOW, next_due_at=DUE
    )
    assert done.sweep_finished
    assert await h.rows(guard) == loved_keys(["a", "b", "nuevo"])
    inc = await h.sync(guard, "loved_incremental")
    assert inc["last_outcome"] == "ok" and inc["consecutive_empty"] == 0


async def test_incremental_nunca_borra_y_vacio_cuenta(h: Harness) -> None:
    guard = await h.user()
    await h.store.merge_loved_incremental(guard, [loved("a", "t")], now=NOW, next_due_at=DUE)
    await h.store.merge_loved_incremental(guard, [], now=NOW, next_due_at=DUE)
    assert await h.rows(guard) == loved_keys(["a"])
    assert (await h.sync(guard, "loved_incremental"))["consecutive_empty"] == 1


async def test_reanudar_desde_page_cursor(h: Harness) -> None:
    guard = await h.user()
    sweep_pass = await h.store.start_loved_sweep(guard, next_due_at=DUE)
    await h.store.record_loved_page(
        guard, sweep_pass=sweep_pass, page=1, total_pages=3, total=3, rows=[loved("a", "t")], now=NOW, next_due_at=DUE
    )
    sync = await h.sync(guard, "loved_full")
    assert sync["page_cursor"] == 2 and sync["current_pass"] == sweep_pass
    # "Reanudar": otra instancia del store lee el cursor y sigue por la 2.
    resumed = await h.store.record_loved_page(
        guard, sweep_pass=sync["current_pass"], page=sync["page_cursor"], total_pages=3, total=3,
        rows=[loved("b", "t")], now=NOW, next_due_at=DUE,
    )
    assert resumed.applied and (await h.sync(guard, "loved_full"))["page_cursor"] == 3


async def test_barrido_vacio_sobre_previos_primera_conserva_segunda_borra(h: Harness) -> None:
    guard = await h.user()
    await h.seed_rows(guard, [loved("a", "t"), loved("b", "t")])
    first = (await sweep(h, guard, [[]]))[0]
    assert first.sweep_finished and first.replaced is False
    assert await h.rows(guard) == loved_keys(["a", "b"])
    sync = await h.sync(guard, "loved_full")
    assert sync["consecutive_empty"] == 1 and sync["next_due_at"] == NOW + EMPTY_RETRY
    second = (await sweep(h, guard, [[]]))[0]
    assert second.replaced is True
    assert await h.rows(guard) == set()


async def test_barrido_vacio_sin_previos_no_escribe(h: Harness) -> None:
    guard = await h.user()
    result = (await sweep(h, guard, [[]]))[0]
    assert result.sweep_finished and result.replaced is False
    assert await h.rows(guard) == set()


# 6. Caso borde del autor ----------------------------------------------------------------------------


async def test_alta_incremental_durante_barrido_vacio_no_borra_previos_en_un_barrido(h: Harness) -> None:
    """Previos, barrido abierto, alta incremental (se marca con la pasada vigente), pagina vacia.

    Si el barrido vacio borra los amados previos de una vez, la proteccion DM-7 se ha esquivado.
    """
    guard = await h.user()
    await h.seed_rows(guard, [loved("previo1", "t"), loved("previo2", "t")])
    sweep_pass = await h.store.start_loved_sweep(guard, next_due_at=DUE)
    await h.store.merge_loved_incremental(guard, [loved("alta", "t")], now=NOW, next_due_at=DUE)
    done = await h.store.record_loved_page(
        guard, sweep_pass=sweep_pass, page=1, total_pages=1, total=0, rows=[], now=NOW, next_due_at=DUE
    )
    assert done.sweep_finished
    assert await h.rows(guard) == loved_keys(["previo1", "previo2", "alta"])


async def test_barrido_de_dos_paginas_con_la_segunda_vacia_no_es_vacio(h: Harness) -> None:
    """Se cuenta lo leído en todo el barrido: una página vacía al final no lo convierte en barrido vacío."""
    guard = await h.user()
    await h.seed_rows(guard, [loved("viejo", "t"), loved("a", "t")])
    results = await sweep(h, guard, [[loved("a", "t")], []])
    assert results[-1].sweep_finished and results[-1].replaced is True
    assert await h.rows(guard) == loved_keys(["a"])
    sync = await h.sync(guard, "loved_full")
    assert sync["consecutive_empty"] == 0 and sync["observed_total"] == 1


# 7. CF2: el barrido no borra con una lectura parcial -------------------------------------------------


def many(prefix: str, count: int) -> list[SignalRow]:
    return [loved(f"{prefix}{n:03d}", "t") for n in range(count)]


async def loved_page(h: Harness, guard: LinkGuard, sweep_pass: int, page: int, **kwargs):
    return await h.store.record_loved_page(guard, sweep_pass=sweep_pass, page=page, now=NOW, next_due_at=DUE, **kwargs)


async def test_cf2_b_pagina_intermedia_que_dice_una_sola_pagina_no_borra_la_tercera(h: Harness) -> None:
    guard = await h.user()
    previous = many("k", 100)
    await h.seed_rows(guard, previous)
    sweep_pass = await h.store.start_loved_sweep(guard, next_due_at=DUE)
    first = await loved_page(h, guard, sweep_pass, 1, total_pages=3, total=100, rows=previous[:40])
    second = await loved_page(h, guard, sweep_pass, 2, total_pages=1, total=100, rows=previous[40:80])
    assert first.sweep_finished is False and second.sweep_finished is True and second.replaced is False
    assert len(await h.rows(guard)) == 100
    sync = await h.sync(guard, "loved_full")
    assert sync["last_outcome"] == "malformed" and sync["page_cursor"] is None
    assert sync["next_due_at"] == NOW + INCOMPLETE_SWEEP_RETRY


async def test_cf2_c_tres_filas_con_total_pages_uno_no_borran_las_demas(h: Harness) -> None:
    guard = await h.user()
    previous = many("k", 61)
    await h.seed_rows(guard, previous)
    sweep_pass = await h.store.start_loved_sweep(guard, next_due_at=DUE)
    done = await loved_page(h, guard, sweep_pass, 1, total_pages=1, total=61, rows=previous[:3])
    assert done.sweep_finished is True and done.replaced is False
    assert len(await h.rows(guard)) == 61


async def test_cf2_un_unlove_dentro_de_la_tolerancia_si_borra(h: Harness) -> None:
    guard = await h.user()
    previous = many("k", 100)
    await h.seed_rows(guard, previous)
    sweep_pass = await h.store.start_loved_sweep(guard, next_due_at=DUE)
    # Last.fm informó 100 al abrir; entre medias se quitó un amado y la última página trae 99 filas en total.
    done = await loved_page(h, guard, sweep_pass, 1, total_pages=1, total=100, rows=previous[:99])
    assert done.replaced is True
    assert await h.rows(guard) == loved_keys([f"k{n:03d}" for n in range(99)])
    assert (await h.sync(guard, "loved_full"))["last_outcome"] == "ok"


async def test_cf2_tope_de_paginas_cierra_sin_borrar(h: Harness) -> None:
    guard = await h.user()
    await h.seed_rows(guard, many("k", 5))
    sweep_pass = await h.store.start_loved_sweep(guard, next_due_at=DUE)
    async with h.owner.begin() as connection:
        await connection.execute(
            text("UPDATE lastfm_signal_sync SET page_cursor = :p WHERE user_id = :u AND signal = 'loved_full'"),
            {"p": MAX_LOVED_SWEEP_PAGES, "u": guard.user_id},
        )
    done = await loved_page(
        h, guard, sweep_pass, MAX_LOVED_SWEEP_PAGES, total_pages=MAX_LOVED_SWEEP_PAGES + 50, total=45000,
        rows=[loved("z", "t")],
    )
    assert done.sweep_finished is True and done.replaced is False
    assert len(await h.rows(guard)) == 6
    sync = await h.sync(guard, "loved_full")
    assert sync["last_outcome"] == "malformed" and sync["page_cursor"] is None


# 8. CF12: contradicciones del barrido ----------------------------------------------------------------


async def test_cf12_cierre_con_cero_filas_y_total_positivo_no_borra(h: Harness) -> None:
    guard = await h.user()
    await h.seed_rows(guard, [loved("a", "t"), loved("b", "t")])
    for _ in range(2):  # dos respuestas así seguidas no deben vaciar lo amado
        sweep_pass = await h.store.start_loved_sweep(guard, next_due_at=DUE)
        done = await loved_page(h, guard, sweep_pass, 1, total_pages=1, total=2, rows=[])
        assert done.sweep_finished and done.replaced is False and done.was_complete is False
    assert await h.rows(guard) == loved_keys(["a", "b"])
    assert (await h.sync(guard, "loved_full"))["last_outcome"] == "malformed"


async def test_cf12_las_descartadas_cuentan_como_leidas_para_el_total(h: Harness) -> None:
    """10 amados, 4 con título hostil descartado: se leen 6 + 4 descartadas, y el `unlove` se borra."""
    guard = await h.user()
    await h.seed_rows(guard, [loved("viejo", "t"), loved("a", "t")])
    sweep_pass = await h.store.start_loved_sweep(guard, next_due_at=DUE)
    first = await loved_page(h, guard, sweep_pass, 1, total_pages=2, total=10, rows=many("p", 3), dropped=2)
    assert first.sweep_finished is False
    done = await loved_page(h, guard, sweep_pass, 2, total_pages=2, total=10, rows=many("q", 3), dropped=2)
    assert done.sweep_finished and done.replaced is True
    assert (await h.sync(guard, "loved_full"))["last_outcome"] == "ok"
    assert "viejo" not in {key[2] for key in await h.rows(guard)}


# 9. CF13: el descarte masivo no borra ----------------------------------------------------------------


async def test_cf13_una_valida_y_49_descartadas_de_50_no_borra(h: Harness) -> None:
    guard = await h.user()
    await h.seed_rows(guard, many("k", 50))
    sweep_pass = await h.store.start_loved_sweep(guard, next_due_at=DUE)
    done = await loved_page(h, guard, sweep_pass, 1, total_pages=1, total=50, rows=many("k", 1), dropped=49)
    assert done.sweep_finished and done.replaced is False and done.was_complete is False
    assert len(await h.rows(guard)) == 50
    sync = await h.sync(guard, "loved_full")
    assert sync["last_outcome"] == "malformed" and sync["next_due_at"] == DUE


async def test_cf13_en_una_cuenta_grande_media_pagina_descartada_tampoco_borra(h: Harness) -> None:
    # Con la tolerancia sobre el total (1 % de 20000 = 200), 100 descartadas por página pasarían.
    guard = await h.user()
    await h.seed_rows(guard, many("k", 200))
    sweep_pass = await h.store.start_loved_sweep(guard, next_due_at=DUE)
    done = await loved_page(h, guard, sweep_pass, 1, total_pages=100, total=20000, rows=many("k", 100), dropped=100)
    assert done.sweep_finished and done.replaced is False and done.was_complete is False
    assert len(await h.rows(guard)) == 200


async def test_cf13_una_descartada_de_61_si_borra(h: Harness) -> None:
    guard = await h.user()
    await h.seed_rows(guard, [*many("k", 60), loved("viejo", "t")])
    sweep_pass = await h.store.start_loved_sweep(guard, next_due_at=DUE)
    done = await loved_page(h, guard, sweep_pass, 1, total_pages=1, total=61, rows=many("k", 60), dropped=1)
    assert done.replaced is True
    assert "viejo" not in {key[2] for key in await h.rows(guard)}


async def test_cf13_total_distinto_al_leido_sigue_sin_borrar(h: Harness) -> None:
    guard = await h.user()
    await h.seed_rows(guard, many("k", 100))
    sweep_pass = await h.store.start_loved_sweep(guard, next_due_at=DUE)
    done = await loved_page(h, guard, sweep_pass, 1, total_pages=1, total=100, rows=many("k", 90), dropped=2)
    assert done.sweep_finished and done.replaced is False
    assert len(await h.rows(guard)) == 100
