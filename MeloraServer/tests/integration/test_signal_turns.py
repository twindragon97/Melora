"""Bucle de turnos de lectura de señales contra PostgreSQL real (M23a S7i).

`SignalTurnStore`, `PostgresSignalStore`, `LastFmGate` y el pacer son los reales con el rol del worker;
el propietario siembra y lee. Sólo el transporte HTTP de Last.fm es un doble (`httpx.MockTransport`, con
las formas de `mediciones-m23.md` R8) y el reloj del bucle es fijo.
"""

from __future__ import annotations

import asyncio
import threading
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.lastfm.gate import LastFmGate
from melora.lastfm.gate_store import PostgresGateStore
from melora.lastfm.artist_graph import GRAPH_KINDS
from melora.lastfm.artist_graph_store import PostgresArtistGraphStore
from melora.lastfm.readiness_store import PostgresReadinessEvaluator
from melora.lastfm.signal_policy import SignalRow
from melora.lastfm.signal_store import LinkGuard, PostgresSignalStore
from melora.lastfm.signal_turn_store import SignalTurnStore
from melora.lastfm.signal_turns import SIGNALS
from melora.lastfm.track_duration_store import PostgresTrackDurationStore
from melora.personalization.duration_demand import DurationRequest
from melora.platform.config import Settings
from melora.providers.lastfm_client import LastFmClient, LastFmCredentials
from melora.worker.signal_reader import SignalReader
from tests.integration.pacer_support import PacerClock, make_pacer
from tests.support.subject_digest import SQL_SUBJECT_DIGEST_FROM_ID_PARAM

NOW = datetime(2026, 10, 31, 12, 0, tzinfo=timezone.utc)
_CREDENTIALS = LastFmCredentials(api_key="KEY-S7i", shared_secret="SECRET-S7i")


def _attr(page: int = 1, total_pages: int = 1, total: int = 1) -> dict[str, str]:
    return {
        "user": "x",
        "page": str(page),
        "totalPages": str(total_pages),
        "total": str(total),
        "perPage": "200",
    }


def top_artists_body(*names: str) -> dict:
    items = [
        {"name": name, "mbid": "", "url": "u", "playcount": "5", "@attr": {"rank": str(rank)}}
        for rank, name in enumerate(names, start=1)
    ]
    return {"topartists": {"artist": items, "@attr": _attr(total=len(items))}}


def top_tracks_body(*pairs: tuple[str, str]) -> dict:
    items = [
        {
            "name": title,
            "artist": {"name": artist, "url": "u", "mbid": ""},
            "playcount": "3",
            "@attr": {"rank": str(rank)},
        }
        for rank, (artist, title) in enumerate(pairs, start=1)
    ]
    return {"toptracks": {"track": items, "@attr": _attr(total=len(items))}}


def recent_body(*pairs: tuple[str, str]) -> dict:
    items = [
        {
            "name": title,
            "artist": {"#text": artist, "mbid": ""},
            "date": {"uts": "1761900000", "#text": "x"},
            "mbid": "",
        }
        for artist, title in pairs
    ]
    return {"recenttracks": {"track": items, "@attr": _attr(total=len(items))}}


def loved_body(*pairs: tuple[str, str], page: int = 1, total_pages: int = 1) -> dict:
    items = [
        {"name": title, "artist": {"name": artist, "url": "u", "mbid": ""}, "date": {"uts": "1761900000", "#text": "x"}}
        for artist, title in pairs
    ]
    return {"lovedtracks": {"track": items, "@attr": _attr(page, total_pages, len(items))}}


def default_responder(params: dict[str, str]) -> httpx.Response:
    method = params["method"]
    if method == "user.getTopArtists":
        return httpx.Response(200, json=top_artists_body("Alpha", "Beta"))
    if method == "user.getTopTracks":
        return httpx.Response(200, json=top_tracks_body(("Alpha", "Uno")))
    if method == "user.getRecentTracks":
        return httpx.Response(200, json=recent_body(("Alpha", "Uno")))
    return httpx.Response(200, json=loved_body(("Alpha", "Uno")))


def error_responder(code: int):
    def respond(params: dict[str, str]) -> httpx.Response:
        return httpx.Response(200, json={"error": code, "message": "x"})

    return respond


