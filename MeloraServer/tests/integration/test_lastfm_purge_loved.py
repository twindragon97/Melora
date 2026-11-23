"""`melora lastfm purge-data` y lo importado de loved, contra PostgreSQL real (M22b I8d, spec m22b-s8-purge §1.5).

La purga de instancia borra ítems y sincronía de loved de todos, caduca los expedientes `loved_sync` abiertos y no toca
los cerrados ni los `track_like`. Los dos usuarios no tienen vínculo: si reciben aviso es por lo de loved.
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import pytest

from melora.platform import config
from melora.lastfm import instance_purge
from melora.lastfm.instance_purge import InstancePurgeCounts, purge_instance_lastfm_data
from melora.lastfm.signal_store import LinkGuard
from tests.integration.test_loved_purge_paths import lp  # noqa: F401  (`lp` es una fixture; limpia lo de loved)
from tests.integration.test_signal_purge import P, p  # noqa: F401  (`p` es una fixture que usa `lp`)

STEP_TIMEOUT = 30


@pytest.fixture(autouse=True)
def instance_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """La marca de agua del purgado va al directorio de instancia, que aqui no es `/data/instance`.

    Tambien dobla el vaciado del diario (igual que `test_lastfm_purge_data.py`): `counts == LOVED_ONLY` implica
    `journal_flushed`, y este fichero no siembra vinculos, asi que lo que se vacie depende de los vinculos que otras
    pruebas hayan dejado en la base, o sea del orden de la bateria. Con el doble, `journal_flushed` es siempre
    verdadero y **el vaciado del diario NO esta cubierto aqui**: esta en
    `tests/unit/test_lastfm_instance_purge_journal.py`."""
    monkeypatch.setattr(config, "_INSTANCE_ROOT", tmp_path)

    async def flush_everything(engine: object, journal_file: Path) -> int:
        return 10**6

    async def nothing_pending(engine: object, generations: list[int]) -> list[int]:
        return []

    monkeypatch.setattr(instance_purge, "flush", flush_everything)
    monkeypatch.setattr(instance_purge, "_unjournaled_generations", nothing_pending)
    return tmp_path


LOVED_ONLY = InstancePurgeCounts(
    signals=0,
    signal_syncs=0,
    readiness=0,
    cache_rows=0,
    mixes=0,
    generation_states=0,
    recommendation_sets=0,
    links=0,
    link_pendings=0,
    scrobble_outbox=0,
    love_queue=0,
    love_sent=0,
    loved_items=3,
    loved_syncs=2,
    loved_cases=2,
    affected_users=2,
)


async def _case(p: P, user: uuid.UUID, state: str) -> uuid.UUID:
    case_id = uuid.uuid4()
    await p.x(
        "INSERT INTO match_resolution (id, target_title, target_artists, source_reference, request_kind, "
        "requested_by_user_id, state) VALUES (:id, 'song', '[]'::jsonb, :s, 'loved_sync', :u, :state)",
        id=case_id,
        s=f"lastfm:loved:v1:{state}:{case_id.hex}",
        u=user,
        state=state,
    )
    return case_id


async def _seed_user(p: P, guard: LinkGuard, *, with_applied_like: bool) -> dict[str, uuid.UUID]:
    user = guard.user_id
    await p.x("DELETE FROM lastfm_link WHERE user_id = :u", u=user)
    await p.x("INSERT INTO lastfm_loved_sync (user_id) VALUES (:u)", u=user)
    await p.x(
        "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, normalizer_version, "
        "resolution_class, resolution_state) VALUES (:u, 'artist', 'pendiente', 'Artist', 'pendiente', 1, "
        "'loved_bulk', 'pending_resolution')",
        u=user,
    )
    if with_applied_like:
        track = await p.track(await p.artist(p.name("LArtist")), p.name("LTrack"))
        await p.x("INSERT INTO track_like (user_id, track_id, liked_at) VALUES (:u, :t, now())", u=user, t=track)
        await p.x(
            "INSERT INTO lastfm_loved_item (user_id, artist_key, title_key, artist_name, title, normalizer_version, "
            "resolution_class, resolution_state, track_id, like_outcome) VALUES (:u, 'artist', 'aplicado', 'Artist', "
            "'aplicado', 1, 'loved_bulk', 'resolved', :t, 'imported')",
            u=user,
            t=track,
        )
    open_state = "queued" if with_applied_like else "needs_choice"
    cases = {"open": await _case(p, user, open_state)}
    if with_applied_like:
        cases["closed"] = await _case(p, user, "dismissed")
    return cases


async def _case_states(p: P, case_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[str, str | None]]:
    rows = await p.q("SELECT id, state, failure_kind FROM match_resolution WHERE id = ANY(:ids)", ids=case_ids)
    return {row["id"]: (row["state"], row["failure_kind"]) for row in rows}


async def test_purga_de_instancia_borra_loved_de_todos_caduca_abiertos_y_conserva_cerrados_y_likes(lp: P) -> None:
    await purge_instance_lastfm_data(lp.owner)
    first, second = await lp.user(), await lp.user()
    first_cases = await _seed_user(lp, first, with_applied_like=True)
    second_cases = await _seed_user(lp, second, with_applied_like=False)
    users = [first.user_id, second.user_id]
    closed = await _case_states(lp, [first_cases["closed"]])

    async with lp.listening() as received:
        counts = await asyncio.wait_for(purge_instance_lastfm_data(lp.owner), STEP_TIMEOUT)
        first_notes = await lp.notes(received, first)
        second_notes = await lp.notes(received, second)

    for table in ("lastfm_loved_item", "lastfm_loved_sync"):
        assert (await lp.q(f"SELECT count(*) AS n FROM {table} WHERE user_id = ANY(:u)", u=users))[0]["n"] == 0
    states = await _case_states(lp, [first_cases["open"], second_cases["open"]])
    assert states == {first_cases["open"]: ("expired", None), second_cases["open"]: ("expired", None)}
    assert await _case_states(lp, [first_cases["closed"]]) == closed == {first_cases["closed"]: ("dismissed", None)}
    assert (await lp.q("SELECT count(*) AS n FROM track_like WHERE user_id = ANY(:u)", u=users))[0]["n"] == 1

    assert counts == LOVED_ONLY
    for notes in (first_notes, second_notes):
        assert [{k: v for k, v in n.items() if k != "user_id"} for n in notes] == [
            {"state": "insufficient", "reason_code": "not_linked"}
        ]

    audit = (
        await lp.q(
            "SELECT change_summary FROM audit_event WHERE action = 'lastfm.data_purged' "
            "ORDER BY occurred_at DESC LIMIT 1"
        )
    )[0]["change_summary"]
    assert {k: audit[k] for k in ("loved_item_count", "loved_sync_count", "loved_case_count", "affected_user_count")} == {
        "loved_item_count": 3,
        "loved_sync_count": 2,
        "loved_case_count": 2,
        "affected_user_count": 2,
    }
