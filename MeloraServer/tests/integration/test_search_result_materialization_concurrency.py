"""`materialize_search_result` (M7 T5) con concurrencia real contra PostgreSQL.

Las 9 pruebas deterministas de `test_search_result_materialization.py` inyectan
la carrera con un espía; estas la provocan: varias tareas, cada una con su
conexión, se sincronizan con un `asyncio.Barrier` justo antes de las escrituras
(tras el tope y R0, en el paso del artista) y entran juntas a la transaccion.
La barrera solo retiene a las tareas de la prueba; la base decide quien gana.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections import Counter
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

import melora.catalog.search_result_materialization as materialization
from melora.audit.search_result_audit import SearchResultDailyCapReachedError
from melora.platform.config import Settings
from melora.providers.catalog import ArtistRef, SongDetails
from tests.integration.test_search_result_materialization import (  # noqa: F401 (fixtures)
    _CONFIRMED,
    _CreditProvider,
    _HIGH_ARTIST_ID,
    _LOW_ARTIST_ID,
    _REUSED,
    _SESSION_ID,
    _clean_database,
    _count,
    _details,
    _make_user,
    _owner_run,
    app_engine,
)

_ROUNDS = 20
_BARRIER_TIMEOUT_S = 30
_ROUND_TIMEOUT_S = 120
_BIG_CAP = 10_000
_CHANNEL_PROVIDER = _CreditProvider(ArtistRef("Rick Astley", "UC" + "h" * 22))
_RECORDING_INDEX = "ux_track_recording_video"
_MUTATION_ENV = "MELORA_RUN_SCHEMA_MUTATION_TESTS"


def _video_id(label: str, number: int) -> str:
    return f"{label}{number:0{11 - len(label)}d}"


class _Gate:
    """Retiene a `parties` tareas tras el paso del artista y cuenta las carreras perdidas."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, parties: int) -> None:
        self.lost_races = 0
        self.barrier = asyncio.Barrier(parties)
        original_find = materialization.resolve_artist_for_insert
        original_reuse = materialization._reuse_winner

        async def find_then_wait(*args: Any, **kwargs: Any):
            found = await original_find(*args, **kwargs)
            await asyncio.wait_for(self.barrier.wait(), _BARRIER_TIMEOUT_S)
            return found

        async def counted_reuse(*args: Any, **kwargs: Any):
            self.lost_races += 1
            return await original_reuse(*args, **kwargs)

        monkeypatch.setattr(materialization, "resolve_artist_for_insert", find_then_wait)
        monkeypatch.setattr(materialization, "_reuse_winner", counted_reuse)


async def _gather(engine: AsyncEngine, clicks: list[tuple[uuid.UUID, SongDetails]], cap: int):
    """Una tarea por clic; devuelve resultados o excepciones, en el orden de `clicks`."""
    tasks = [
        materialization.materialize_search_result(
            engine,
            user_id=user,
            session_id=_SESSION_ID,
            details=details,
            cap=cap,
            provider=_CHANNEL_PROVIDER,  # type: ignore[arg-type]
        )
        for user, details in clicks
    ]
    return await asyncio.wait_for(
        asyncio.gather(*tasks, return_exceptions=True), _ROUND_TIMEOUT_S
    )


async def _orphan_artists(settings: Settings) -> int:
    rows = await _owner_run(
        settings,
        "SELECT count(*) AS n FROM artist a WHERE NOT EXISTS "
        "(SELECT 1 FROM track t WHERE t.primary_artist_id = a.id) "
        "OR NOT EXISTS (SELECT 1 FROM track_artist ta WHERE ta.artist_id = a.id)",
    )
    return int(rows[0]["n"])


async def _audit_counts(settings: Settings, user_id: uuid.UUID) -> Counter[str]:
    rows = await _owner_run(
        settings,
        "SELECT action, count(*) AS n FROM audit_event "
        "WHERE actor_user_id = :u AND action IN (:c, :r) GROUP BY action",
        {"u": user_id, "c": _CONFIRMED, "r": _REUSED},
    )
    return Counter({row["action"]: int(row["n"]) for row in rows})