class Harness:
    def __init__(self, owner, worker) -> None:
        self.owner = owner
        self.worker = worker
        self.user_ids: list[uuid.UUID] = []
        self.requests: list[dict[str, str]] = []
        self.responder = default_responder
        self.pacer_clock = PacerClock()
        self.gate = LastFmGate(PostgresGateStore(worker), base_seconds=1.0, max_seconds=10.0, jitter=lambda: 0.0)
        self.turns = SignalTurnStore(worker)
        self.signals = PostgresSignalStore(worker)

    def reader(self, *, calls_per_turn: int = 1, with_graph: bool = False, clock=None) -> SignalReader:  # noqa: ANN001
        def handler(request: httpx.Request) -> httpx.Response:
            params = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
            self.requests.append(params)
            return self.responder(params)

        client = LastFmClient(_CREDENTIALS, httpx.Client(transport=httpx.MockTransport(handler)))
        return SignalReader(
            self.turns,
            self.signals,
            self.gate,
            make_pacer(self.worker, self.pacer_clock),
            client,
            calls_per_turn=calls_per_turn,
            idle_seconds=0.0,
            clock=clock or (lambda: NOW),
            jitter=lambda: 0.0,
            graph=PostgresArtistGraphStore(self.worker) if with_graph else None,
            readiness=PostgresReadinessEvaluator(self.worker) if with_graph else None,
        )

    async def user(self, *, status: str = "linked", key: str | None = None) -> LinkGuard:
        user_id = uuid.uuid4()
        tag = user_id.hex[:10]
        key = key or f"u{tag}"
        async with self.owner.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO app_user (id, username, email, display_name, password_hash, role, status, "
                    "created_at, updated_at, subject_digest, digest_key_version) "
                    "VALUES (:id, :n, :e, 'Turns', "
                    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                    f"'listener', 'active', now(), now(), {SQL_SUBJECT_DIGEST_FROM_ID_PARAM}, 1)"
                ),
                {"id": user_id, "n": f"s7i-{tag}", "e": f"s7i-{tag}@example.test"},
            )
            await connection.execute(
                text(
                    "INSERT INTO lastfm_link (user_id, lastfm_username, lastfm_username_key, "
                    "session_key_ciphertext, session_key_key_version, status) "
                    "VALUES (:u, :n, :k, :c, 1, :s)"
                ),
                {"u": user_id, "n": key.title(), "k": key, "c": b"\x01sk", "s": status},
            )
        self.user_ids.append(user_id)
        return LinkGuard(user_id, key)

    async def q(self, sql: str, **params):
        async with self.owner.connect() as connection:
            return (await connection.execute(text(sql), params)).mappings().all()

    async def x(self, sql: str, **params) -> None:
        async with self.owner.begin() as connection:
            await connection.execute(text(sql), params)

    async def sync(self, guard: LinkGuard, signal: str):
        rows = await self.q(
            "SELECT * FROM lastfm_signal_sync WHERE user_id = :u AND signal = :s", u=guard.user_id, s=signal
        )
        return rows[0] if rows else None

    async def signal_rows(self, guard: LinkGuard, kind: str | None = None) -> set[tuple]:
        rows = await self.q(
            "SELECT kind, period, artist_key, title_key FROM personalization_signal "
            "WHERE user_id = :u AND (CAST(:k AS text) IS NULL OR kind LIKE :k)",
            u=guard.user_id,
            k=kind,
        )
        return {tuple(r.values()) for r in rows}

    async def last_turn_at(self, guard: LinkGuard):
        rows = await self.q("SELECT last_turn_at FROM personalization_readiness WHERE user_id = :u", u=guard.user_id)
        return rows[0]["last_turn_at"] if rows else "sin-fila"

    async def link_row(self, guard: LinkGuard):
        rows = await self.q("SELECT * FROM lastfm_link WHERE user_id = :u", u=guard.user_id)
        return dict(rows[0]) if rows else None

    def methods(self) -> list[str]:
        return [params["method"] for params in self.requests]


