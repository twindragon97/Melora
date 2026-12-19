"""`melora personalization show` y `evaluate` contra PostgreSQL real.

Se invoca `main(...)` de la CLI, no las funciones sueltas: así se prueba también el cableado (rol propietario,
códigos de salida, `hide_parameters`). El propietario siembra y lee. Los nombres inconfundibles llevan la etiqueta
de la prueba (`e.tag`), que es lo que se busca en la salida.
"""

from __future__ import annotations

import asyncio
import re
import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.data.migrate import apply_migrations
from melora.entrypoints.cli import main
from melora.platform.config import Settings
from tests.integration.test_readiness_evaluator import E, OLD
from tests.integration.test_signal_turns import NOW, _reset_instance_state

PERSONAL_TABLES = (
    "personalization_signal",
    "lastfm_signal_sync",
    "personalization_readiness",
    "personalization_settings",
    "lastfm_link",
)


@pytest.fixture
async def c(test_db_env: Settings):
    await apply_migrations()
    owner = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    worker = create_async_engine(test_db_env.worker_database_url, poolclass=NullPool)
    harness = E(owner, worker)
    await _reset_instance_state(harness)
    try:
        yield harness
    finally:
        # Ninguna orden audita (`audit_event` es sólo inserción), así que los usuarios se pueden borrar.
        await harness.x("DELETE FROM app_user WHERE id = ANY(:ids)", ids=harness.user_ids)
        await harness.x("DELETE FROM track WHERE id = ANY(:ids)", ids=harness.track_ids)
        await harness.x("DELETE FROM artist WHERE id = ANY(:ids)", ids=harness.artist_ids)
        await harness.x("DELETE FROM graph_artist WHERE artist_key = ANY(:ks)", ks=harness.cache_keys)
        await _reset_instance_state(harness)
        await owner.dispose()
        await worker.dispose()


@pytest.fixture
def lastfm_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """La instancia tiene clave de Last.fm: la CLI construye su propio evaluador y lee las credenciales del entorno,
    que en la prueba no existen; sin clave Last.fm no es un proveedor legible y no cuenta en la cobertura."""
    monkeypatch.setattr("melora.lastfm.readiness_store.load_lastfm_credentials", lambda: object())


async def login_of(c: E, user_id: uuid.UUID) -> str:
    return (await c.q("SELECT username FROM app_user WHERE id = :u", u=user_id))[0]["username"]


