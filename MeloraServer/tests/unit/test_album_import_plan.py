"""El plan puro de la importación de un álbum (D-257, saved-album-import.md §1.3)."""

from __future__ import annotations

import pytest

from melora.catalog.album_import import (
    AlbumNotImportableError,
    AlbumProviderUnavailableError,
    plan_album_import,
)
from melora.catalog.materialization import MAX_DURATION_SECONDS
from melora.providers.catalog import AlbumDetail, ArtistRef, CandidateTrack

ATV = "MUSIC_VIDEO_TYPE_ATV"
OMV = "MUSIC_VIDEO_TYPE_OMV"
ARTIST = ArtistRef(name="Queen", provider_id="UC_queen")


def _track(n: int, *, video_type: str = ATV, **overrides: object) -> CandidateTrack:
    fields: dict[str, object] = {
        "video_id": f"vid{n:04d}",
        "title": f"Song {n}",
        "artists": (ARTIST,),
        "duration_s": 200,
        "video_type": video_type,
    }
    fields.update(overrides)
    return CandidateTrack(**fields)  # type: ignore[arg-type]


def _album(tracks: tuple[CandidateTrack, ...], **overrides: object) -> AlbumDetail:
    fields: dict[str, object] = {
        "browse_id": "MPREb_abc",
        "title": "  Night  ",
        "artists": (ARTIST,),
        "year": 1975,
        "tracks": tracks,
    }
    fields.update(overrides)
    return AlbumDetail(**fields)  # type: ignore[arg-type]


def test_solo_atv_conserva_el_orden_y_marca_audio_oficial() -> None:
    plan = plan_album_import(_album((_track(1), _track(2))), audio_versions_resolved=True)

    assert plan.title == "Night"
    assert plan.release_year == 1975
    assert plan.album_artist.youtube_music_id == "UC_queen"
    assert [(p.track_no, p.video_id, p.is_official_audio) for p in plan.positions] == [
        (1, "vid0001", True),
        (2, "vid0002", True),
    ]
    assert plan.positions[0].duration_ms == 200_000


def test_omv_sin_atv_no_es_audio_oficial() -> None:
    plan = plan_album_import(
        _album((_track(1), _track(2, video_type=OMV))), audio_versions_resolved=True
    )

    assert [p.is_official_audio for p in plan.positions] == [True, False]
    assert plan.positions[1].video_id == "vid0002"


@pytest.mark.parametrize(
    "overrides",
    [
        {"video_id": ""},
        {"title": "   "},
        {"duration_s": None},
        {"duration_s": 0},
        {"duration_s": -5},
        {"duration_s": MAX_DURATION_SECONDS + 1},
    ],
    ids=["sin_video_id", "sin_titulo", "sin_duracion", "cero", "negativa", "sobre_el_techo"],
)
def test_una_posicion_no_importable_se_omite_y_deja_hueco(overrides: dict[str, object]) -> None:
    plan = plan_album_import(
        _album((_track(1), _track(2, **overrides), _track(3))), audio_versions_resolved=True
    )

    assert [p.track_no for p in plan.positions] == [1, 3]


def test_la_duracion_en_el_techo_se_acepta() -> None:
    plan = plan_album_import(
        _album((_track(1, duration_s=MAX_DURATION_SECONDS),)), audio_versions_resolved=True
    )

    assert len(plan.positions) == 1


def test_video_id_repetido_se_queda_con_la_primera() -> None:
    plan = plan_album_import(
        _album((_track(1), _track(2, video_id="vid0001"), _track(3))),
        audio_versions_resolved=True,
    )

    assert [p.track_no for p in plan.positions] == [1, 3]


def test_doscientas_posiciones_se_aceptan() -> None:
    tracks = tuple(_track(n) for n in range(1, 201))

    plan = plan_album_import(_album(tracks), audio_versions_resolved=True)

    assert len(plan.positions) == 200


def test_doscientas_una_posiciones_se_rechazan() -> None:
    tracks = tuple(_track(n) for n in range(1, 202))

    with pytest.raises(AlbumNotImportableError):
        plan_album_import(_album(tracks), audio_versions_resolved=True)


def test_el_tope_cuenta_posiciones_aunque_se_omitan() -> None:
    tracks = tuple(_track(n, title="") for n in range(1, 202))

    with pytest.raises(AlbumNotImportableError):
        plan_album_import(_album(tracks), audio_versions_resolved=True)


@pytest.mark.parametrize("artists", [(), (ArtistRef(name="  "),)], ids=["vacio", "nombre_en_blanco"])
def test_sin_artista_de_album_no_es_importable(artists: tuple[ArtistRef, ...]) -> None:
    with pytest.raises(AlbumNotImportableError):
        plan_album_import(_album((_track(1),), artists=artists), audio_versions_resolved=True)


def test_ninguna_posicion_importable_no_es_importable() -> None:
    with pytest.raises(AlbumNotImportableError):
        plan_album_import(
            _album((_track(1, title=""), _track(2, video_id=""))), audio_versions_resolved=True
        )


def test_album_sin_pistas_no_es_importable() -> None:
    with pytest.raises(AlbumNotImportableError):
        plan_album_import(_album(()), audio_versions_resolved=True)


def test_sustitucion_fallida_con_omv_es_proveedor_caido() -> None:
    with pytest.raises(AlbumProviderUnavailableError):
        plan_album_import(
            _album((_track(1), _track(2, video_type=OMV))), audio_versions_resolved=False
        )


def test_sustitucion_fallida_sin_omv_se_ignora() -> None:
    plan = plan_album_import(_album((_track(1), _track(2))), audio_versions_resolved=False)

    assert len(plan.positions) == 2


def test_un_omv_omitido_no_cuenta_para_la_sustitucion_fallida() -> None:
    plan = plan_album_import(
        _album((_track(1), _track(2, video_type=OMV, duration_s=None))),
        audio_versions_resolved=False,
    )

    assert len(plan.positions) == 1


@pytest.mark.parametrize("year", [999, 10000, 0, -1])
def test_anio_fuera_de_rango_es_none(year: int) -> None:
    plan = plan_album_import(_album((_track(1),), year=year), audio_versions_resolved=True)

    assert plan.release_year is None


@pytest.mark.parametrize("year", [1000, 9999])
def test_anio_en_los_extremos_se_conserva(year: int) -> None:
    plan = plan_album_import(_album((_track(1),), year=year), audio_versions_resolved=True)

    assert plan.release_year == year


def test_anio_ausente_es_none() -> None:
    plan = plan_album_import(_album((_track(1),), year=None), audio_versions_resolved=True)

    assert plan.release_year is None


def test_pista_sin_artista_hereda_el_del_album() -> None:
    plan = plan_album_import(_album((_track(1, artists=()),)), audio_versions_resolved=True)

    assert plan.positions[0].artist == plan.album_artist


def test_artista_de_pista_propio_gana_al_del_album() -> None:
    guest = ArtistRef(name="Guest", provider_id="UC_guest")
    plan = plan_album_import(_album((_track(1, artists=(guest,)),)), audio_versions_resolved=True)

    assert plan.positions[0].artist.youtube_music_id == "UC_guest"