@pytest.fixture
async def h(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    worker = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    harness = Harness(owner, worker)
    await _reset_instance_state(harness)
    try:
        yield harness
    finally:
        await harness.x("DELETE FROM app_user WHERE id = ANY(:ids)", ids=harness.user_ids)
        await _reset_instance_state(harness)
        await owner.dispose()
        await worker.dispose()


async def _reset_instance_state(harness: Harness) -> None:
    await harness.x(
        "UPDATE lastfm_instance_state SET rate_per_second = 1.0, success_streak = 0, "
        "consecutive_rate_limits = 0, rate_limited_until = NULL, stop_reason = NULL WHERE id = 1"
    )


# 1. claim_turn con el rol del worker --------------------------------------------------------------


async def test_claim_turn_ejecuta_con_el_rol_del_worker(h: Harness) -> None:
    guard = await h.user()
    turn = await h.turns.claim_turn(NOW)
    assert turn is not None and turn.guard == guard
    assert turn.username == guard.username_key.title()


# 2. Arranque del owner ----------------------------------------------------------------------------


async def test_usuario_ya_vinculado_sin_filas_obtiene_las_siete_y_la_de_readiness_y_lee(h: Harness) -> None:
    guard = await h.user()
    assert await h.q("SELECT 1 FROM lastfm_signal_sync WHERE user_id = :u", u=guard.user_id) == []
    assert await h.last_turn_at(guard) == "sin-fila"

    assert await h.reader().run_turn() is True

    sync = await h.q("SELECT signal, next_due_at FROM lastfm_signal_sync WHERE user_id = :u", u=guard.user_id)
    assert {row["signal"] for row in sync} == set(SIGNALS)
    ready = await h.q(
        "SELECT engine_state, published_state, reason_code, last_turn_at FROM personalization_readiness "
        "WHERE user_id = :u",
        u=guard.user_id,
    )
    assert [dict(r) for r in ready] == [
        {
            "engine_state": "insufficient",
            "published_state": "insufficient",
            "reason_code": "insufficient_signals",
            "last_turn_at": NOW,
        }
    ]
    assert len(h.requests) == 1
    # P3 (loved_incremental) es la más urgente; la lectura quedó guardada.
    assert h.methods() == ["user.getLovedTracks"]
    assert await h.signal_rows(guard, "loved") == {("loved", "", "alpha", "uno")}
    assert (await h.sync(guard, "loved_incremental"))["last_outcome"] == "ok"


async def test_las_filas_de_arranque_no_pisan_las_existentes(h: Harness) -> None:
    guard = await h.user()
    await h.turns.claim_turn(NOW)
    await h.x(
        "UPDATE lastfm_signal_sync SET consecutive_failures = 3, next_due_at = :d "
        "WHERE user_id = :u AND signal = 'recent'",
        u=guard.user_id,
        d=NOW + timedelta(hours=1),
    )
    await h.turns.claim_turn(NOW)
    row = await h.sync(guard, "recent")
    assert row["consecutive_failures"] == 3 and row["next_due_at"] == NOW + timedelta(hours=1)


# 3. Equidad y aislamiento -------------------------------------------------------------------------


async def test_dos_usuarios_se_alternan_por_last_turn_at(h: Harness) -> None:
    a = await h.user()
    b = await h.user()
    first = await h.turns.claim_turn(NOW)
    second = await h.turns.claim_turn(NOW + timedelta(seconds=1))
    third = await h.turns.claim_turn(NOW + timedelta(seconds=2))
    # Ambos con NULL: manda `user_id`; luego el sellado hace pasar al otro.
    assert {first.guard.user_id, second.guard.user_id} == {a.user_id, b.user_id}
    assert first.guard.user_id != second.guard.user_id
    assert third.guard.user_id == first.guard.user_id


async def test_el_mas_antiguo_va_antes_y_nulls_first(h: Harness) -> None:
    old = await h.user()
    recent = await h.user()
    never = await h.user()
    await h.turns.claim_turn(NOW)  # crea filas
    for guard, stamp in ((old, NOW - timedelta(hours=5)), (recent, NOW - timedelta(hours=1)), (never, None)):
        await h.x("UPDATE personalization_readiness SET last_turn_at = :s WHERE user_id = :u", u=guard.user_id, s=stamp)
    order = []
    for step in range(3):
        turn = await h.turns.claim_turn(NOW + timedelta(minutes=step))
        order.append(turn.guard.user_id)
    mine = [u for u in order if u in {old.user_id, recent.user_id, never.user_id}]
    assert mine == [never.user_id, old.user_id, recent.user_id]


async def test_no_se_elige_sin_trabajo_vencido_ni_auth_error_ni_desvinculado(h: Harness) -> None:
    idle = await h.user()
    bad = await h.user()
    busy = await h.user()
    await h.turns.claim_turn(NOW)
    await h.x(
        "UPDATE lastfm_signal_sync SET next_due_at = :d WHERE user_id = :u", u=idle.user_id, d=NOW + timedelta(days=1)
    )
    # CF5: una evaluación vencida también reclama turno; `idle` no tiene ninguna.
    await h.x(
        "UPDATE personalization_readiness SET next_eval_at = :d WHERE user_id = :u", u=idle.user_id, d=NOW + timedelta(days=1)
    )
    # `bad` ya tiene filas y trabajo vencido; sólo el estado del vínculo lo excluye.
    await h.x("UPDATE lastfm_link SET status = 'auth_error' WHERE user_id = :u", u=bad.user_id)
    assert await h.q("SELECT 1 FROM lastfm_signal_sync WHERE user_id = :u AND next_due_at <= :n", u=bad.user_id, n=NOW)
    claimed = set()
    for step in range(4):
        turn = await h.turns.claim_turn(NOW + timedelta(seconds=step))
        if turn is not None:
            claimed.add(turn.guard.user_id)
    assert claimed == {busy.user_id}


async def test_desvinculado_no_se_elige(h: Harness) -> None:
    guard = await h.user()
    await h.turns.claim_turn(NOW)
    await h.x("DELETE FROM lastfm_link WHERE user_id = :u", u=guard.user_id)
    other = await h.user()
    claimed = {t.guard.user_id for t in [await h.turns.claim_turn(NOW + timedelta(seconds=s)) for s in range(3)] if t}
    assert claimed == {other.user_id}


async def test_las_senales_de_a_nunca_quedan_bajo_b(h: Harness) -> None:
    a = await h.user(key="aaaa")
    b = await h.user(key="bbbb")

    def responder(params: dict[str, str]) -> httpx.Response:
        who = params["user"].lower()
        return httpx.Response(200, json=loved_body((f"artista-de-{who}", "cancion")))

    h.responder = responder
    reader = h.reader()
    await reader.run_turn()
    await reader.run_turn()
    assert await h.signal_rows(a, "loved") == {("loved", "", "artista-de-aaaa", "cancion")}
    assert await h.signal_rows(b, "loved") == {("loved", "", "artista-de-bbbb", "cancion")}
    assert {p["user"] for p in h.requests} == {"Aaaa", "Bbbb"}


# 4. SKIP LOCKED -----------------------------------------------------------------------------------


async def test_skip_locked_salta_al_usuario_con_la_fila_de_readiness_retenida(h: Harness) -> None:
    a = await h.user()
    b = await h.user()
    await h.turns.claim_turn(NOW)  # crea filas
    await h.x("UPDATE personalization_readiness SET last_turn_at = NULL WHERE user_id = ANY(:ids)", ids=[a.user_id, b.user_id])
    await h.x(
        "UPDATE personalization_readiness SET last_turn_at = :s WHERE user_id = :u",
        u=b.user_id,
        s=NOW - timedelta(hours=1),
    )
    async with h.owner.connect() as holder:
        tx = await holder.begin()
        await holder.execute(
            text("SELECT 1 FROM personalization_readiness WHERE user_id = :u FOR UPDATE"), {"u": a.user_id}
        )
        # `a` (NULL) iría primero, pero está retenido: sale `b` en vez de esperar o repetir.
        turn = await asyncio.wait_for(h.turns.claim_turn(NOW), 10)
        assert turn is not None and turn.guard.user_id == b.user_id
        await tx.commit()
    again = await h.turns.claim_turn(NOW)
    assert again.guard.user_id == a.user_id


# Utilidades de las pasadas siguientes -------------------------------------------------------------


async def only_due(h: Harness, guard: LinkGuard, signal: str) -> None:
    """Crea las filas de arranque y deja vencida sólo `signal`, para que un turno lea una sola cosa."""
    await h.turns.claim_turn(NOW)
    await h.x(
        "UPDATE lastfm_signal_sync SET next_due_at = CASE WHEN signal = :s THEN CAST(:now AS timestamptz) ELSE CAST(:later AS timestamptz) END "
        "WHERE user_id = :u",
        u=guard.user_id,
        s=signal,
        now=NOW,
        later=NOW + timedelta(days=30),
    )


async def make_due(h: Harness, guard: LinkGuard, signal: str) -> None:
    await h.x(
        "UPDATE lastfm_signal_sync SET next_due_at = :now WHERE user_id = :u AND signal = :s",
        u=guard.user_id,
        s=signal,
        now=NOW,
    )


# 5. Pasada de loved_full --------------------------------------------------------------------------


def paged_loved(params: dict[str, str]) -> httpx.Response:
    page = int(params["page"])
    return httpx.Response(200, json=loved_body((f"artista{page}", "cancion"), page=page, total_pages=2))


async def test_loved_full_avanza_por_page_cursor_y_cierra_en_la_ultima(h: Harness) -> None:
    guard = await h.user()
    await only_due(h, guard, "loved_full")
    await h.x(
        "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, artist_name, "
        "seen_pass, normalizer_version) VALUES (:u, 'loved', '', 'vieja', 'vieja', 'Vieja', 0, 1)",
        u=guard.user_id,
    )
    h.responder = paged_loved
    reader = h.reader(calls_per_turn=1)

    assert await reader.run_turn() is True
    first = await h.sync(guard, "loved_full")
    assert (first["page_cursor"], first["current_pass"]) == (2, 1)
    assert h.requests[-1]["page"] == "1"
    assert ("loved", "", "vieja", "vieja") in await h.signal_rows(guard, "loved")

    assert await reader.run_turn() is True
    last = await h.sync(guard, "loved_full")
    assert last["page_cursor"] is None and last["last_outcome"] == "ok" and last["current_pass"] == 1
    assert [p["page"] for p in h.requests] == ["1", "2"]
    assert await h.signal_rows(guard, "loved") == {
        ("loved", "", "artista1", "cancion"),
        ("loved", "", "artista2", "cancion"),
    }
    assert last["next_due_at"] == NOW + timedelta(days=7)


async def test_recent_lleva_from_de_treinta_dias(h: Harness) -> None:
    guard = await h.user()
    await only_due(h, guard, "recent")
    assert await h.reader().run_turn() is True
    assert h.methods() == ["user.getRecentTracks"]
    assert h.requests[0]["from"] == str(int((NOW - timedelta(days=30)).timestamp()))
    assert h.requests[0]["user"] == guard.username_key.title()
    assert await h.signal_rows(guard, "recent%") != set()


# 6. Errores ---------------------------------------------------------------------------------------


async def populated_recent(h: Harness, guard: LinkGuard) -> set[tuple]:
    await only_due(h, guard, "recent")
    assert await h.reader().run_turn() is True
    rows = await h.signal_rows(guard, "recent%")
    assert rows
    await make_due(h, guard, "recent")
    h.requests.clear()
    return rows


async def test_unknown_user_conserva_senales_marca_failing_since_y_no_toca_el_vinculo(h: Harness) -> None:
    guard = await h.user()
    before_rows = await populated_recent(h, guard)
    link_before = await h.link_row(guard)
    h.responder = error_responder(6)

    assert await h.reader().run_turn() is True

    sync = await h.sync(guard, "recent")
    assert await h.signal_rows(guard, "recent%") == before_rows
    assert sync["last_outcome"] == "unknown_user" and sync["failing_since"] == NOW
    assert sync["consecutive_failures"] == 0 and sync["next_due_at"] == NOW + timedelta(hours=24)
    assert await h.link_row(guard) == link_before


async def test_un_29_no_suma_fallo_baja_r_abre_el_disyuntor_y_acaba_el_turno(h: Harness) -> None:
    guard = await h.user()
    await only_due(h, guard, "recent")
    await make_due(h, guard, "top_artists_1month")
    h.responder = error_responder(29)

    assert await h.reader(calls_per_turn=3).run_turn() is True

    assert len(h.requests) == 1, "el 29 acaba el turno aunque queden llamadas y trabajo vencido"
    assert (await h.sync(guard, "recent"))["consecutive_failures"] == 0
    state = (await h.q("SELECT rate_per_second, rate_limited_until, consecutive_rate_limits FROM lastfm_instance_state"))[0]
    assert state["rate_per_second"] < 1.0
    assert state["rate_limited_until"] is not None and state["consecutive_rate_limits"] == 1
    assert (await h.gate.state()).breaker_open

    # Con el disyuntor abierto, el turno no sale: ni siquiera se reclama.
    stamp = await h.last_turn_at(guard)
    assert await h.reader().run_turn() is False
    assert len(h.requests) == 1
    assert await h.last_turn_at(guard) == stamp


async def test_malformado_no_borra_datos(h: Harness) -> None:
    guard = await h.user()
    before_rows = await populated_recent(h, guard)
    h.responder = lambda params: httpx.Response(200, json={"recenttracks": "no-es-un-objeto"})

    assert await h.reader().run_turn() is True

    sync = await h.sync(guard, "recent")
    assert await h.signal_rows(guard, "recent%") == before_rows
    assert sync["last_outcome"] == "malformed" and sync["consecutive_failures"] == 1
    assert sync["next_due_at"] > NOW


# 7. Desvincular durante la lectura ----------------------------------------------------------------


async def test_desvincular_durante_la_lectura_descarta_lo_leido_y_acaba_el_turno(h: Harness) -> None:
    guard = await h.user()
    await h.turns.claim_turn(NOW)
    loop = asyncio.get_running_loop()

    def unlink_then_answer(params: dict[str, str]) -> httpx.Response:
        asyncio.run_coroutine_threadsafe(
            h.x("DELETE FROM lastfm_link WHERE user_id = :u", u=guard.user_id), loop
        ).result(10)
        return default_responder(params)

    h.responder = unlink_then_answer
    assert await h.reader(calls_per_turn=5).run_turn() is True

    assert len(h.requests) == 1, "sin llamadas de más tras el descarte"
    assert await h.signal_rows(guard) == set()
    outcomes = await h.q("SELECT last_outcome FROM lastfm_signal_sync WHERE user_id = :u", u=guard.user_id)
    assert all(row["last_outcome"] is None for row in outcomes)
    # El usuario sólo sale por el vínculo vivo.
    assert await h.turns.claim_turn(NOW + timedelta(seconds=1)) is None
    assert await h.reader().run_turn() is False


# 8. Sin permiso -----------------------------------------------------------------------------------


async def test_sin_permiso_cede_sin_leer_ni_escribir_y_deja_sellado_last_turn_at(h: Harness) -> None:
    guard = await h.user()
    h.pacer_clock = PacerClock(generous=False)

    assert await h.reader().run_turn() is False

    assert h.requests == []
    assert await h.signal_rows(guard) == set()
    outcomes = await h.q("SELECT last_outcome FROM lastfm_signal_sync WHERE user_id = :u", u=guard.user_id)
    assert all(row["last_outcome"] is None for row in outcomes)
    # Medido: `claim_turn` ya selló el turno; el usuario pasa al final de la cola sin haber leído.
    assert await h.last_turn_at(guard) == NOW


# Decisión del autor: turno doble sobre el mismo usuario -------------------------------------------


async def test_dos_turnos_a_la_vez_sobre_el_mismo_usuario_no_corrompen_pero_duplican_llamadas(h: Harness) -> None:
    guard = await h.user()
    await only_due(h, guard, "recent")
    # El primer turno se queda dentro de la llamada de red (con su reclamo ya confirmado) mientras entra el segundo.
    # Medido antes: dos reclamos *simultáneos* no se solapan (`SKIP LOCKED` da `None` al segundo); el hueco
    # es el que queda entre el commit del reclamo y la escritura.
    entered, release = threading.Event(), threading.Event()
    calls = []

    def hold_first(params: dict[str, str]) -> httpx.Response:
        calls.append(params)
        if len(calls) == 1:
            entered.set()
            assert release.wait(10)
        return default_responder(params)

    h.responder = hold_first
    first, second = h.reader(), h.reader()
    first_turn = asyncio.create_task(first.run_turn())
    assert await asyncio.to_thread(entered.wait, 10)
    second_result = await second.run_turn()
    release.set()
    results = [await first_turn, second_result]

    # Medido: el reclamo no retiene nada durante la red, así que los dos turnos leen la misma señal.
    assert results == [True, True]
    assert h.methods() == ["user.getRecentTracks", "user.getRecentTracks"]
    rows = await h.q("SELECT count(*) AS n FROM personalization_signal WHERE user_id = :u", u=guard.user_id)
    assert rows[0]["n"] == 2, "un artista y una pista; reemplazo por conjunto: la segunda escritura deja lo mismo, sin duplicados"


async def test_dos_barridos_loved_full_que_se_cruzan_descartan_la_pagina_del_perdedor(h: Harness) -> None:
    """Lo que el `LinkGuard` no cubre: dos workers con la misma foto de `due_signals` abren dos barridos."""
    guard = await h.user()
    await only_due(h, guard, "loved_full")
    one = await h.signals.start_loved_sweep(guard, next_due_at=NOW + timedelta(days=7))
    two = await h.signals.start_loved_sweep(guard, next_due_at=NOW + timedelta(days=7))
    assert (one, two) == (1, 2)
    page = dict(now=NOW, next_due_at=NOW + timedelta(days=7), total_pages=2, total=0, rows=[])
    lost = await h.signals.record_loved_page(guard, sweep_pass=one, page=1, **page)
    kept = await h.signals.record_loved_page(guard, sweep_pass=two, page=1, **page)
    assert (lost.applied, kept.applied) == (False, True)


# 8. CF3: un valor que la base rechaza no repite la llamada a Last.fm ------------------------------


async def test_cf3_un_valor_que_la_base_rechaza_avanza_next_due_at_y_no_repite_la_llamada(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    guard = await h.user()
    await only_due(h, guard, "top_artists_1month")

    def overflowing_rows(rows, period):  # noqa: ANN001, ANN202
        # Se salta el parser (CF1 ya filtra int4): `playcount` no cabe en integer y la base lo rechaza de verdad.
        return [SignalRow("top_artist", period, "artista", "", "Artista", None, 2**40, 1, None)]

    monkeypatch.setattr("melora.worker.signal_reader.top_artist_rows", overflowing_rows)
    reader = h.reader()

    assert await reader.run_turn() is True
    assert await reader.run_turn() is False  # nada vencido: no vuelve a llamar

    sync = await h.sync(guard, "top_artists_1month")
    assert sync["last_outcome"] == "malformed" and sync["consecutive_failures"] == 1
    assert sync["next_due_at"] > NOW
    assert len(h.requests) == 1
    assert await h.signal_rows(guard, "top_artist") == set()


# 9. CF5: turnos sin llamadas, adelanto explícito y retroceso del grafo ------------------------------


async def quiet_user(h: Harness) -> LinkGuard:
    """Usuario con las filas de arranque creadas y ninguna señal vencida."""
    guard = await h.user()
    await h.turns.claim_turn(NOW)
    await h.x(
        "UPDATE lastfm_signal_sync SET next_due_at = :later, last_success_at = :now WHERE user_id = :u",
        u=guard.user_id,
        later=NOW + timedelta(days=30),
        now=NOW,
    )
    return guard


async def evaluated_at(h: Harness, guard: LinkGuard):
    rows = await h.q("SELECT evaluated_at FROM personalization_readiness WHERE user_id = :u", u=guard.user_id)
    return rows[0]["evaluated_at"]


async def test_cf5_un_put_de_ajustes_se_evalua_en_el_siguiente_ciclo_sin_llamar_a_lastfm(h: Harness) -> None:
    guard = await quiet_user(h)
    await h.x(
        "UPDATE personalization_readiness SET next_eval_at = :later, evaluated_at = NULL WHERE user_id = :u",
        u=guard.user_id,
        later=NOW + timedelta(hours=6),
    )
    reader = h.reader(with_graph=True)

    assert await reader.run_turn() is False
    assert await evaluated_at(h, guard) is None, "nada vencido: no se evalúa"

    # Lo que hace `PUT settings`: adelantar `next_eval_at` (`personalization_settings._BRING_FORWARD`).
    await h.x("UPDATE personalization_readiness SET next_eval_at = :now WHERE user_id = :u", u=guard.user_id, now=NOW)

    assert await reader.run_turn() is False  # sin llamadas
    assert await evaluated_at(h, guard) == NOW
    assert h.requests == []


async def test_cf5_una_semilla_con_error_persistente_no_evalua_en_cada_ciclo(h: Harness) -> None:
    guard = await quiet_user(h)
    async with h.owner.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, artist_name, "
                "playcount, seen_pass, normalizer_version) VALUES (:u, 'top_artist', 'overall', 'alpha', '', 'Alpha', "
                "10, 0, 1)"
            ),
            {"u": guard.user_id},
        )
    def similar_fails(params: dict[str, str]) -> httpx.Response:
        if params["method"] == "artist.getSimilar":
            return httpx.Response(200, json={"error": 16, "message": "x"})
        if params["method"] == "artist.getTopTracks":
            return httpx.Response(
                200,
                json={"toptracks": {"track": [{"name": "Uno", "@attr": {"rank": "1"}}], "@attr": {"artist": "Alpha"}}},
            )
        return httpx.Response(
            200, json={"toptags": {"tag": [{"name": "rock", "count": "100"}], "@attr": {"artist": "Alpha"}}}
        )

    h.responder = similar_fails
    clock = [NOW]
    reader = h.reader(with_graph=True, clock=lambda: clock[0])

    # Qué turnos llamaron a Last.fm y cuáles pidieron `similar`: el reparto de las llamadas de los otros tipos
    # entre turnos depende de lo que ya hubiera en `lastfm_artist_cache` (con la tabla vacía caen en turnos
    # distintos, 0/10/20/... s), así que la prueba no puede suponer en qué turnos caen; mide contra los turnos
    # con llamadas, que es lo que de verdad se afirma.
    evaluations: list[datetime] = []
    call_turns: list[datetime] = []
    similar_attempts: list[datetime] = []
    for _ in range(40):  # 400 s con ciclos de 10 s
        before = len(h.requests)
        await reader.run_turn()
        made = h.requests[before:]
        if made:
            call_turns.append(clock[0])
        if any(params["method"] == "artist.getSimilar" for params in made):
            similar_attempts.append(clock[0])
        stamp = await evaluated_at(h, guard)
        if stamp is not None and (not evaluations or stamp != evaluations[-1]):
            evaluations.append(stamp)
        clock[0] += timedelta(seconds=10)

    # Sólo evalúan los turnos con llamadas (antes eran 40): ningún sello cae fuera de ellos, y `similar`
    # se reintenta en 0, 60 y 180 s como mucho.
    assert evaluations, "la semilla debió evaluarse al menos una vez"
    assert set(evaluations) <= set(call_turns), (evaluations, call_turns)
    assert len(call_turns) <= 3 + len(GRAPH_KINDS) * 2, call_turns  # no una por ciclo; cota holgada, no exacta
    assert len(similar_attempts) <= 3, similar_attempts
    assert evaluations[-1] <= NOW + timedelta(seconds=180), "estancada la semilla, ya no hay más evaluaciones"
    gaps = [later - earlier for earlier, later in zip(similar_attempts, similar_attempts[1:])]
    assert all(gap >= timedelta(seconds=60) for gap in gaps), gaps  # el retroceso espacia los intentos
    # A los fallos repetidos la semilla deja de esperarse: el barrido inicial se da por hecho.
    rows = await h.q("SELECT initial_sweep_done_at FROM personalization_readiness WHERE user_id = :u", u=guard.user_id)
    assert rows[0]["initial_sweep_done_at"] is not None


