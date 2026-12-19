"""`melora personalization show` (líneas de generación) y `generate` contra PostgreSQL real.

Corre la CLI de verdad (`cli._personalization`) con el rol propietario. La siembra y el motor de turnos vienen de
`test_generation_turn_e2e`; el proveedor de YouTube Music es el falso de ese módulo.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any
from unittest.mock import patch

import pytest

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.entrypoints import cli
from melora.personalization.candidate_memory_store import PostgresCandidateMemoryStore
from melora.personalization.generation_snapshot_store import PostgresGenerationSnapshotStore
from melora.personalization.generation_turn import prepare_turn
from melora.personalization.profile_store import PostgresProfileStore
from melora.platform.config import Environment, LastFmCredentials, Settings
from tests.integration.test_generation_turn_e2e import (  # noqa: F401  (`_clean` es un fixture autouse)
    _clean,
    _items,
    _mixes,
    _Provider,
    _runner,
    _seed_user,
    _until_mix,
)
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)

_LINE = re.compile(r"^(mixes|groups|similar|fill|resolve|durations|home):\s+(.*)$", re.MULTILINE)


async def _login(e: E, guard: Any) -> str:  # noqa: F811
    return (await e.q("SELECT username FROM app_user WHERE id = :u", u=guard.user_id))[0]["username"]


async def _run_cli(
    settings: Settings, capsys: pytest.CaptureFixture[str], command: str, login: str
) -> tuple[int, str, str]:
    args = cli._build_parser(Environment.PRODUCTION).parse_args(["personalization", command, "--user", login])
    # Sin clave de Last.fm configurada el informe no lee ese grafo, y estas pruebas siembran filas de Last.fm.
    with patch(
        "melora.personalization.generation_report.load_lastfm_credentials",
        lambda: LastFmCredentials("key", "secret"),
    ):
        code = await asyncio.to_thread(cli._personalization, settings, args)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _generation_lines(output: str) -> dict[str, str]:
    return {name: rest for name, rest in _LINE.findall(output)}


def _numbers(line: str) -> dict[str, int]:
    """`daily 2 (25, 18)  discovery 25` -> `{daily: 2, discovery: 25}`: la primera cifra tras cada palabra."""
    return {word: int(number) for word, number in re.findall(r"([a-z_]+) (\d+)", line)}


async def _state_row(e: E, guard: Any) -> dict[str, Any] | None:  # noqa: F811
    rows = await e.q("SELECT * FROM mix_generation_state WHERE user_id = :u", u=guard.user_id)
    return dict(rows[0]) if rows else None


# generate ---------------------------------------------------------------------------------------------


async def test_generate_sin_fila_la_crea_con_demanda_initial_y_turno_ya(
    e: E, test_db_env: Settings, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    guard = await e.rdy(engine="ready")
    assert await _state_row(e, guard) is None

    code, out, _ = await _run_cli(test_db_env, capsys, "generate", await _login(e, guard))

    assert code == 0
    assert "demand: initial" in out
    row = await _state_row(e, guard)
    assert row is not None
    assert (row["demand"], row["cycle_turns"], row["last_outcome"], row["needs_tag_fill"]) == ("initial", 0, None, False)
    due = await e.q("SELECT not_before <= now() AS due FROM mix_generation_state WHERE user_id = :u", u=guard.user_id)
    assert due[0]["due"] is True


async def test_generate_con_fila_solo_toca_not_before(
    e: E, test_db_env: Settings, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    guard = await e.rdy(engine="ready")
    await e.x(
        "INSERT INTO mix_generation_state (user_id, demand, needs_tag_fill, cycle_turns, not_before, last_turn_at, "
        "last_outcome) VALUES (:u, 'filling', true, 3, now() + interval '2 days', now() - interval '1 hour', "
        "'budget_exhausted')",
        u=guard.user_id,
    )
    before = await _state_row(e, guard)

    code, out, _ = await _run_cli(test_db_env, capsys, "generate", await _login(e, guard))

    after = await _state_row(e, guard)
    assert code == 0 and "demand: filling" in out
    assert before is not None and after is not None
    assert after["not_before"] < before["not_before"]
    assert {k: v for k, v in after.items() if k != "not_before"} == {
        k: v for k, v in before.items() if k != "not_before"
    }
    due = await e.q("SELECT not_before <= now() AS due FROM mix_generation_state WHERE user_id = :u", u=guard.user_id)
    assert due[0]["due"] is True


async def test_generate_con_motor_ready_pide_turno_aunque_el_vinculo_no_este_linked(
    e: E, test_db_env: Settings, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    guard = await e.rdy(engine="ready", status="auth_error")

    code, out, _ = await _run_cli(test_db_env, capsys, "generate", await _login(e, guard))

    assert code == 0
    assert "demand: initial" in out
    row = await _state_row(e, guard)
    assert row is not None and row["demand"] == "initial"


@pytest.mark.parametrize("engine", ["warming", "insufficient"])
async def test_generate_sin_motor_ready_sale_con_1_y_no_crea_fila(
    e: E, test_db_env: Settings, capsys: pytest.CaptureFixture[str], engine: str  # noqa: F811
) -> None:
    guard = await e.rdy(engine=engine)

    code, out, err = await _run_cli(test_db_env, capsys, "generate", await _login(e, guard))

    assert code == 1
    assert "due now" not in out and "no se pide turno" in err
    assert await _state_row(e, guard) is None


async def test_generate_con_demanda_none_avisa_de_que_no_hay_turno(
    e: E, test_db_env: Settings, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    guard = await e.rdy(engine="ready")
    await e.x(
        "INSERT INTO mix_generation_state (user_id, demand, not_before) VALUES (:u, 'none', now() + interval '1 day')",
        u=guard.user_id,
    )

    code, out, _ = await _run_cli(test_db_env, capsys, "generate", await _login(e, guard))

    assert code == 0
    assert "no hay turno" in out and "due now" not in out
    assert (await _state_row(e, guard))["demand"] == "none"


async def test_generate_con_login_inexistente_sale_con_2_y_no_crea_nada(
    e: E, test_db_env: Settings, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    before = (await e.q("SELECT count(*) AS n FROM mix_generation_state"))[0]["n"]

    code, out, err = await _run_cli(test_db_env, capsys, "generate", f"nadie-{e.tag}")

    assert code == 2
    assert "No existe el usuario" in err and out == ""
    assert (await e.q("SELECT count(*) AS n FROM mix_generation_state"))[0]["n"] == before


# show -------------------------------------------------------------------------------------------------


async def test_show_cuenta_duraciones_y_memoria_sobre_datos_sembrados_y_no_imprime_nombres(
    e: E, test_db_env: Settings, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    guard = await _seed_user(e)
    login = await _login(e, guard)
    await _run_cli(test_db_env, capsys, "show", login)  # la línea de partida
    baseline = _generation_lines((await _run_cli(test_db_env, capsys, "show", login))[1])
    base_durations = _numbers(baseline["durations"])
    assert base_durations["cached"] > 0 and base_durations["get_info"] == base_durations["cached"]

    # Las claves que el generador planifica de verdad: el tope por mix deja fuera parte de las pistas sembradas.
    async def planned_keys() -> list[tuple[str, str]]:
        return (
            await prepare_turn(
                guard.user_id,
                profile_store=PostgresProfileStore(e.owner),
                snapshot_store=PostgresGenerationSnapshotStore(e.owner, lastfm_key_configured=True),
                memory_store=PostgresCandidateMemoryStore(e.owner),
            )
        ).keys

    planned = await planned_keys()
    assert len(planned) >= 8
    # Muertas (sin `track_id` y rejected/no_match en memoria o con duración nula): `settle_plan` las saca de la tanda.
    # planned[2] tiene además una decisión de memoria; planned[3] sólo duración nula.
    dead = [planned[2], planned[3], planned[5], planned[6], planned[7]]
    for key in (planned[2], planned[3]):
        await e.x(
            "UPDATE graph_track_duration SET duration_s = NULL WHERE artist_key = :a AND title_key = :t",
            a=key[0], t=key[1],
        )
    for (artist_key, title_key), outcome in zip(
        (planned[2], planned[5], planned[6], planned[7]), ("no_match", "rejected", "rejected", "no_match")
    ):
        await e.x(
            "INSERT INTO mix_candidate_resolution (artist_key, title_key, normalizer_version, outcome, checked_at) "
            "VALUES (:a, :t, :v, :o, now())",
            a=artist_key, t=title_key, v=NORMALIZER_VERSION, o=outcome,
        )

    replanned = await planned_keys()
    assert not set(dead) & set(replanned)  # ya no están en la tanda del turno
    assert len(replanned) >= 5
    # Vivas: dos duraciones por etiqueta y el resto por `track_get_info`, todas en segundos (no nulas).
    for (artist_key, title_key), source in zip(replanned[:5], ("tag_top_tracks",) * 2 + ("track_get_info",) * 3):
        await e.x(
            "UPDATE graph_track_duration SET source = :s, duration_s = 200 WHERE artist_key = :a AND title_key = :t",
            s=source, a=artist_key, t=title_key,
        )

    code, out, _ = await _run_cli(test_db_env, capsys, "show", login)

    assert code == 0
    lines = _generation_lines(out)
    assert set(lines) == {"mixes", "groups", "similar", "fill", "resolve", "durations", "home"}
    durations = _numbers(lines["durations"])
    # `show` cuenta sobre la tanda del turno: las claves con duración nula salen del plan, así que `null` es 0.
    assert durations["tag"] == 2 and durations["null"] == 0
    assert durations["get_info"] == durations["cached"] - 2
    # Por lo mismo, rejected/no_match/no_duration (sólo cuentan claves de la tanda) ya no se ven distintos de 0.
    resolve = _numbers(lines["resolve"])
    assert (resolve["rejected"], resolve["no_match"], resolve["resolved"], resolve["no_duration"]) == (0, 0, 0, 0)
    # 2 semillas con 3 similares cada una (< 5): ninguna entra a un grupo por sí misma.
    assert lines["groups"].endswith("unassigned 2")
    similar = _numbers(lines["similar"])
    assert similar == {"candidates": 6, "above_floor": 6}
    mixes = _numbers(lines["mixes"])
    assert mixes["daily"] == 0 and "demand initial" in lines["mixes"] and "last_outcome none" in lines["mixes"]
    assert _numbers(lines["home"]) == {"quick_picks": 0, "because_you_played": 0}
    lowered = out.lower()
    for forbidden in (e.tag, "seed0", "seed1", " hit ", guard.username_key):  # el login de Melora sí sale; el de Last.fm no
        assert forbidden not in lowered


async def test_show_cuenta_las_claves_del_catalogo_con_memoria_o_duracion_nula_que_siguen_en_la_tanda(
    e: E, test_db_env: Settings, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    """`_is_dead` nunca da por muerta una clave con `track_id`: una pista rechazada que luego entró al catálogo
    por otro usuario sigue en la tanda y `show` la cuenta como rejected/no_match y como duración nula."""
    guard = await _seed_user(e)
    login = await _login(e, guard)

    async def planned_keys() -> list[tuple[str, str]]:
        return (
            await prepare_turn(
                guard.user_id,
                profile_store=PostgresProfileStore(e.owner),
                snapshot_store=PostgresGenerationSnapshotStore(e.owner, lastfm_key_configured=True),
                memory_store=PostgresCandidateMemoryStore(e.owner),
            )
        ).keys

    planned = await planned_keys()
    assert len(planned) >= 3
    in_catalog = planned[:3]
    baseline = _numbers(_generation_lines((await _run_cli(test_db_env, capsys, "show", login))[1])["durations"])
    artist_ids: dict[str, Any] = {}
    for artist_key, title_key in in_catalog:
        if artist_key not in artist_ids:
            artist_ids[artist_key] = await e.artist(artist_key)
        await e.track(artist_ids[artist_key], title_key)
        await e.x(
            "UPDATE graph_track_duration SET duration_s = NULL WHERE artist_key = :a AND title_key = :t",
            a=artist_key, t=title_key,
        )
    for (artist_key, title_key), outcome in zip(in_catalog, ("rejected", "no_match", "rejected")):
        await e.x(
            "INSERT INTO mix_candidate_resolution (artist_key, title_key, normalizer_version, outcome, checked_at) "
            "VALUES (:a, :t, :v, :o, now())",
            a=artist_key, t=title_key, v=NORMALIZER_VERSION, o=outcome,
        )

    replanned = await planned_keys()
    assert set(in_catalog) <= set(replanned)  # con `track_id` no están muertas: siguen en la tanda

    code, out, _ = await _run_cli(test_db_env, capsys, "show", login)

    assert code == 0
    lines = _generation_lines(out)
    resolve = _numbers(lines["resolve"])
    assert (resolve["rejected"], resolve["no_match"]) == (2, 1)
    assert resolve["no_duration"] == 0  # están en el catálogo: no cuentan como sin duración
    assert _numbers(lines["durations"])["null"] == baseline["null"] + 3
    lowered = out.lower()
    for forbidden in (e.tag, "seed0", "seed1", " hit ", guard.username_key):
        assert forbidden not in lowered


async def test_show_tras_generar_cuenta_mixes_resueltas_y_portada_como_la_base(
    e: E, test_db_env: Settings, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    guard = await _seed_user(e)
    await _until_mix(e, _runner(e, _Provider(), with_recommendations=True), guard)

    code, out, _ = await _run_cli(test_db_env, capsys, "show", await _login(e, guard))

    assert code == 0
    lines = _generation_lines(out)
    mixes = await _mixes(e, guard)
    sizes = {kind: [len(await _items(e, m)) for m in mixes if m["kind"] == kind] for kind in ("daily", "discovery", "deep_cuts")}
    expected_daily = f"daily {len(sizes['daily'])} ({', '.join(str(n) for n in sizes['daily'])})"
    assert expected_daily in lines["mixes"]
    assert _numbers(lines["mixes"])["discovery"] == sum(sizes["discovery"])
    assert _numbers(lines["mixes"])["deep_cuts"] == sum(sizes["deep_cuts"])
    state = await _state_row(e, guard)
    assert state is not None and f"last_outcome {state['last_outcome']}" in lines["mixes"]
    resolved_in_db = (await e.q("SELECT count(*) AS n FROM mix_candidate_resolution WHERE outcome = 'resolved'"))[0]["n"]
    assert 0 < _numbers(lines["resolve"])["resolved"] <= resolved_in_db
    quick_picks = (await e.q("SELECT count(*) AS n FROM recommendation_item WHERE user_id = :u AND surface = 'quick_picks'",
                             u=guard.user_id))[0]["n"]
    assert quick_picks > 0 and _numbers(lines["home"])["quick_picks"] == quick_picks
    assert e.tag not in out.lower()
