"""La decisión y la mezcla puras del refresco de una copia (saved-album-import.md §3.3)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from melora.catalog.album_refresh_plan import (
    BACKOFF_WAIT,
    SKIP_WAIT,
    SUSPECT_CONFIRMATION_WAIT,
    CopyPosition,
    ExistingEntry,
    NewEntry,
    ReadStatus,
    RefreshDecision,
    RefreshOutcome,
    plan_album_refresh,
)
from melora.providers.catalog import AlbumDetail, ArtistRef, CandidateTrack

ATV = "MUSIC_VIDEO_TYPE_ATV"
OMV = "MUSIC_VIDEO_TYPE_OMV"
ARTIST = ArtistRef(name="Queen", provider_id="UC_queen")
NOW = datetime(2026, 10, 27, 12, 0, tzinfo=UTC)


def _track(video_id: str, *, video_type: str = ATV) -> CandidateTrack:
    return CandidateTrack(
        video_id=video_id,
        title=f"Song {video_id}",
        artists=(ARTIST,),
        duration_s=200,
        video_type=video_type,
    )


def _album(video_ids: list[str], *, omv: tuple[str, ...] = (), **overrides: object) -> AlbumDetail:
    fields: dict[str, object] = {
        "browse_id": "MPREb_abc",
        "title": " Night ",
        "artists": (ARTIST,),
        "year": 1975,
        "tracks": tuple(_track(v, video_type=OMV if v in omv else ATV) for v in video_ids),
    }
    fields.update(overrides)
    return AlbumDetail(**fields)  # type: ignore[arg-type]


def _copy(*spec: str) -> tuple[CopyPosition, ...]:
    """'A' presente, 'a!' ausente: el video_id es el texto sin '!'."""
    return tuple(
        CopyPosition(
            track_id=uuid.uuid5(uuid.NAMESPACE_URL, s.rstrip("!")),
            provider_video_id=s.rstrip("!"),
            is_missing_upstream=s.endswith("!"),
        )
        for s in spec
    )


def _tid(video_id: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, video_id)


def _refresh(
    copy: tuple[CopyPosition, ...],
    album: AlbumDetail | None,
    *,
    status: ReadStatus = ReadStatus.OK,
    suspect_since: datetime | None = None,
    resolved: bool = True,
) -> RefreshDecision:
    return plan_album_refresh(
        copy=copy,
        upstream_suspect_since=suspect_since,
        now=NOW,
        status=status,
        album=album,
        audio_versions_resolved=resolved,
    )


def _shape(decision: RefreshDecision) -> list[str]:
    """'A' presente, 'a!' ausente, '+A' nueva."""
    shape: list[str] = []
    by_track = {_tid(v): v for v in "ABCDEFGHIJ"}
    for entry in decision.entries:
        if isinstance(entry, NewEntry):
            shape.append(f"+{entry.position.video_id}")
        else:
            shape.append(by_track[entry.track_id] + ("!" if entry.is_missing else ""))
    return shape


@pytest.mark.parametrize("status", [ReadStatus.UNAVAILABLE, ReadStatus.RATE_LIMITED])
def test_proveedor_caido_o_limitado_es_backoff_sin_cambios(status: ReadStatus) -> None:
    decision = _refresh(_copy("A", "B"), None, status=status)

    assert decision.outcome is RefreshOutcome.BACKOFF
    assert decision.wait == BACKOFF_WAIT == timedelta(minutes=15)
    assert decision.entries == ()
    assert decision.metadata is None
    assert not decision.set_suspect_since and not decision.clear_suspect_since


def test_lectura_normal_aplica_y_limpia_la_sospecha() -> None:
    decision = _refresh(_copy("A", "B"), _album(["A", "B"]), suspect_since=NOW - timedelta(hours=1))

    assert decision.outcome is RefreshOutcome.APPLY
    assert decision.clear_suspect_since
    assert decision.wait is None
    assert _shape(decision) == ["A", "B"]
    assert [e.track_no for e in decision.entries] == [1, 2]
    assert decision.metadata is not None and decision.metadata.title == "Night"


def test_exactamente_el_50_por_ciento_perdido_no_es_sospechoso() -> None:
    decision = _refresh(_copy("A", "B", "C", "D"), _album(["A", "B"]))

    assert decision.outcome is RefreshOutcome.APPLY
    assert _shape(decision) == ["A", "B", "C!", "D!"]
    assert decision.summary.marked == 2


def test_mas_del_50_por_ciento_perdido_es_sospechoso_la_primera_vez() -> None:
    decision = _refresh(_copy("A", "B", "C", "D"), _album(["A"]))

    assert decision.outcome is RefreshOutcome.FIRST_SUSPECT
    assert decision.set_suspect_since
    assert decision.wait == timedelta(hours=24)
    assert decision.entries == ()
    assert decision.summary.marked == 0


def test_la_sospecha_cuenta_solo_las_presentes() -> None:
    # 2 presentes, 1 perdida (50 %): no es sospechoso aunque haya ausentes viejas.
    decision = _refresh(_copy("A", "B", "C!", "D!"), _album(["A"]))

    assert decision.outcome is RefreshOutcome.APPLY
    assert _shape(decision) == ["A", "B!", "C!", "D!"]


def test_sospechosa_antes_de_24h_espera_sin_cambiar() -> None:
    since = NOW - timedelta(hours=23, minutes=59)
    decision = _refresh(_copy("A", "B", "C"), _album(["A"]), suspect_since=since)

    assert decision.outcome is RefreshOutcome.SUSPECT_WAIT
    assert decision.wait == timedelta(minutes=1)
    assert not decision.set_suspect_since and not decision.clear_suspect_since
    assert decision.entries == ()


def test_sospechosa_con_24h_exactas_se_aplica_con_marcado() -> None:
    since = NOW - SUSPECT_CONFIRMATION_WAIT
    decision = _refresh(_copy("A", "B", "C"), _album(["A"]), suspect_since=since)

    assert decision.outcome is RefreshOutcome.APPLY
    assert decision.clear_suspect_since
    assert _shape(decision) == ["A", "B!", "C!"]
    assert decision.summary.marked == 2


def test_not_found_la_primera_vez_no_marca_nada() -> None:
    decision = _refresh(_copy("A", "B"), None, status=ReadStatus.NOT_FOUND)

    assert decision.outcome is RefreshOutcome.FIRST_SUSPECT
    assert decision.set_suspect_since
    assert decision.entries == ()


def test_not_found_antes_de_24h_espera() -> None:
    decision = _refresh(
        _copy("A"), None, status=ReadStatus.NOT_FOUND, suspect_since=NOW - timedelta(hours=1)
    )

    assert decision.outcome is RefreshOutcome.SUSPECT_WAIT
    assert decision.wait == timedelta(hours=23)


def test_not_found_confirmado_marca_todas_y_conserva_el_orden() -> None:
    decision = _refresh(
        _copy("A", "B!", "C"),
        None,
        status=ReadStatus.NOT_FOUND,
        suspect_since=NOW - timedelta(hours=25),
    )

    assert decision.outcome is RefreshOutcome.APPLY
    assert decision.clear_suspect_since
    assert _shape(decision) == ["A!", "B!", "C!"]
    assert [e.track_no for e in decision.entries] == [1, 2, 3]
    assert decision.summary.marked == 2 and decision.summary.kept == 1
    assert decision.metadata is None


def test_una_ausente_que_vuelve_se_reactiva() -> None:
    decision = _refresh(_copy("A", "B!", "C"), _album(["A", "B", "C"]))

    assert decision.outcome is RefreshOutcome.APPLY
    assert _shape(decision) == ["A", "B", "C"]
    assert decision.summary.unmarked == 1
    assert decision.summary.marked == 0


def test_ausente_en_medio_queda_tras_su_predecesor() -> None:
    # B no viene; el proveedor reordena a [C, A]; B cuelga de A.
    decision = _refresh(_copy("A", "B", "C"), _album(["C", "A"]))

    assert _shape(decision) == ["C", "A", "B!"]
    assert [e.track_no for e in decision.entries] == [1, 2, 3]


def test_ausente_al_principio_se_queda_al_principio() -> None:
    decision = _refresh(_copy("A", "B", "C"), _album(["C", "B"]))

    assert _shape(decision) == ["A!", "C", "B"]


def test_ausentes_seguidas_conservan_su_orden_relativo() -> None:
    # Ejemplo del docstring de _apply_merge: copia [A, B!, C, D], lectura [D, A, E].
    decision = _refresh(_copy("A", "B!", "C", "D"), _album(["D", "A", "E"]))

    assert _shape(decision) == ["D", "A", "B!", "C!", "+E"]
    assert decision.summary.added == 1
    assert decision.summary.marked == 1
    assert decision.summary.kept == 1


def test_posicion_nueva_lleva_la_planned_position_y_numero_final() -> None:
    decision = _refresh(_copy("A"), _album(["A", "E"]))

    new = decision.entries[1]
    assert isinstance(new, NewEntry)
    assert new.track_no == 2
    assert new.position.video_id == "E"
    assert new.position.title == "Song E"
    assert decision.summary.added == 1


def test_las_pistas_existentes_conservan_su_track_id() -> None:
    decision = _refresh(_copy("A", "B"), _album(["B", "A"]))

    assert decision.entries == (
        ExistingEntry(track_no=1, track_id=_tid("B"), is_missing=False),
        ExistingEntry(track_no=2, track_id=_tid("A"), is_missing=False),
    )


def _ids(n: int) -> list[str]:
    return [f"v{i:04d}" for i in range(n)]


def _cap_case(new_positions: int) -> RefreshDecision:
    """Copia de 100; la lectura conserva 50 y trae `new_positions` nuevas: quedan 50 ausentes."""
    read = _ids(100)[:50] + [f"n{i:04d}" for i in range(new_positions)]
    return _refresh(_copy(*_ids(100)), _album(read))


def test_tope_exacto_de_200_se_aplica() -> None:
    decision = _cap_case(100)  # 50 + 100 presentes + 50 ausentes = 200

    assert decision.outcome is RefreshOutcome.APPLY
    assert len(decision.entries) == 200


def test_tope_201_es_skip_cap_sin_tocar_posiciones() -> None:
    decision = _cap_case(101)  # 201

    assert decision.outcome is RefreshOutcome.SKIP_CAP
    assert decision.wait == SKIP_WAIT == timedelta(hours=24)
    assert decision.entries == ()
    assert not decision.clear_suspect_since


def test_sustitucion_fallida_con_omv_aplica_solo_metadatos() -> None:
    album = _album(["A", "B"], omv=("B",), title=" Nueva ", year=1980)
    decision = _refresh(_copy("A", "B", "C"), album, resolved=False)

    assert decision.outcome is RefreshOutcome.METADATA_ONLY
    assert decision.wait == BACKOFF_WAIT
    assert decision.entries == ()
    assert decision.metadata is not None
    assert decision.metadata.title == "Nueva"
    assert decision.metadata.title_normalized
    assert decision.metadata.release_year == 1980
    assert decision.metadata.album_artist.name == "Queen"
    assert not decision.clear_suspect_since


def test_sustitucion_fallida_sin_omv_es_una_lectura_normal() -> None:
    decision = _refresh(_copy("A"), _album(["A", "B"]), resolved=False)

    assert decision.outcome is RefreshOutcome.APPLY


def test_metadatos_invalidos_con_sustitucion_fallida_se_omiten() -> None:
    album = _album(["A", "B"], omv=("B",), artists=())
    decision = _refresh(_copy("A"), album, resolved=False)

    assert decision.outcome is RefreshOutcome.SKIP_NOT_IMPORTABLE
    assert decision.wait == SKIP_WAIT


def test_album_no_importable_se_omite_sin_tocar_nada() -> None:
    decision = _refresh(_copy("A", "B"), _album(["A"], artists=()))

    assert decision.outcome is RefreshOutcome.SKIP_NOT_IMPORTABLE
    assert decision.wait == SKIP_WAIT == timedelta(hours=24)
    assert decision.entries == ()
    assert not decision.set_suspect_since and not decision.clear_suspect_since


def test_mas_de_200_posiciones_leidas_se_omite() -> None:
    decision = _refresh(_copy("A"), _album(_ids(201)))

    assert decision.outcome is RefreshOutcome.SKIP_NOT_IMPORTABLE
    assert decision.wait == SKIP_WAIT


def test_lectura_ok_sin_album_es_un_error_de_programacion() -> None:
    with pytest.raises(ValueError):
        _refresh(_copy("A"), None)
