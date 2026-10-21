"""La caché de progreso en memoria (M19 S6b, spec §1.4)."""

from __future__ import annotations

import uuid

import pytest

from melora.acquisition.models import JobPhase
from melora.realtime.listener import ProgressNotice
from melora.realtime.progress_cache import MAX_SEQ_JUMP, ProgressCache


def _notice(job_id: uuid.UUID, attempt: int, seq: int, done: int = 0) -> ProgressNotice:
    return ProgressNotice(
        job_id=job_id,
        attempt_no=attempt,
        seq=seq,
        bytes_done=done,
        bytes_total=None,
        phase=JobPhase.FETCHING,
    )


def test_un_job_sin_entrada_es_nulo() -> None:
    assert ProgressCache().get(uuid.uuid4()) is None


def test_el_primer_punto_gana_al_nulo() -> None:
    cache, job = ProgressCache(), uuid.uuid4()
    assert cache.update(_notice(job, 1, 1)) is True
    assert cache.get(job) is not None


def test_gana_el_mayor_seq_dentro_del_intento() -> None:
    cache, job = ProgressCache(), uuid.uuid4()
    cache.update(_notice(job, 1, 5, done=50))
    assert cache.update(_notice(job, 1, 4, done=40)) is False
    assert cache.update(_notice(job, 1, 5, done=99)) is False
    assert cache.get(job).bytes_done == 50  # type: ignore[union-attr]
    assert cache.update(_notice(job, 1, 6, done=60)) is True
    assert cache.get(job).bytes_done == 60  # type: ignore[union-attr]


def test_un_intento_mayor_gana_aunque_su_seq_sea_menor() -> None:
    cache, job = ProgressCache(), uuid.uuid4()
    cache.update(_notice(job, 1, 900, done=900))
    assert cache.update(_notice(job, 2, 1, done=1)) is True
    assert cache.get(job).attempt_no == 2  # type: ignore[union-attr]
    # Y un aviso tardío del intento anterior no lo pisa.
    assert cache.update(_notice(job, 1, 901, done=901)) is False
    assert cache.get(job).attempt_no == 2  # type: ignore[union-attr]


def test_un_seq_que_salta_mas_de_la_cota_en_el_mismo_intento_se_rechaza() -> None:
    cache, job = ProgressCache(), uuid.uuid4()
    cache.update(_notice(job, 1, 5))

    assert cache.update(_notice(job, 1, 5 + MAX_SEQ_JUMP + 1)) is False
    # El aviso real que sigue no queda congelado por el falso.
    assert cache.update(_notice(job, 1, 6)) is True
    assert cache.update(_notice(job, 1, 6 + MAX_SEQ_JUMP)) is True


def test_con_la_entrada_ausente_se_acepta_cualquier_seq() -> None:
    cache, job = ProgressCache(), uuid.uuid4()

    assert cache.update(_notice(job, 1, 10**9)) is True


def test_discard_borra_la_entrada_y_es_idempotente() -> None:
    cache, job = ProgressCache(), uuid.uuid4()
    cache.update(_notice(job, 1, 1))
    cache.discard(job)
    assert cache.get(job) is None
    cache.discard(job)
    assert len(cache) == 0


def test_tras_borrar_cualquier_punto_vuelve_a_ganar() -> None:
    cache, job = ProgressCache(), uuid.uuid4()
    cache.update(_notice(job, 3, 10))
    cache.discard(job)
    assert cache.update(_notice(job, 1, 1)) is True


def test_el_tope_expulsa_la_entrada_menos_reciente() -> None:
    cache = ProgressCache(max_entries=3)
    jobs = [uuid.uuid4() for _ in range(4)]
    for job in jobs[:3]:
        cache.update(_notice(job, 1, 1))
    cache.update(_notice(jobs[0], 1, 2))  # jobs[1] pasa a ser el más antiguo
    cache.update(_notice(jobs[3], 1, 1))

    assert len(cache) == 3
    assert cache.get(jobs[1]) is None
    assert all(cache.get(job) is not None for job in (jobs[0], jobs[2], jobs[3]))


def test_avisos_falsos_no_hacen_crecer_la_memoria_sin_limite() -> None:
    cache = ProgressCache(max_entries=10)
    for _ in range(500):
        cache.update(_notice(uuid.uuid4(), 1, 1))
    assert len(cache) == 10


def test_un_tope_menor_que_uno_se_rechaza() -> None:
    with pytest.raises(ValueError):
        ProgressCache(max_entries=0)