# 9. Duraciones de los mixes (M23b S3c-2) ----------------------------------------------------------


async def quiet_user_with_demand(h: Harness, demand: str) -> LinkGuard:
    """Vinculado, sin señales ni grafo ni evaluación vencidos; sólo con (o sin) demanda de mixes."""
    guard = await h.user()
    await only_due(h, guard, "recent")
    await h.x(
        "UPDATE lastfm_signal_sync SET next_due_at = CAST(:later AS timestamptz) WHERE user_id = :u",
        u=guard.user_id,
        later=NOW + timedelta(days=30),
    )
    await h.x(
        "UPDATE personalization_readiness SET next_eval_at = CAST(:later AS timestamptz) WHERE user_id = :u",
        u=guard.user_id,
        later=NOW + timedelta(days=30),
    )
    await h.x(
        "INSERT INTO mix_generation_state (user_id, demand, not_before) VALUES (:u, :d, :n)",
        u=guard.user_id,
        d=demand,
        n=NOW,
    )
    return guard


def duration_reader(h: Harness, turns: SignalTurnStore, key: tuple[str, str]) -> SignalReader:
    requests = (DurationRequest(key, "Alpha", "Uno"),)

    async def demand(user_id):  # noqa: ANN001, ANN202
        return requests

    def handler(request: httpx.Request) -> httpx.Response:
        params = {name: values[0] for name, values in parse_qs(request.content.decode()).items()}
        h.requests.append(params)
        return httpx.Response(200, json={"track": {"name": "Uno", "duration": "215000"}})

    return SignalReader(
        turns,
        h.signals,
        h.gate,
        make_pacer(h.worker, h.pacer_clock),
        LastFmClient(_CREDENTIALS, httpx.Client(transport=httpx.MockTransport(handler))),
        calls_per_turn=3,
        idle_seconds=0.0,
        clock=lambda: NOW,
        jitter=lambda: 0.0,
        duration_demand=demand,
        duration_store=PostgresTrackDurationStore(h.worker),
    )


