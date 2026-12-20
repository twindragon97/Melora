"""S10: la parte pura del evaluador (unión por clave, sin doble cuenta, plazos) y su enganche en el turno."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

from melora.lastfm.readiness_inputs import (
    EVALUATION_INTERVAL,
    PENDING_SEEDS_EVALUATION_INTERVAL,
    SweepFacts,
    has_pending_seeds,
    initial_sweep_done,
    merge_artist_counts,
    next_eval_at,
    published_pair_changed,
    union_explicit,
)
from melora.lastfm.readiness_policy import ArtistCounts, artist_weight, publish
from tests.unit.test_signal_reader import USER, _reader, _run

NOW = datetime(2026, 10, 31, 12, 0, 0, tzinfo=UTC)


def _merge(**overrides):  # noqa: ANN003, ANN202
    sources = {"overall": {}, "month": {}, "recent_30d": {}, "local_listens": {}, "explicit": (), "followed": ()}
    sources.update(overrides)
    return merge_artist_counts(**sources)


def test_loved_y_like_de_la_misma_pista_cuentan_una_vez() -> None:
    loved = [("queen", "bohemian rhapsody"), ("abba", "waterloo")]
    likes = [("queen", "bohemian rhapsody"), ("queen", "radio ga ga")]
    assert union_explicit(loved, likes) == {
        ("queen", "bohemian rhapsody"),
        ("abba", "waterloo"),
        ("queen", "radio ga ga"),
    }


def test_la_misma_pista_con_artista_distinto_no_se_une() -> None:
    assert len(union_explicit([("a", "intro")], [("b", "intro")])) == 2


def test_las_escuchas_de_lastfm_y_las_locales_van_en_campos_distintos_y_pesan_por_max() -> None:
    [counts] = _merge(overall={"queen": 40}, local_listens={"queen": 35})
    assert (counts.lastfm_overall_playcount, counts.local_listens) == (40, 35)
    assert artist_weight(counts, use_listening_history=True) == 40  # max, no 75
    assert artist_weight(counts, use_listening_history=False) == 40


def test_con_el_interruptor_apagado_lo_local_deja_de_pesar() -> None:
    [counts] = _merge(local_listens={"queen": 90})
    assert artist_weight(counts, use_listening_history=True) == 90
    assert artist_weight(counts, use_listening_history=False) == 0


def test_un_artista_solo_local_o_solo_seguido_aparece_una_vez() -> None:
    result = _merge(local_listens={"solo local": 5}, followed=["solo seguido", "solo local"])
    # Orden por clave: "solo local" < "solo seguido".
    assert result == [
        ArtistCounts(local_listens=5, is_followed=True),
        ArtistCounts(is_followed=True),
    ]


def test_los_explicitos_se_cuentan_por_artista() -> None:
    result = _merge(explicit={("queen", "a"), ("queen", "b"), ("abba", "c")})
    assert sorted(c.explicit_count for c in result) == [1, 2]


def test_no_hay_artistas_sin_ninguna_fuente() -> None:
    assert _merge() == []


def test_seguido_pesa_tres_y_se_suma_a_los_explicitos() -> None:
    [counts] = _merge(overall={"queen": 2}, explicit={("queen", "a")}, followed=["queen"])
    assert counts == ArtistCounts(2, 0, 0, 0, 1, True)
    assert artist_weight(counts, use_listening_history=True) == 2 + 1 + 3


def test_el_plazo_normal_es_de_seis_horas() -> None:
    assert next_eval_at(NOW) == NOW + EVALUATION_INTERVAL == NOW + timedelta(hours=6)
    assert next_eval_at(NOW, seeds_pending=False) == NOW + timedelta(hours=6)


def _next_after(engine_state: str, probed: int, total: int) -> datetime:
    pending = has_pending_seeds(engine_state, probed=probed, total=total)
    return next_eval_at(NOW, seeds_pending=pending)


def test_semillas_pendientes_y_no_ready_evalua_en_quince_minutos() -> None:
    assert _next_after("insufficient", probed=2, total=5) == NOW + timedelta(minutes=15)
    assert _next_after("warming", probed=0, total=5) == NOW + timedelta(minutes=15)


def test_sin_pendientes_sin_semillas_o_ready_el_plazo_sigue_en_seis_horas() -> None:
    six_hours = NOW + timedelta(hours=6)
    assert _next_after("insufficient", probed=5, total=5) == six_hours
    assert _next_after("insufficient", probed=0, total=0) == six_hours
    assert _next_after("ready", probed=2, total=5) == six_hours


def test_con_semillas_pendientes_el_plazo_es_de_quince_minutos() -> None:
    assert next_eval_at(NOW, seeds_pending=True) == NOW + PENDING_SEEDS_EVALUATION_INTERVAL == NOW + timedelta(minutes=15)


def test_el_barrido_inicial_termina_con_las_semillas_sondeadas() -> None:
    assert initial_sweep_done(SweepFacts(True, 10, 10))
    assert not initial_sweep_done(SweepFacts(True, 10, 9))
    assert initial_sweep_done(SweepFacts(True, 4, 4))  # menos de 10 semillas: «no quedan»


def test_sin_haber_leido_los_top_artists_cero_semillas_no_es_barrido_hecho() -> None:
    assert not initial_sweep_done(SweepFacts(False, 0, 0))
    assert initial_sweep_done(SweepFacts(True, 0, 0))


def test_el_aviso_depende_de_lo_publicado_no_del_motor() -> None:
    # `ready` del motor se publica como `warming/initial_generation_pending` (DM-2): de `warming` a `ready`
    # cambia el motor pero no el par publicado, y no debe saltar `status_changed`.
    assert publish("warming", False) == ("warming", "warming")
    assert publish("ready", False) == ("warming", "initial_generation_pending")
    assert published_pair_changed(("insufficient", "insufficient_signals"), publish("warming", False))
    assert not published_pair_changed(publish("ready", False), publish("ready", False))
    assert published_pair_changed(publish("warming", False), publish("ready", False))  # mismo estado, otro reason_code
    assert published_pair_changed(publish("ready", False), publish("ready", True))


class FakeReadiness:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[uuid.UUID, datetime]] = []
        self.error = error

    async def evaluate_if_due(self, user_id: uuid.UUID, now: datetime, *, reads_made: bool, stalled_seeds) -> None:  # noqa: ANN001
        self.calls.append((user_id, now))
        self.reads_made = reads_made
        self.stalled_seeds = stalled_seeds
        if self.error is not None:
            raise self.error


def _with_readiness(readiness: FakeReadiness, **kwargs):  # noqa: ANN003, ANN202
    reader, *rest = _reader([], **kwargs)
    reader._readiness = readiness  # noqa: SLF001
    return reader, rest


def test_el_turno_evalua_al_acabar_para_el_usuario_reclamado() -> None:
    readiness = FakeReadiness()
    reader, _ = _with_readiness(readiness)
    _run(reader)
    assert readiness.calls == [(USER, reader._clock())]  # noqa: SLF001


def test_sin_turno_no_se_evalua() -> None:
    readiness = FakeReadiness()
    reader, _ = _with_readiness(readiness, has_turn=False)
    _run(reader)
    assert readiness.calls == []


def test_un_fallo_del_evaluador_no_rompe_el_turno_y_se_registra_sin_el_mensaje(caplog) -> None:  # noqa: ANN001
    readiness = FakeReadiness(RuntimeError("dato-privado-del-usuario"))
    reader, _ = _with_readiness(readiness)
    with caplog.at_level(logging.ERROR):
        assert asyncio.run(reader.run_turn()) is False
    assert "signals.readiness_failed" in caplog.text
    assert "RuntimeError" in caplog.text
    assert "dato-privado-del-usuario" not in caplog.text