async def _same_video_violations(
    settings: Settings, engine: AsyncEngine, gate_monkeypatch: pytest.MonkeyPatch, rounds: int
) -> tuple[list[str], int, int]:
    """Ejecuta `rounds` carreras de 2 clics sobre el mismo `video_id`; devuelve
    (violaciones de invariantes, rondas RS+RS-perdida, rondas RS+R0)."""
    user_a, user_b = await _make_user(settings), await _make_user(settings)
    violations: list[str] = []
    lost_rounds = 0
    plain_r0_rounds = 0
    for number in range(rounds):
        gate = _Gate(gate_monkeypatch, parties=2)
        video_id = _video_id("race", number)
        details = _details(video_id=video_id, author=f"Artist {number}")
        outcomes = await _gather(engine, [(user_a, details), (user_b, details)], _BIG_CAP)
        errors = [o for o in outcomes if isinstance(o, BaseException)]
        if errors:
            violations.append(f"ronda {number}: excepcion {errors[0]!r}")
            continue
        if outcomes[0].track_id != outcomes[1].track_id:
            violations.append(f"ronda {number}: track_id distintos")
        kinds = sorted(o.kind for o in outcomes)
        if kinds != ["created", "reused"]:
            violations.append(f"ronda {number}: kinds {kinds}")
        if gate.lost_races == 1:
            lost_rounds += 1
        else:
            plain_r0_rounds += 1
    tracks = await _count(settings, "track")
    recordings = await _count(settings, "track_recording")
    if tracks != rounds:
        violations.append(f"track: {tracks} != {rounds}")
    if recordings != rounds:
        violations.append(f"track_recording: {recordings} != {rounds}")
    orphans = await _orphan_artists(settings)
    if orphans:
        violations.append(f"artistas huerfanos: {orphans}")
    return violations, lost_rounds, plain_r0_rounds