async def run(capsys, *argv: str) -> tuple[int, str, str]:
    """`main` abre su propio bucle (`asyncio.run`), así que va en un hilo."""
    capsys.readouterr()
    code = await asyncio.to_thread(main, ["personalization", *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


async def personal_rows(c: E, user_id: uuid.UUID) -> dict[str, list[str]]:
    state = {}
    for table in PERSONAL_TABLES:
        rows = await c.q(f"SELECT * FROM {table} WHERE user_id = :u", u=user_id)
        state[table] = sorted(repr(sorted(dict(row).items())) for row in rows)
    return state


async def rich_user(c: E):
    """Cuenta sana tipo owner con evaluación hecha (para que `coverage` sea un `Decimal` real)."""
    c.tag = uuid.uuid4().hex[:8]  # `graph_artist` es compartida: cada cuenta, sus propias claves
    guard = await c.rdy(evaluated_at=OLD)
    await c.full_account(guard)
    await c.x("INSERT INTO personalization_settings (user_id, use_listening_history) VALUES (:u, false)", u=guard.user_id)
    assert await c.ev.evaluate(guard.user_id, NOW) is not None
    return guard


# 1. show con un usuario sembrado ---------------------------------------------------------------------


async def test_show_ejecuta_cada_consulta_y_los_recuentos_cuadran_con_lo_sembrado(c: E, capsys, lastfm_key) -> None:
    guard = await rich_user(c)
    login = await login_of(c, guard.user_id)
    row = await c.row(guard)
    assert row["coverage"] is not None, "la prueba exige un coverage numérico real"

    code, out, err = await run(capsys, "show", "--user", login)

    assert code == 0, err
    assert err == ""
    assert out.startswith(f"user: {login}  link: linked  use_listening_history: false")
    assert re.search(r"coverage: \d+\.\d  ", out), out
    assert f"engine: {row['engine_state']}" in out
    assert "top_artist overall 21" in out
    assert "recent_artist 21" in out
    assert "loved 61" in out
    assert "recent total 487" in out
    assert "sync:        recent ok" in out
    assert "sync:        top_artists_overall ok" in out
    assert "seeds:" in out
    selected, similars, tags = (int(n) for n in re.search(r"seeds:\s+(\d+) selected, (\d+) with .*?, (\d+) with", out).groups())
    assert (selected, similars, tags) == await c.ev.seed_counts(guard.user_id)
    assert selected > 0 and similars == selected and tags == selected  # `full_account` da grafo completo a todos


# 2. Ningún nombre ------------------------------------------------------------------------------------


async def test_ninguna_salida_lleva_un_nombre_de_artista_pista_etiqueta_ni_usuario_de_lastfm(c: E, capsys) -> None:
    guard = await c.rdy(evaluated_at=OLD)
    await c.x(
        "UPDATE lastfm_link SET lastfm_username = :n, lastfm_username_key = :k WHERE user_id = :u",
        u=guard.user_id,
        n=f"Lfmuser{c.tag}",
        k=f"lfmuser{c.tag}",
    )
    await c.full_account(guard)  # claves, `artist_name`, títulos y etiquetas de caché llevan `c.tag`
    artist = await c.artist(c.name("Zzartista"))
    track = await c.track(artist, c.name("Zztitulo"))
    await c.like(guard, track)
    await c.follow(guard, artist)
    await c.follow_external(guard, c.name("Zzexterno"))
    await c.listens(guard, track, 2)
    login = await login_of(c, guard.user_id)

    outputs = []
    for command in ("show", "evaluate"):
        code, out, err = await run(capsys, command, "--user", login)
        assert code == 0, err
        outputs.append(out + err)

    for out in outputs:
        lowered = out.lower()
        assert c.tag not in lowered, out
        for word in ("zzartista", "zztitulo", "zzexterno", "lfmuser", "titulo", "full0", "-s0", "-t0"):
            assert word not in lowered, f"{word!r} en: {out}"


# 3. show no escribe nada -----------------------------------------------------------------------------


async def test_show_no_escribe_nada_en_las_tablas_de_personalizacion(c: E, capsys) -> None:
    guard = await rich_user(c)
    other = await rich_user(c)
    login = await login_of(c, guard.user_id)
    before = (await personal_rows(c, guard.user_id), await personal_rows(c, other.user_id))
    cache_before = await c.q("SELECT count(*) AS n, max(last_used_at) AS m FROM graph_artist")

    code, _out, err = await run(capsys, "show", "--user", login)

    assert code == 0, err
    assert (await personal_rows(c, guard.user_id), await personal_rows(c, other.user_id)) == before
    assert await c.q("SELECT count(*) AS n, max(last_used_at) AS m FROM graph_artist") == cache_before


# 4. evaluate -----------------------------------------------------------------------------------------


async def test_evaluate_reevalua_sin_red_y_avisa_solo_si_cambia_lo_publicado(
    c: E, capsys, monkeypatch: pytest.MonkeyPatch, lastfm_key
) -> None:
    def no_network(*_args, **_kwargs):
        raise AssertionError("`evaluate` no debe llamar a Last.fm ni a ninguna red")

    monkeypatch.setattr(httpx.Client, "send", no_network)
    monkeypatch.setattr(httpx.AsyncClient, "send", no_network)

    guard = await c.rdy(evaluated_at=OLD)  # publicado: insufficient
    await c.full_account(guard)
    login = await login_of(c, guard.user_id)
    assert (await c.row(guard))["evaluated_at"] == OLD

    async with c.listening() as received:
        code, out, err = await run(capsys, "evaluate", "--user", login)
        first_notes = await c.notes(received, guard)
        code_again, out_again, err_again = await run(capsys, "evaluate", "--user", login)
        second_notes = await c.notes(received, guard)

    assert code == 0, err
    row = await c.row(guard)
    summary = [line for line in out.splitlines() if line.startswith("user: ")]  # el log también va a stdout
    assert len(summary) == 1 and summary[0].startswith(f"user: {login}  evaluated: engine "), out
    assert row["evaluated_at"] > OLD
    assert f"published {row['published_state']} / {row['reason_code']}" in summary[0]
    assert row["published_state"] != "insufficient", "la cuenta sana debe cambiar lo publicado"
    assert len(first_notes) == 1 and first_notes[0]["state"] == row["published_state"]
    assert code_again == 0, err_again
    assert len(second_notes) == 1, "la segunda evaluación no cambia lo publicado y no debe avisar"


async def test_evaluate_sin_fila_sale_con_1_y_no_escribe(c: E, capsys) -> None:
    no_row = await c.rdy(with_row=False)

    before = await personal_rows(c, no_row.user_id)
    code, out, _err = await run(capsys, "evaluate", "--user", await login_of(c, no_row.user_id))

    assert code == 1
    assert "nothing evaluated" in out
    assert await personal_rows(c, no_row.user_id) == before


async def test_evaluate_sin_vinculo_o_con_vinculo_roto_evalua_igualmente(c: E, capsys) -> None:
    """Los mixes no exigen Last.fm: una cuenta sin vínculo, o con el vínculo en `auth_error`, se evalúa."""
    auth_error = await c.rdy(status="auth_error", evaluated_at=OLD)
    unlinked = await c.rdy(evaluated_at=OLD)
    await c.x("DELETE FROM lastfm_link WHERE user_id = :u", u=unlinked.user_id)

    for guard in (auth_error, unlinked):
        assert (await c.row(guard))["evaluated_at"] == OLD
        code, out, err = await run(capsys, "evaluate", "--user", await login_of(c, guard.user_id))
        assert code == 0, err
        assert "evaluated: engine" in out
        assert "nothing evaluated" not in out
        assert (await c.row(guard))["evaluated_at"] > OLD


@pytest.mark.parametrize("command", ["show", "evaluate"])
async def test_usuario_inexistente_sale_con_2_sin_traza(c: E, capsys, command: str) -> None:
    code, out, err = await run(capsys, command, "--user", f"nadie-{c.tag}")

    assert code == 2
    assert out == ""
    assert err == f"No existe el usuario `nadie-{c.tag}`.\n"
    assert "Traceback" not in err


# 5. Sin vincular -------------------------------------------------------------------------------------


async def test_show_sin_vincular_dice_not_linked_y_senales_none(c: E, capsys) -> None:
    guard = await c.rdy(with_row=False)
    await c.x("DELETE FROM lastfm_link WHERE user_id = :u", u=guard.user_id)
    login = await login_of(c, guard.user_id)

    code, out, err = await run(capsys, "show", "--user", login)

    assert code == 0, err
    assert f"user: {login}  link: not_linked  use_listening_history: true" in out
    assert "engine: none" in out
    assert "signals:     none" in out
    assert "sync:        none" in out
    assert "seeds:       0 selected, 0 with >=5 similar, 0 with >=3 tags" in out


# 6. Aislamiento --------------------------------------------------------------------------------------


async def test_show_no_incluye_nada_de_otro_usuario(c: E, capsys) -> None:
    guard = await c.rdy(evaluated_at=OLD)
    await c.put_signals(guard, [("loved", "", f"solo{c.tag}", "t1", None)])
    await c.sync_row(guard, "recent", observed_total=7)
    login = await login_of(c, guard.user_id)
    _code, alone, _err = await run(capsys, "show", "--user", login)

    other = await rich_user(c)  # 21 / 61 / 487, ajustes y semillas propias
    assert other.user_id != guard.user_id
    code, with_other, err = await run(capsys, "show", "--user", login)

    assert code == 0, err
    assert with_other == alone
    assert "signals:     loved 1 · recent total 7" in with_other
    for foreign in ("loved 61", "recent_artist", "top_artist", "487"):
        assert foreign not in with_other
