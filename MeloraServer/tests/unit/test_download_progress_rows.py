"""`download_progress` en las filas de lista y el escritor de progreso (M14, D-224)."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from melora.acquisition.models import JobState, OwnJobProgress
from melora.acquisition.service import OwnTrackAcquisitionStates
from melora.acquisition.settings import WorkerSettings
from melora.acquisition.worker import LatestProgressWriter, ProgressThrottle
from melora.catalog.availability import TrackAvailability
from melora.catalog.queries import AlbumDetail, AlbumTrack, VariantFields
from melora.identity.permissions import Permission
from melora.interfaces.http.list_bulk import NO_BULK
from melora.interfaces.http.routes.catalog import _album_detail_body
from melora.interfaces.http.track_row import RowAvailability, download_progress_body
from melora.providers.audio_source import AcquisitionProgress
from tests.unit.user_state_helpers import EMPTY_USER_STATE


def test_downloading_con_total_publica_el_contrato_del_adr() -> None:
    body = download_progress_body(
        RowAvailability.DOWNLOADING,
        OwnJobProgress(
            bytes_done=1_234_567, bytes_total=2_930_000, phase="downloading", state="downloading"
        ),
    )

    assert body == {
        "progress_percent": 42.14,
        "downloaded_bytes": 1_234_567,
        "total_bytes": 2_930_000,
        "speed_bytes_per_second": None,
        "eta_seconds": None,
        "phase": "downloading",
        "state": "downloading",
    }


def test_sin_total_el_porcentaje_es_null_y_no_cero() -> None:
    body = download_progress_body(
        RowAvailability.DOWNLOADING, OwnJobProgress(bytes_done=500, bytes_total=None)
    )

    assert body is not None
    assert body["progress_percent"] is None
    assert body["downloaded_bytes"] == 500


@pytest.mark.parametrize(
    "availability", [a for a in RowAvailability if a is not RowAvailability.DOWNLOADING]
)
def test_fuera_de_downloading_es_null(availability: RowAvailability) -> None:
    assert download_progress_body(availability, OwnJobProgress(10, 100)) is None


def test_sin_job_propio_es_null() -> None:
    assert download_progress_body(RowAvailability.DOWNLOADING, None) is None


def _album_track(track_no: int) -> AlbumTrack:
    return AlbumTrack(
        id=uuid.uuid4(),
        title=f"Pista {track_no}",
        disc_no=1,
        track_no=track_no,
        duration_ms=180_000,
        variant=VariantFields(
            version_type="studio",
            explicitness="none",
            version_label="",
            remaster_year=None,
            is_official_audio=True,
        ),
        variant_key="studio",
        availability=TrackAvailability.METADATA_ONLY,
        playable_asset=None,
        artists=(),
    )


def test_el_album_solo_lleva_progreso_en_el_job_propio_descargando() -> None:
    own_downloading, own_queued, other_users = (_album_track(n) for n in (1, 2, 3))
    album = AlbumDetail(
        id=uuid.uuid4(),
        title="Álbum",
        primary_artist_id=uuid.uuid4(),
        primary_artist_name="Artista",
        release_date=None,
        release_type="album",
        edition="standard",
        total_tracks=3,
        tracks=(own_downloading, own_queued, other_users),
    )

    # `other_users` no aparece en los mapas: así llega una pista cuyo único job
    # vivo es de otro usuario (D-83, `find_own_active_jobs`).
    body = _album_detail_body(
        album,
        permissions=frozenset({Permission.PLAYBACK_USE}),
        own_acquisition_states=OwnTrackAcquisitionStates(
            active_job_states={
                own_downloading.id: JobState.DOWNLOADING,
                own_queued.id: JobState.QUEUED,
            },
            previously_failed_track_ids=frozenset(),
            active_job_progress={
                own_downloading.id: OwnJobProgress(bytes_done=50, bytes_total=200),
                own_queued.id: OwnJobProgress(bytes_done=0, bytes_total=None),
            },
        ),
        pending_pick_track_ids=frozenset(),
        own_batch_items={},
        bulk_info=NO_BULK,
        user_states={t.id: EMPTY_USER_STATE for t in album.tracks},
        saved_at=None,
        user_is_paused=False,
    )

    rows = body["items"]  # type: ignore[index]
    assert rows[0]["availability"] == "downloading"
    assert rows[0]["download_progress"]["progress_percent"] == 25.0
    assert rows[1]["download_progress"] is None
    assert rows[2]["download_progress"] is None


def test_el_umbral_por_defecto_es_medio_segundo_o_un_por_ciento() -> None:
    settings = WorkerSettings()
    assert settings.progress_min_interval_seconds == 0.5
    assert settings.progress_min_percent_step == 1.0


class _Clock:
    value = 0.0

    def __call__(self) -> float:
        return self.value


def _progress(done: int, total: int = 1000) -> AcquisitionProgress:
    return AcquisitionProgress(
        downloaded_bytes=done, total_bytes=total, speed_bps=None, eta_s=None
    )


def test_el_throttle_emite_a_los_medio_segundos_o_al_uno_por_ciento() -> None:
    clock = _Clock()
    throttle = ProgressThrottle(min_interval_seconds=0.5, min_percent_step=1.0, monotonic=clock)
    throttle.record_write(_progress(100))  # 10 %

    clock.value = 0.1
    assert throttle.should_write(_progress(105)) is False  # +0,5 %, 0,1 s
    assert throttle.should_write(_progress(110)) is True  # +1 % antes del intervalo
    clock.value = 0.5
    assert throttle.should_write(_progress(101)) is True  # intervalo, aunque el % no avance


async def test_una_escritura_vieja_no_se_confirma_despues_de_una_nueva() -> None:
    committed: list[int] = []
    release_first = asyncio.Event()

    async def write(progress: AcquisitionProgress) -> None:
        if progress.downloaded_bytes == 1:
            await release_first.wait()  # la primera escritura queda lenta
        committed.append(progress.downloaded_bytes or 0)

    writer = LatestProgressWriter(write)
    writer.submit(_progress(1))
    await asyncio.sleep(0)
    writer.submit(_progress(2))
    writer.submit(_progress(3))  # sustituye a la 2 en la ranura pendiente
    release_first.set()
    await writer.close()

    assert committed == [1, 3]


async def test_submit_no_espera_a_la_base() -> None:
    never = asyncio.Event()

    async def write(progress: AcquisitionProgress) -> None:
        await never.wait()

    writer = LatestProgressWriter(write)
    writer.submit(_progress(1))  # vuelve de inmediato aunque la escritura no acabe
    assert writer._runner is not None and not writer._runner.done()
    writer._runner.cancel()


def test_el_porcentaje_se_acota_a_100_si_bytes_done_supera_el_total() -> None:
    body = download_progress_body(
        RowAvailability.DOWNLOADING, OwnJobProgress(bytes_done=300, bytes_total=200)
    )
    assert body is not None
    assert body["progress_percent"] == 100.0


def test_el_porcentaje_de_me_downloads_se_acota_a_100() -> None:
    from melora.acquisition.progress_projection import percent_of

    assert percent_of(300, 200) == 100.0