async def test_un_usuario_con_demanda_y_sin_otro_trabajo_recibe_turno_y_guarda_la_duracion(h: Harness) -> None:
    key = (f"alpha-{uuid.uuid4().hex[:8]}", "uno")
    guard = await quiet_user_with_demand(h, "initial")
    turns = SignalTurnStore(h.worker, duration_demand=True)
    try:
        assert await h.turns.claim_turn(NOW + timedelta(seconds=1)) is None  # sin la condición no hay turno
        assert await duration_reader(h, turns, key).run_turn() is True
        assert h.methods() == ["track.getInfo"]
        assert h.requests[0]["autocorrect"] == "0" and h.requests[0]["artist"] == "Alpha"
        rows = await h.q(
            "SELECT duration_s, source FROM lastfm_track_duration WHERE artist_key = :a AND title_key = :t",
            a=key[0],
            t=key[1],
        )
        assert [(r["duration_s"], r["source"]) for r in rows] == [(215, "track_get_info")]
        assert guard.user_id in h.user_ids
    finally:
        await h.x("DELETE FROM lastfm_track_duration WHERE artist_key = :a", a=key[0])


async def test_sin_demanda_o_en_reposo_el_claim_no_da_turno(h: Harness) -> None:
    guard = await quiet_user_with_demand(h, "none")
    turns = SignalTurnStore(h.worker, duration_demand=True)
    assert await turns.claim_turn(NOW + timedelta(seconds=1)) is None
    await h.x("UPDATE mix_generation_state SET demand = 'initial' WHERE user_id = :u", u=guard.user_id)
    assert await turns.claim_turn(NOW + timedelta(seconds=2), idle_users={guard.user_id}) is None
    claimed = await turns.claim_turn(NOW + timedelta(seconds=3))
    assert claimed is not None and claimed.guard == guard
