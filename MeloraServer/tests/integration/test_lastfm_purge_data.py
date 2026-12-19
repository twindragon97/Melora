"""`melora lastfm purge-data` contra PostgreSQL real.

Es una purga de instancia: borra de todos los usuarios y de las cachés compartidas. Cada prueba empieza
purgando para que los recuentos exactos no dependan de lo que dejaran otras pruebas en `melora_ci`.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import text

from melora.entrypoints.cli import main
from melora.lastfm import instance_purge
from melora.platform import config
from melora.lastfm.link_notify import ACCOUNT_LINKS_CHANNEL
from melora.lastfm.instance_purge import InstancePurgeCounts, PurgeLockTimeout, purge_instance_lastfm_data
from melora.lastfm.signal_store import LinkGuard
from tests.integration.test_signal_purge import P, p  # noqa: F401  (`p` es una fixture)

STEP_TIMEOUT = 30


@pytest.fixture(autouse=True)
def instance_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """El purgado escribe la marca de agua en el directorio de instancia, que aqui no es `/data/instance`.

    La orden (`main`) no recibe el directorio, asi que se sustituye la raiz que `security_journal_directory`
    devuelve; las llamadas directas podrian pasar `instance_directory=`, pero asi cubre las dos vias."""
    monkeypatch.setattr(config, "_INSTANCE_ROOT", tmp_path)

    # Este arnes dobla DOS puntos de costura, no uno: `flush` (que ya no controla nada por si solo, porque el
    # purgado no mira lo que devuelve) y `_unjournaled_generations` (el que decide `journal_flushed`: pregunta, por
    # cada generacion propia que el purgado dejo en el diario, si sigue sin volcar, `journaled_at IS NULL`; el
    # «techo anexado» del espejo es otra cosa y vive dentro de `flush`). Aqui este ultimo devuelve `[]`: «ninguna
    # generacion propia queda sin volcar».
    # POR TANTO, el `code == 0` de las pruebas de este fichero lo GARANTIZA EL DOBLE, no el vaciado real, y
    # **el vaciado del diario NO esta cubierto aqui** salvo por `test_con_yes_con_una_generacion_sin_volcar_sale_con_1`
    # (que solo prueba la reaccion del comando).
    # HUECO CONOCIDO: NINGUNA prueba ejecuta el purgado con el `flush` real y la consulta real juntos. Hoy esta
    # cubierto por separado: `flush` en las pruebas del propio `flush`, y el purgado con generaciones reales en
    # `tests/unit/test_lastfm_instance_purge_journal.py`, pero este ultimo TAMBIEN dobla el encolado, el vaciado y
    # la consulta, asi que no demuestra la cadena entera. Los cinco ficheros que invocan el purgado doblan al menos
    # el vaciado.
    async def nothing_pending(engine: object, generations: list[int]) -> list[int]:
        return []

    monkeypatch.setattr(instance_purge, "_unjournaled_generations", nothing_pending)

    async def flush_everything(engine: object, journal_file: Path) -> int:
        # Por que hace falta el doble de `flush`
        #
        # Por que hace falta el doble, verificado por el orquestador leyendo `writer.flush`: `flush` se detiene en
        # el primer hueco y exige que el fichero cuadre con el espejo. Al redirigir el directorio de instancia a un
        # `tmp_path` vacio, el espejo lleva las filas que siembra la propia prueba y el fichero esta vacio, asi que
        # NO PUEDE cuadrar por construccion -- no es un defecto del vaciado, es el precio de redirigir el
        # directorio. El purgado comprueba el retorno del vaciado, y por eso aqui hace falta decirlo
        # explicitamente en vez de ignorarlo.
        return 10**6

    monkeypatch.setattr(instance_purge, "flush", flush_everything)
    return tmp_path


WAIT_BLOCKED_SECONDS = 10.0
#: `graph` (artista 1 + 6 similares + 4 etiquetas), una etiqueta con 2 pistas, una duración y una resolución.
CACHE_ROWS = 11 + 3 + 1 + 1
PRIVATE_TABLES = (
    "personalization_signal",
    "lastfm_signal_sync",
    "personalization_readiness",
    "mix",
    "mix_item",
    "recommendation_set",
    "recommendation_item",
    "lastfm_link",
    "lastfm_link_pending",
    "scrobble_outbox",
    "lastfm_love_queue",
    "lastfm_love_sent",
)
SHARED_TABLES = (
    "graph_artist",
    "graph_similar_artist",
    "graph_artist_tag",
    "graph_tag",
    "graph_tag_track",
    "graph_track_duration",
    "mix_candidate_resolution",
    "lastfm_cache_usage",
)


async def _seed_shared(p: P, key: str) -> None:
    await p.graph(key)
    await p.seed_shared(key)
    tag_key = f"tag-{key}"
    await p.x(
        "INSERT INTO graph_tag (tag_key, tag_name, normalizer_version) VALUES (:k, 'Rock', 1)", k=tag_key
    )
    for rank in (1, 2):
        await p.x(
            "INSERT INTO graph_tag_track (tag_key, artist_key, title_key, artist_name, title, rank) "
            "VALUES (:k, :a, :t, 'Artista', 'Titulo', :r)",
            k=tag_key,
            a=f"{key}-a{rank}",
            t=f"t{rank}",
            r=rank,
        )
    await p.x(
        "INSERT INTO mix_candidate_resolution (artist_key, title_key, normalizer_version, outcome, checked_at) "
        "VALUES (:k, 'titulo', 1, 'no_match', now())",
        k=key,
    )
    await p.x(
        "INSERT INTO lastfm_cache_usage (category, bytes) VALUES ('graph', 10) "
        "ON CONFLICT (category) DO UPDATE SET bytes = 10"
    )


async def _seed_link_side(p: P, guard: LinkGuard) -> None:
    """Vínculo pendiente, un scrobble sin enviar y la cola de loved (pendiente y enviado)."""
    await p.pending(guard)
    await p.x(
        "INSERT INTO scrobble_outbox (id, user_id, listen_id, artist, track, timestamp_utc) "
        "VALUES (:i, :u, :l, 'A', 'T', now())",
        i=uuid.uuid4(),
        u=guard.user_id,
        l=uuid.uuid4(),
    )
    queued = await p.track(await p.artist(p.name("QArtist")), p.name("QTrack"))
    sent = await p.track(await p.artist(p.name("SArtist")), p.name("STrack"))
    await p.x(
        "INSERT INTO lastfm_love_queue (user_id, track_id, action, artist, track) VALUES (:u, :t, 'love', 'A', 'T')",
        u=guard.user_id,
        t=queued,
    )
    await p.x(
        "INSERT INTO lastfm_love_sent (user_id, track_id, artist, track, sent_at) VALUES (:u, :t, 'A', 'T', now())",
        u=guard.user_id,
        t=sent,
    )


async def _seed_instance(p: P) -> tuple[LinkGuard, LinkGuard, str]:
    """Dos usuarios vinculados con todo lo personal y generado, y las cachés compartidas."""
    first = await p.user()
    second = await p.user()
    for guard in (first, second):
        await p.fill(guard)
        await p.seed_generated(guard)
        await _seed_link_side(p, guard)
    key = p.key("Purge")
    await _seed_shared(p, key)
    return first, second, key


async def _total(p: P, tables: tuple[str, ...]) -> int:
    return sum([(await p.q(f"SELECT count(*) AS n FROM {table}"))[0]["n"] for table in tables])


async def _last_audit(p: P) -> dict:
    rows = await p.q(
        "SELECT actor_kind, outcome, change_summary FROM audit_event WHERE action = 'lastfm.data_purged' "
        "ORDER BY occurred_at DESC LIMIT 1"
    )
    return dict(rows[0])


async def test_sin_yes_no_borra_nada_y_explica(p: P, capsys: pytest.CaptureFixture[str]) -> None:
    guard, _, key = await _seed_instance(p)

    code = await asyncio.wait_for(asyncio.to_thread(main, ["lastfm", "purge-data"]), STEP_TIMEOUT)

    assert code == 0
    assert "--yes" in capsys.readouterr().out
    assert await p.shape(guard) == (3, 2, 1, 1)
    assert await p.cache_intact(key)
    assert await p.generated_shape(guard) == (1, 1, 1, 1, 1)
    assert await p.link_row(guard) is not None


async def test_con_yes_desde_la_orden_borra_e_informa(p: P, capsys: pytest.CaptureFixture[str]) -> None:
    await purge_instance_lastfm_data(p.owner)
    guard, _, _ = await _seed_instance(p)

    code = await asyncio.wait_for(asyncio.to_thread(main, ["lastfm", "purge-data", "--yes"]), STEP_TIMEOUT)

    assert code == 0
    out = capsys.readouterr().out
    assert "Borrado:" in out
    for expected in (
        "vínculos 2", "vínculos pendientes 2", "outbox de scrobbles 2", "cola de loved 2", "loved enviados 2",
        "Se han borrado los vínculos con Last.fm y su sesión", "volver a vincular",
    ):
        assert expected in out
    assert "Se conservan los ajustes, los vínculos" not in out
    assert (await p.shape(guard))[:3] == (0, 0, 0)


async def test_con_yes_con_una_generacion_sin_volcar_sale_con_1_y_lo_avisa(
    p: P, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    await purge_instance_lastfm_data(p.owner)
    guard, _, _ = await _seed_instance(p)
    received: list[list[int]] = []

    async def one_pending(engine: object, generations: list[int]) -> list[int]:
        received.append(list(generations))
        return generations[:1]

    monkeypatch.setattr(instance_purge, "_unjournaled_generations", one_pending)

    code = await asyncio.wait_for(asyncio.to_thread(main, ["lastfm", "purge-data", "--yes"]), STEP_TIMEOUT)

    captured = capsys.readouterr()
    assert received and len(received[0]) == 2  # una generacion por usuario vinculado: el punto de costura se ejercio
    assert code == 1
    # El aviso del diario, no «stderr no vacio»: la rama del fallo de la marca de agua tambien sale con 1 y escribe
    # en stderr, y no debe poder pasar por esta.
    assert "no se pudo confirmar que las líneas del diario de seguridad llegaran al fichero" in captured.err
    assert "marca de agua" not in captured.err
    assert "Borrado:" in captured.out  # el purgado SI se hizo: solo el vaciado quedo corto
    assert (await p.shape(guard))[:3] == (0, 0, 0)


async def test_con_yes_borra_todo_de_todos_vinculos_incluidos_y_conserva_ajustes_y_catalogo(p: P) -> None:
    await purge_instance_lastfm_data(p.owner)
    first, second, _ = await _seed_instance(p)
    track_title = f"%GenTrack%{p.tag}%"
    assert await p.shape(first) == (3, 2, 1, 1)

    link_events: list[dict] = []
    async with p.listening() as received:
        async with p.owner.connect() as listener:
            driver = (await listener.get_raw_connection()).driver_connection
            await driver.add_listener(ACCOUNT_LINKS_CHANNEL, lambda _c, _pid, _ch, body: link_events.append(json.loads(body)))
            counts = await asyncio.wait_for(purge_instance_lastfm_data(p.owner), STEP_TIMEOUT)
            first_notes = await p.notes(received, first)
            second_notes = await p.notes(received, second)

    assert counts == InstancePurgeCounts(
        signals=6,
        signal_syncs=4,
        readiness=2,
        cache_rows=CACHE_ROWS,
        mixes=2,
        generation_states=2,
        recommendation_sets=2,
        links=2,
        link_pendings=2,
        scrobble_outbox=2,
        love_queue=2,
        love_sent=2,
        loved_items=0,
        loved_syncs=0,
        loved_cases=0,
        affected_users=2,
    )
    assert await _total(p, PRIVATE_TABLES) == 0
    assert await _total(p, SHARED_TABLES) == 0
    # El estado de generación no se borra: sube la época de cada fila y la demanda vuelve a `none`.
    states = await p.q("SELECT purge_epoch, demand FROM mix_generation_state")
    assert [(row["purge_epoch"], row["demand"]) for row in states] == [(1, "none")] * 2
    for guard in (first, second):
        assert (await p.snapshot(guard))["settings"] == [{"use_listening_history": False}]
        assert await p.link_row(guard) is None
    assert len(await p.q("SELECT 1 FROM track WHERE title LIKE :t", t=track_title)) >= 2
    for notes in (first_notes, second_notes):
        assert [{k: v for k, v in n.items() if k != "user_id"} for n in notes] == [
            {"state": "insufficient", "reason_code": "not_linked"}
        ]
    mine = {str(first.user_id), str(second.user_id)}
    assert sorted(e["user_id"] for e in link_events if e["user_id"] in mine) == sorted(mine)
    assert {e["state"] for e in link_events} == {"unlinked"}


GRAPH_TABLES = (
    "graph_similar_artist",
    "graph_artist_tag",
    "graph_artist_top_track",
    "graph_artist",
    "graph_tag_track",
    "graph_tag",
    "graph_track_duration",
)


async def _seed_listenbrainz(p: P, key: str) -> None:
    """Una fila de ListenBrainz en cada una de las siete tablas del grafo."""
    tag_key = f"lbtag-{key}"
    await p.x(
        "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version) "
        "VALUES ('listenbrainz', :k, :k, 1)",
        k=key,
    )
    await p.x(
        "INSERT INTO graph_similar_artist (provider, artist_key, similar_key, similar_name, match) "
        "VALUES ('listenbrainz', :k, 'otro', 'otro', 0.5)",
        k=key,
    )
    await p.x(
        "INSERT INTO graph_artist_tag (provider, artist_key, tag_key, tag_name, weight) "
        "VALUES ('listenbrainz', :k, :t, :t, 10)",
        k=key,
        t=tag_key,
    )
    await p.x(
        "INSERT INTO graph_artist_top_track (provider, artist_key, title_key, title, rank) "
        "VALUES ('listenbrainz', :k, 'titulo', 'Titulo', 1)",
        k=key,
    )
    await p.x(
        "INSERT INTO graph_tag (provider, tag_key, tag_name, normalizer_version) VALUES ('listenbrainz', :t, 'Rock', 1)",
        t=tag_key,
    )
    await p.x(
        "INSERT INTO graph_tag_track (provider, tag_key, artist_key, title_key, artist_name, title, rank) "
        "VALUES ('listenbrainz', :t, :k, 'titulo', 'Artista', 'Titulo', 1)",
        t=tag_key,
        k=key,
    )
    await p.x(
        "INSERT INTO graph_track_duration (provider, artist_key, title_key, normalizer_version, duration_s, source, "
        "checked_at, expires_at) VALUES ('listenbrainz', :k, 'titulo', 1, 200, 'track_get_info', now(), "
        "now() + interval '30 days')",
        k=key,
    )


async def test_la_purga_conserva_las_filas_de_listenbrainz_y_borra_las_de_lastfm(p: P) -> None:
    await purge_instance_lastfm_data(p.owner)
    _, _, lastfm_key = await _seed_instance(p)
    listenbrainz_key = p.key("PurgeLb")
    try:
        await _seed_listenbrainz(p, listenbrainz_key)

        await purge_instance_lastfm_data(p.owner)

        for table in GRAPH_TABLES:
            surviving = await p.q(f"SELECT provider FROM {table}")
            assert surviving and {row["provider"] for row in surviving} == {"listenbrainz"}, table
        assert await _total(p, ("mix_candidate_resolution", "lastfm_cache_usage")) == 0
        assert not await p.cache_intact(lastfm_key)
    finally:
        for table in GRAPH_TABLES:
            await p.x(f"DELETE FROM {table} WHERE provider = 'listenbrainz'")


async def test_el_usuario_sin_vinculo_queda_not_linked(p: P) -> None:
    await purge_instance_lastfm_data(p.owner)
    guard = await p.user()
    await p.fill(guard)
    await p.x("DELETE FROM lastfm_link WHERE user_id = :u", u=guard.user_id)

    async with p.listening() as received:
        await asyncio.wait_for(purge_instance_lastfm_data(p.owner), STEP_TIMEOUT)
        notes = await p.notes(received, guard)

    assert [{k: v for k, v in n.items() if k != "user_id"} for n in notes] == [
        {"state": "insufficient", "reason_code": "not_linked"}
    ]


async def test_escribe_la_auditoria_con_los_recuentos_y_sin_usuarios(p: P) -> None:
    await purge_instance_lastfm_data(p.owner)
    await _seed_instance(p)

    await purge_instance_lastfm_data(p.owner)

    entry = await _last_audit(p)
    assert entry["actor_kind"] == "system" and entry["outcome"] == "succeeded"
    assert entry["change_summary"] == {
        "signal_count": 6,
        "signal_sync_count": 4,
        "readiness_count": 2,
        "cache_row_count": CACHE_ROWS,
        "mix_count": 2,
        "mix_generation_state_count": 2,
        "recommendation_set_count": 2,
        "link_count": 2,
        "link_pending_count": 2,
        "scrobble_outbox_count": 2,
        "love_queue_count": 2,
        "love_sent_count": 2,
        "loved_item_count": 0,
        "loved_sync_count": 0,
        "loved_case_count": 0,
        "affected_user_count": 2,
    }


async def test_es_idempotente_la_segunda_vez_da_cero(p: P) -> None:
    await _seed_instance(p)
    await purge_instance_lastfm_data(p.owner)

    counts = await asyncio.wait_for(purge_instance_lastfm_data(p.owner), STEP_TIMEOUT)

    # Lo único que la segunda vez vuelve a tocar son las filas del estado de generación, que no se borran:
    # cada purga sube su época, y con ellas se cuentan sus dos usuarios.
    assert counts == replace(InstancePurgeCounts(*([0] * 16)), generation_states=2, affected_users=2)
    assert (await _last_audit(p))["change_summary"]["signal_count"] == 0
    states = await p.q("SELECT purge_epoch FROM mix_generation_state")
    assert [row["purge_epoch"] for row in states] == [2, 2]


async def _hold_link_share(p: P, guard: LinkGuard):
    """Conexión del worker con la transacción abierta y `lastfm_link FOR SHARE`, como todos sus escritores."""
    connection = await p.worker.connect()
    await connection.execute(text("SELECT 1 FROM lastfm_link WHERE user_id = :u FOR SHARE"), {"u": guard.user_id})
    return connection


async def _wait_until_blocked(p: P) -> None:
    deadline = asyncio.get_running_loop().time() + WAIT_BLOCKED_SECONDS
    while True:
        # `pg_locks` es visible para cualquier rol; `pg_stat_activity` oculta las sesiones de otros roles.
        if (await p.q("SELECT count(*) AS n FROM pg_locks WHERE NOT granted"))[0]["n"] >= 1:
            return
        assert asyncio.get_running_loop().time() < deadline, "la purga no llegó a esperar"
        await asyncio.sleep(0.02)


async def test_la_purga_espera_al_escritor_del_worker_y_borra_lo_que_este_escribio(p: P) -> None:
    await purge_instance_lastfm_data(p.owner)
    guard = await p.user()
    await p.fill(guard)
    writer = await _hold_link_share(p, guard)
    try:
        purging = asyncio.create_task(purge_instance_lastfm_data(p.owner))
        await _wait_until_blocked(p)
        assert not purging.done()

        await writer.execute(
            text(
                "INSERT INTO personalization_signal (user_id, kind, period, artist_key, title_key, artist_name, "
                "playcount, seen_pass, normalizer_version) VALUES (:u, 'top_artist', 'overall', 'tardia', '', "
                "'tardia', 1, 0, 1)"
            ),
            {"u": guard.user_id},
        )
        await writer.commit()
    finally:
        await writer.close()

    await asyncio.wait_for(purging, WAIT_BLOCKED_SECONDS)

    assert await p.signal_rows(guard) == set()
    assert await p.shape(guard) == (0, 0, 0, 1)  # los ajustes se conservan


async def test_si_el_bloqueo_no_se_suelta_la_purga_falla_y_no_deja_nada_a_medias(p: P) -> None:
    await purge_instance_lastfm_data(p.owner)
    guard, _, key = await _seed_instance(p)
    writer = await _hold_link_share(p, guard)
    try:
        with pytest.raises(PurgeLockTimeout):
            await asyncio.wait_for(purge_instance_lastfm_data(p.owner, lock_timeout="300ms"), STEP_TIMEOUT)
    finally:
        await writer.rollback()
        await writer.close()

    assert await p.shape(guard) == (3, 2, 1, 1)
    assert await p.cache_intact(key)
    assert await p.generated_shape(guard) == (1, 1, 1, 1, 1)
    assert await p.link_row(guard) is not None


async def test_la_orden_informa_del_fallo_de_bloqueo_y_sale_con_error(
    p: P, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    await purge_instance_lastfm_data(p.owner)
    guard, _, _ = await _seed_instance(p)

    async def short_timeout(engine):  # type: ignore[no-untyped-def]
        return await purge_instance_lastfm_data(engine, lock_timeout="300ms")

    monkeypatch.setattr("melora.lastfm.instance_purge.purge_instance_lastfm_data", short_timeout)
    writer = await _hold_link_share(p, guard)
    try:
        code = await asyncio.wait_for(asyncio.to_thread(main, ["lastfm", "purge-data", "--yes"]), STEP_TIMEOUT)
    finally:
        await writer.rollback()
        await writer.close()

    captured = capsys.readouterr()
    assert code == 1
    assert "No se ha borrado nada" in captured.err
    assert "PurgeLockTimeout" not in captured.err and str(guard.user_id) not in captured.err + captured.out
    assert await p.shape(guard) == (3, 2, 1, 1)


async def test_un_unlink_concurrente_no_se_interbloquea_con_la_purga(p: P) -> None:
    await purge_instance_lastfm_data(p.owner)
    guard = await p.user()
    await p.fill(guard)
    async with p.owner.connect() as unlinker:
        # Como el unlink real: bloquea su fila y después la borra, todo en la misma transacción.
        await unlinker.execute(text("SELECT 1 FROM lastfm_link WHERE user_id = :u FOR UPDATE"), {"u": guard.user_id})
        purging = asyncio.create_task(purge_instance_lastfm_data(p.owner))
        await _wait_until_blocked(p)
        assert not purging.done()

        await unlinker.execute(text("DELETE FROM lastfm_link WHERE user_id = :u"), {"u": guard.user_id})
        await unlinker.commit()

    await asyncio.wait_for(purging, WAIT_BLOCKED_SECONDS)  # un `DeadlockDetectedError` saldría aquí

    assert await p.shape(guard) == (0, 0, 0, 1)
    assert await p.link_row(guard) is None
