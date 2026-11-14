"""La radio `on_demand` en el worker (M23c S11, spec m23c-mixes §4.5): lógica pura del turno y del publicador."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from melora.lastfm.signal_store import LinkGuard
from melora.personalization.batch_plan import DAILY, PlannedMix, seeded_ref
from melora.personalization.mix_publisher_store import PostgresMixPublisherStore
from melora.personalization.profile import Profile, Seed
from melora.personalization.radio_on_demand import (
    RADIO_ON_DEMAND_IDLE_TTL,
    RADIO_ON_DEMAND_MIN_PUBLISH,
    RADIO_ON_DEMAND_TARGET,
    OnDemandRadio,
    effective_demand,
    select_on_demand_radio,
)
from melora.personalization.turn_logic import (
    OP_APPEND,
    assemble_mix_tracks,
    decide_turn_end,
    done_radios_to_close,
    publish_actions,
    radios_to_close,
)
from melora.personalization.turn_queue import MixProgress, candidate_queue

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
RADIO = seeded_ref("radio", "on_demand", "acdc")
OTHER_RADIO = seeded_ref("radio", "on_demand", "queen")
UNBUILT = MixProgress(published=True, filled=0, due_at=NOW + timedelta(days=1), full=False)
BUILT_FULL = MixProgress(published=True, filled=50, due_at=NOW + timedelta(days=1), full=True)


def _ids(count: int) -> tuple[uuid.UUID, ...]:
    return tuple(uuid.uuid4() for _ in range(count))


def _keys(artist: str, count: int) -> tuple[tuple[str, str], ...]:
    return tuple((artist, f"t{n}") for n in range(count))


def test_la_radio_no_publica_con_menos_de_cinco_pistas() -> None:
    planned = [PlannedMix(RADIO, _keys("acdc", 10))]
    four = publish_actions(planned, {RADIO: _ids(RADIO_ON_DEMAND_MIN_PUBLISH - 1)}, {RADIO: UNBUILT}, "filling", NOW)
    five = publish_actions(planned, {RADIO: _ids(RADIO_ON_DEMAND_MIN_PUBLISH)}, {RADIO: UNBUILT}, "filling", NOW)
    assert four == ()
    assert [(action.ref, action.op) for action in five] == [(RADIO, OP_APPEND)]


def test_la_radio_se_llena_hasta_cincuenta_y_el_resto_hasta_veinticinco() -> None:
    candidates = _keys("acdc", 60)
    daily = (DAILY, 1)
    planned = [PlannedMix(RADIO, candidates), PlannedMix(daily, candidates)]
    resolved = {key: uuid.uuid4() for key in candidates}
    tracks = assemble_mix_tracks(planned, {}, {}, resolved)
    assert len(tracks[RADIO]) == RADIO_ON_DEMAND_TARGET
    assert len(tracks[daily]) == 25


def test_el_usuario_con_radio_sin_construir_se_atiende_aunque_su_demanda_sea_none() -> None:
    assert effective_demand("none", {RADIO: UNBUILT}) == "filling"
    assert effective_demand("none", {RADIO: BUILT_FULL}) == "none"
    assert effective_demand("none", {(DAILY, 1): UNBUILT}) == "none"
    assert effective_demand("regeneration", {RADIO: UNBUILT}) == "regeneration"


def test_una_radio_parcial_en_llenado_mantiene_la_demanda_efectiva_filling() -> None:
    partial = MixProgress(published=True, filled=3, due_at=NOW + timedelta(days=1), full=False)
    closed = MixProgress(published=True, filled=3, due_at=NOW + timedelta(days=1), full=True)
    almost = MixProgress(published=True, filled=RADIO_ON_DEMAND_TARGET - 1, full=False)
    full_but_filling = MixProgress(published=True, filled=RADIO_ON_DEMAND_TARGET, full=False)
    assert effective_demand("none", {RADIO: partial}) == "filling"
    assert effective_demand("none", {RADIO: almost}) == "filling"
    assert effective_demand("none", {RADIO: full_but_filling}) == "none"
    assert effective_demand("none", {RADIO: closed}) == "none"
    assert effective_demand("none", {(DAILY, 1): partial}) == "none"


def test_la_radio_va_antes_que_los_mixes_periodicos_en_la_cola() -> None:
    daily = (DAILY, 1)
    planned = [PlannedMix(daily, _keys("queen", 5)), PlannedMix(RADIO, _keys("acdc", 5))]
    queue = candidate_queue(planned, {RADIO: UNBUILT}, set(), demand="filling", now=NOW)
    assert queue[0][0] == RADIO
    assert [ref for ref, _ in queue[:5]] == [RADIO] * 5


def test_la_radio_asentada_no_gasta_resoluciones() -> None:
    planned = [PlannedMix(RADIO, _keys("acdc", 5))]
    assert candidate_queue(planned, {RADIO: BUILT_FULL}, set(), demand="filling", now=NOW) == ()


def test_sin_grafo_la_radio_sin_pistas_se_cierra_y_la_publicada_no() -> None:
    planned = [PlannedMix(RADIO, ()), PlannedMix(OTHER_RADIO, _keys("queen", 3))]
    progress = {RADIO: UNBUILT, OTHER_RADIO: BUILT_FULL}
    assert radios_to_close(planned, {}, progress) == (RADIO,)
    enough = {RADIO: _ids(RADIO_ON_DEMAND_MIN_PUBLISH)}
    assert radios_to_close(planned, enough, progress) == ()


def test_la_radio_hecha_con_pistas_y_por_debajo_del_objetivo_se_cierra() -> None:
    # R-sG1: con pistas y sin demanda, `is_filling` seguiría puesto y `claim_next` la reclamaría cada 5 minutos.
    partial = MixProgress(published=True, filled=30, due_at=NOW + timedelta(days=1), full=False)
    planned = [PlannedMix(RADIO, _keys("acdc", 60)), PlannedMix(OTHER_RADIO, _keys("queen", 60))]
    progress = {RADIO: partial, OTHER_RADIO: BUILT_FULL}
    tracks = {RADIO: _ids(30), OTHER_RADIO: _ids(30)}
    assert done_radios_to_close(planned, tracks, progress) == (RADIO,)
    assert done_radios_to_close([PlannedMix((DAILY, 1), ())], {(DAILY, 1): _ids(30)}, {(DAILY, 1): partial}) == ()
    # Sin ninguna pista publicada la cierra `radios_to_close` («Not enough music»), no ésta.
    assert done_radios_to_close([PlannedMix(RADIO, ())], {}, {RADIO: UNBUILT}) == ()


def test_la_radio_hecha_con_una_a_cuatro_pistas_tambien_se_cierra() -> None:
    # R-sG2: una radio corta terminada no puede quedarse en `is_filling` para siempre.
    short = MixProgress(published=True, filled=3, due_at=NOW + timedelta(days=1), full=False)
    planned = [PlannedMix(RADIO, _keys("acdc", 3))]
    assert done_radios_to_close(planned, {RADIO: _ids(3)}, {RADIO: short}) == (RADIO,)


def test_la_radio_sin_leer_su_grafo_no_se_cierra_por_los_turnos_de_otro_mix() -> None:
    # R-sG2: un periódico que resuelve pistas suma turnos al ciclo; la radio fría no los hereda.
    daily = (DAILY, 1)
    daily_keys = _keys("queen", 3)
    planned = [PlannedMix(RADIO, ()), PlannedMix(daily, daily_keys)]
    tracks = {RADIO: (), daily: _ids(25)}
    progress = {RADIO: UNBUILT}
    end = decide_turn_end(
        planned, tracks, progress, {}, set(daily_keys), "filling", NOW,
        resolved_this_turn=1, stop=None, cycle_turns_before=3, tag_fill_requested=False,
        published=False, unread_graph_refs={RADIO},
    )
    assert end.demand_after == "filling"
    assert radios_to_close(planned, tracks, progress, unread_graph_refs={RADIO}) == ()
    assert radios_to_close(planned, tracks, progress) == (RADIO,)


def _end(*, cycle_turns_before: int, candidates=(), tracks=(), unread=()):
    planned = [PlannedMix(RADIO, candidates)]
    return decide_turn_end(
        planned, {RADIO: tuple(tracks)}, {RADIO: UNBUILT}, {}, set(candidates), "filling", NOW,
        resolved_this_turn=0, stop=None, cycle_turns_before=cycle_turns_before, tag_fill_requested=False,
        published=False, unread_graph_refs=unread,
    )


def test_la_radio_no_se_cierra_sin_grafo_antes_de_leerse_el_grafo_de_su_semilla() -> None:
    unread = _end(cycle_turns_before=3, unread={RADIO})
    assert unread.demand_after == "filling"
    assert unread.counts_toward_cycle is False
    known = _end(cycle_turns_before=3)
    assert known.demand_after == "none"
    assert known.counts_toward_cycle is True


def test_la_demanda_sigue_viva_mientras_la_radio_espera_y_acaba_a_los_cuatro_turnos() -> None:
    assert _end(cycle_turns_before=0).demand_after == "filling"
    assert _end(cycle_turns_before=2).demand_after == "filling"
    assert _end(cycle_turns_before=3).demand_after == "none"


def test_la_radio_con_cinco_pistas_y_todo_decidido_termina_aunque_no_llegue_a_cincuenta() -> None:
    end = _end(cycle_turns_before=0, candidates=_keys("acdc", 5), tracks=_ids(5))
    assert end.demand_after == "none"


def test_la_entrada_va_la_primera_y_sin_duplicados() -> None:
    profile = Profile(seeds=(), known_tracks=frozenset(), track_familiarity={})
    seed = Seed("acdc", "AC/DC", 1, can_expand=True)
    similar = {"acdc": {"queen": 0.9, "kiss": 0.8, "rush": 0.7}}
    top = {"acdc": [("t1", 1), ("t2", 2)], "queen": [("q1", 1)], "kiss": [("k1", 1)], "rush": [("r1", 1)]}
    entry = ("acdc", "t2")
    tracks = select_on_demand_radio(profile, OnDemandRadio(RADIO, seed, entry), similar, top)
    assert tracks[0] == entry
    assert tracks.count(entry) == 1
    assert len(tracks) > 1
    assert select_on_demand_radio(profile, OnDemandRadio(RADIO, seed, None), similar, top)[0] != ("queen", "q1")


class _Result(SimpleNamespace):
    """El resultado falso, iterable y vacío: `append` recorre las filas de la resolución de pistas vivas (S4c-1)."""

    def __iter__(self):
        return iter(())


class _Connection:
    async def execute(self, *_args, **_kwargs):
        return _Result(
            rowcount=1, scalars=lambda: SimpleNamespace(all=lambda: [uuid.uuid4()]), scalar_one=lambda: 0
        )


class _Engine:
    @asynccontextmanager
    async def begin(self):
        yield _Connection()


def _store(monkeypatch: pytest.MonkeyPatch) -> tuple[PostgresMixPublisherStore, list[str]]:
    announced: list[str] = []

    async def announce(_connection, guard) -> None:
        announced.append(str(guard.user_id))

    async def holds(_connection, _guard) -> bool:
        return True

    async def lock(_connection, _guard, _ref):
        return (uuid.uuid4(), 1)

    async def artists(_connection, _track_ids):
        return {}

    async def insert(*_args) -> None:
        return None

    async def count(*_args) -> int:
        return 0

    store = PostgresMixPublisherStore(_Engine())  # type: ignore[arg-type]
    for name, replacement in (
        ("_announce", announce), ("_link_holds", holds), ("_lock_mix", lock), ("_artists_of", artists),
        ("_insert_items", insert), ("_count", count),
    ):
        monkeypatch.setattr(PostgresMixPublisherStore, name, staticmethod(replacement))
    return store, announced


@pytest.mark.asyncio
async def test_la_radio_on_demand_avisa_al_publicar_llenar_cerrar_y_borrar(monkeypatch: pytest.MonkeyPatch) -> None:
    """C6: sin `personalization.invalidated` la pantalla se queda en «Building…». Cada escritura avisa."""
    store, announced = _store(monkeypatch)
    guard = LinkGuard(uuid.uuid4(), "user")
    tracks = list(_ids(8))
    assert (await store.append(guard, RADIO, tracks)).published
    assert len(announced) == 1
    assert await store.close_unbuilt_radio(guard, RADIO)
    assert len(announced) == 2
    assert await store.remove_idle_radios(guard, RADIO_ON_DEMAND_IDLE_TTL)
    assert len(announced) == 3


@pytest.mark.asyncio
async def test_cerrar_exige_una_radio_on_demand(monkeypatch: pytest.MonkeyPatch) -> None:
    store, _ = _store(monkeypatch)
    with pytest.raises(ValueError):
        await store.close_unbuilt_radio(LinkGuard(uuid.uuid4(), "user"), (DAILY, 1))
