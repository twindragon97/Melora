"""Reglas SA-1 de `project_job_progress` ante avisos hostiles (M19 S7a3, A8-F1/F2).

`NOTIFY` no está autenticado: el aviso nunca puede hacer mentir al porcentaje.
"""

from __future__ import annotations

import uuid

from melora.acquisition.models import JobPhase, JobState
from melora.acquisition.progress_projection import discard_settled_notice, project_job_progress
from melora.acquisition.store import JobAttempts
from melora.realtime.progress_cache import ProgressCache
from melora.realtime.listener import ProgressNotice

_JOB_ID = uuid.uuid4()


def _notice(
    *, bytes_done: int, bytes_total: int | None, phase: JobPhase = JobPhase.FETCHING
) -> ProgressNotice:
    return ProgressNotice(
        job_id=_JOB_ID,
        attempt_no=1,
        seq=3,
        bytes_done=bytes_done,
        bytes_total=bytes_total,
        phase=phase,
    )


def _project(
    *,
    bytes_done: int = 100,
    bytes_total: int | None = 1000,
    phase: JobPhase | None = JobPhase.FETCHING,
    notice: ProgressNotice,
):  # type: ignore[no-untyped-def]
    return project_job_progress(
        state=JobState.DOWNLOADING,
        bytes_done=bytes_done,
        bytes_total=bytes_total,
        phase=phase,
        current_attempt=1,
        notice=notice,
    )


def test_aviso_por_debajo_de_lo_persistido_se_descarta_entero() -> None:
    progress = _project(
        bytes_done=800, notice=_notice(bytes_done=10, bytes_total=20, phase=JobPhase.INGESTING)
    )

    assert (progress.bytes_done, progress.bytes_total, progress.percent) == (800, 1000, 80.0)
    assert (progress.phase, progress.progress_seq) == ("fetching", None)


def test_total_cero_del_aviso_es_nulo() -> None:
    progress = _project(bytes_total=None, notice=_notice(bytes_done=500, bytes_total=0))

    assert (progress.bytes_done, progress.bytes_total, progress.percent) == (500, None, None)


def test_total_enorme_sin_total_persistido_no_hace_bytes_done_mayor_que_el_total() -> None:
    progress = _project(bytes_total=None, notice=_notice(bytes_done=10_000, bytes_total=2**62))

    assert progress.bytes_total == 2**62
    assert progress.bytes_done == 10_000
    assert progress.percent == 0.0


def test_el_total_persistido_no_lo_pisa_el_aviso() -> None:
    smaller = _project(notice=_notice(bytes_done=500, bytes_total=10))
    larger = _project(notice=_notice(bytes_done=500, bytes_total=10**9))

    assert (smaller.bytes_total, smaller.bytes_done, smaller.percent) == (1000, 500, 50.0)
    assert (larger.bytes_total, larger.bytes_done, larger.percent) == (1000, 500, 50.0)


def test_total_del_aviso_menor_que_lo_persistido_nunca_deja_done_por_encima() -> None:
    progress = _project(bytes_total=None, notice=_notice(bytes_done=120, bytes_total=50))

    assert progress.bytes_total == 100
    assert progress.bytes_done == 100


def test_la_fase_del_aviso_no_retrocede_respecto_a_la_persistida() -> None:
    progress = _project(
        phase=JobPhase.INGESTING, notice=_notice(bytes_done=500, bytes_total=1000, phase=JobPhase.PROBING)
    )

    assert progress.phase == "ingesting"
    assert progress.bytes_done == 500


def test_la_fase_del_aviso_avanza_sobre_la_persistida() -> None:
    progress = _project(
        phase=JobPhase.FETCHING,
        notice=_notice(bytes_done=500, bytes_total=1000, phase=JobPhase.POSTPROCESSING),
    )

    assert progress.phase == "postprocessing"


def test_tras_reencolar_el_aviso_del_intento_nuevo_con_bytes_bajos_se_sirve() -> None:
    """Escenario clave de S7a3: el reaper reencoló (persistido `bytes_done = 0`,
    `bytes_total = NULL`), el worker abrió el intento 2 y su aviso lleva pocos
    bytes. El aviso se sirve; el aviso del intento 1 muerto, no."""
    new_attempt = ProgressNotice(
        job_id=_JOB_ID,
        attempt_no=2,
        seq=1,
        bytes_done=40,
        bytes_total=None,
        phase=JobPhase.FETCHING,
    )

    served = project_job_progress(
        state=JobState.DOWNLOADING,
        bytes_done=0,
        bytes_total=None,
        phase=JobPhase.FETCHING,
        current_attempt=2,
        notice=new_attempt,
    )
    dead_attempt = project_job_progress(
        state=JobState.DOWNLOADING,
        bytes_done=0,
        bytes_total=None,
        phase=JobPhase.FETCHING,
        current_attempt=2,
        notice=_notice(bytes_done=900, bytes_total=1000),
    )

    assert (served.bytes_done, served.attempt, served.progress_seq) == (40, 2, 1)
    assert (dead_attempt.bytes_done, dead_attempt.progress_seq) == (0, None)


def _cache_with_notice(attempt_no: int) -> ProgressCache:
    cache = ProgressCache()
    cache.update(
        ProgressNotice(
            job_id=_JOB_ID,
            attempt_no=attempt_no,
            seq=1,
            bytes_done=1,
            bytes_total=None,
            phase=JobPhase.FETCHING,
        )
    )
    return cache


def _discard(cache: ProgressCache, attempts: JobAttempts | None) -> None:
    discard_settled_notice(cache, job_id=_JOB_ID, state=JobState.QUEUED, attempts=attempts)


def test_descarte_quita_el_aviso_de_un_intento_ya_visto_en_la_foto() -> None:
    cache = _cache_with_notice(1)

    _discard(cache, JobAttempts(latest=1, open=None))

    assert cache.get(_JOB_ID) is None


def test_descarte_conserva_el_aviso_del_siguiente_intento() -> None:
    cache = _cache_with_notice(2)

    _discard(cache, JobAttempts(latest=1, open=None))

    assert cache.get(_JOB_ID) is not None


def test_descarte_quita_un_aviso_con_intento_enorme() -> None:
    cache = _cache_with_notice(10**9)

    _discard(cache, JobAttempts(latest=1, open=None))

    assert cache.get(_JOB_ID) is None


def test_descarte_sin_intentos_en_la_foto_trata_latest_como_cero() -> None:
    far_ahead = _cache_with_notice(5)
    next_one = _cache_with_notice(1)

    _discard(far_ahead, None)
    _discard(next_one, None)

    assert far_ahead.get(_JOB_ID) is None
    assert next_one.get(_JOB_ID) is not None