async def test_dos_materializaciones_concurrentes_del_mismo_video_dejan_una_pista(
    test_db_env: Settings, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    violations, lost_rounds, plain_r0_rounds = await _same_video_violations(
        test_db_env, app_engine, monkeypatch, _ROUNDS
    )

    print(f"\nT5.1 rondas={_ROUNDS} RS+RS-perdida={lost_rounds} RS+R0={plain_r0_rounds}")
    assert violations == []
    # La barrera mete a los dos en el paso 3 con R0 vacio: sin la carrera real
    # esto seria RS+R0 y la prueba no probaria nada.
    assert (lost_rounds, plain_r0_rounds) == (_ROUNDS, 0)
    assert await _count(test_db_env, "artist") == _ROUNDS


@pytest.mark.skipif(
    os.environ.get(_MUTATION_ENV) != "1",
    reason=f"hace DROP INDEX en la base compartida; se lanza con {_MUTATION_ENV}=1",
)
async def test_sin_el_indice_unico_la_prueba_de_carrera_se_pone_roja(
    test_db_env: Settings, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sensibilidad (ADR-0020 §4.2): la misma carrera, sin el indice, viola invariantes.

    Opcional a proposito: borra `ux_track_recording_video` de `melora_ci` y lo
    recrea en `finally`. Si el proceso muere entre ambos pasos, ninguna migracion
    repone el indice y las pruebas siguientes mienten. Por eso solo corre con
    `MELORA_RUN_SCHEMA_MUTATION_TESTS=1` y comprueba el indice antes de tocarlo.
    """
    present = await _owner_run(
        test_db_env,
        "SELECT 1 AS n FROM pg_indexes WHERE indexname = :name",
        {"name": _RECORDING_INDEX},
    )
    if not present:
        pytest.fail(
            f"Falta {_RECORDING_INDEX} en melora_ci (una ejecucion anterior se corto tras el "
            f"DROP). Recrealo: CREATE UNIQUE INDEX {_RECORDING_INDEX} ON track_recording (video_id)"
        )
    await _owner_run(test_db_env, f"DROP INDEX {_RECORDING_INDEX}")
    try:
        violations, _, _ = await _same_video_violations(test_db_env, app_engine, monkeypatch, 3)
    finally:
        await _owner_run(test_db_env, "DELETE FROM audit_event")
        await _owner_run(test_db_env, "TRUNCATE track_recording, track_artist, track, artist CASCADE")
        await _owner_run(
            test_db_env,
            f"CREATE UNIQUE INDEX {_RECORDING_INDEX} ON track_recording (video_id)",
        )

    print(f"\nT5.1 mutacion (sin indice) violaciones: {violations}")
    assert violations != []


async def test_clics_concurrentes_con_el_mismo_canal_comparten_un_artista_nuevo_y_no_el_homonimo(
    test_db_env: Settings, app_engine: AsyncEngine
) -> None:
    user = await _make_user(test_db_env)
    for artist_id in (_HIGH_ARTIST_ID, _LOW_ARTIST_ID):
        await _owner_run(
            test_db_env,
            "INSERT INTO artist (id, name, name_normalized, disambiguation, normalizer_version, "
            "created_at) VALUES (:id, 'Rick Astley', 'rick astley', NULL, 1, now())",
            {"id": artist_id},
        )
    clicks = 8
    channel_id = "UC" + "h" * 22

    # Sin barrera: quien inserta la referencia retiene la fila hasta confirmar y los demás
    # esperan en el `ON CONFLICT`; retener a todos en un punto común los bloquearía.
    outcomes = await _gather(
        app_engine,
        [
            (user, _details(video_id=_video_id("homo", n), channel_id=channel_id))
            for n in range(clicks)
        ],
        _BIG_CAP,
    )

    assert not [o for o in outcomes if isinstance(o, BaseException)], outcomes
    primary = await _owner_run(test_db_env, "SELECT primary_artist_id FROM track")
    assert len(primary) == clicks
    # D-206: los homónimos sembrados no se reutilizan; todos comparten el artista del canal.
    assert len({row["primary_artist_id"] for row in primary}) == 1
    assert primary[0]["primary_artist_id"] not in (_HIGH_ARTIST_ID, _LOW_ARTIST_ID)
    assert await _count(test_db_env, "artist") == 3
    assert await _count(test_db_env, "artist_provider_ref") == 1
    assert await _count(test_db_env, "musicbrainz_lookup") == 1


async def test_altas_concurrentes_de_un_artista_nuevo_pueden_crear_homonimos_sin_huerfanos(
    test_db_env: Settings, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-0020 §4.3, aceptado: dos videos distintos, mismo artista nuevo, dos artistas."""
    user = await _make_user(test_db_env)
    _Gate(monkeypatch, parties=2)

    outcomes = await _gather(
        app_engine,
        [(user, _details(video_id=_video_id("newa", n))) for n in range(2)],
        _BIG_CAP,
    )

    assert not [o for o in outcomes if isinstance(o, BaseException)], outcomes
    assert [o.kind for o in outcomes] == ["created", "created"]
    assert await _count(test_db_env, "track") == 2
    assert await _count(test_db_env, "artist") == 2
    assert await _orphan_artists(test_db_env) == 0
    primary = await _owner_run(test_db_env, "SELECT DISTINCT primary_artist_id FROM track")
    assert len(primary) == 2


@pytest.mark.parametrize("gated", [False, True], ids=["natural", "con-barrera"])
async def test_el_tope_cuenta_una_sola_fila_por_clic_con_videos_distintos(
    test_db_env: Settings, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, gated: bool
) -> None:
    user = await _make_user(test_db_env)
    clicks = 10
    if gated:
        _Gate(monkeypatch, parties=clicks)

    outcomes = await _gather(
        app_engine,
        [(user, _details(video_id=_video_id("dist", n), author=f"A{n}")) for n in range(clicks)],
        _BIG_CAP,
    )

    assert not [o for o in outcomes if isinstance(o, BaseException)], outcomes
    assert await _audit_counts(test_db_env, user) == Counter({_CONFIRMED: clicks})


@pytest.mark.parametrize("gated", [False, True], ids=["natural", "con-barrera"])
async def test_el_tope_cuenta_una_sola_fila_por_clic_con_el_mismo_video(
    test_db_env: Settings, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, gated: bool
) -> None:
    user = await _make_user(test_db_env)
    clicks = 8
    if gated:
        _Gate(monkeypatch, parties=clicks)

    outcomes = await _gather(
        app_engine, [(user, _details(video_id=_video_id("same", 0))) for _ in range(clicks)], _BIG_CAP
    )

    assert not [o for o in outcomes if isinstance(o, BaseException)], outcomes
    assert len({o.track_id for o in outcomes}) == 1
    assert await _count(test_db_env, "track") == 1
    assert await _count(test_db_env, "track_recording") == 1
    assert await _audit_counts(test_db_env, user) == Counter(
        {_CONFIRMED: 1, _REUSED: clicks - 1}
    )


@pytest.mark.parametrize("gated", [False, True], ids=["natural", "con-barrera"])
async def test_el_exceso_del_tope_esta_acotado_y_cada_clic_que_pasa_tiene_su_auditoria(
    test_db_env: Settings, app_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, gated: bool
) -> None:
    """ADR-0020 §6.2: contar y escribir no son atomicos; el exceso esta acotado por `m`."""
    user = await _make_user(test_db_env)
    cap, clicks = 3, 10
    if gated:
        _Gate(monkeypatch, parties=clicks)

    outcomes = await _gather(
        app_engine,
        [(user, _details(video_id=_video_id("capx", n), author=f"B{n}")) for n in range(clicks)],
        cap,
    )

    unexpected = [
        o
        for o in outcomes
        if isinstance(o, BaseException) and not isinstance(o, SearchResultDailyCapReachedError)
    ]
    assert unexpected == []
    passed = sum(1 for o in outcomes if not isinstance(o, BaseException))
    rejected = clicks - passed
    audit = await _audit_counts(test_db_env, user)

    print(f"\nT5.4 {'gated' if gated else 'natural'}: cap={cap} clics={clicks} pasan={passed} rechazados={rejected}")
    assert cap <= passed <= clicks
    assert sum(audit.values()) == passed
    assert await _count(test_db_env, "track") == passed
    if gated:
        assert passed == clicks
