from __future__ import annotations

import pytest

from melora.personalization.graph_provider_access import (
    ARTIST_TOP_TRACKS,
    GRAPH_CAPABILITIES,
    GRAPH_PROVIDERS,
    SIMILAR_ARTISTS,
    GraphProviderInputs,
    graph_provider_access,
)

_OTHER_LB = tuple(c for c in GRAPH_CAPABILITIES if c != ARTIST_TOP_TRACKS)


def _inputs(**overrides: object) -> GraphProviderInputs:
    base: dict[str, object] = {
        "lastfm_key_configured": True,
        "lastfm_pro_required": False,
        "lastfm_stopped": False,
        "listenbrainz_token_configured": True,
        "listenbrainz_reader_enabled": True,
    }
    base.update(overrides)
    return GraphProviderInputs(**base)  # type: ignore[arg-type]


def test_todo_disponible_pide_y_lee_los_dos_en_orden_fijo() -> None:
    access = graph_provider_access(_inputs())
    for capability in GRAPH_CAPABILITIES:
        assert access.fetchable[capability] == ("lastfm", "listenbrainz")
        assert access.readable[capability] == ("lastfm", "listenbrainz")


def test_sin_lector_listenbrainz_no_se_pide_en_ninguna_capacidad_pero_se_lee() -> None:
    access = graph_provider_access(_inputs(listenbrainz_reader_enabled=False))
    for capability in GRAPH_CAPABILITIES:
        assert access.fetchable[capability] == ("lastfm",)
        assert access.readable[capability] == ("lastfm", "listenbrainz")


def test_sin_lector_y_sin_lastfm_no_se_pide_nada_y_listenbrainz_no_aporta_sin_filas() -> None:
    access = graph_provider_access(_inputs(listenbrainz_reader_enabled=False, lastfm_pro_required=True))
    assert all(providers == () for providers in access.fetchable.values())
    assert not access.contributes("listenbrainz")


@pytest.mark.parametrize(
    "overrides",
    [
        {"lastfm_key_configured": False},
        {"lastfm_pro_required": True},
        {"lastfm_stopped": True},
    ],
)
def test_lastfm_no_disponible_no_se_pide_ni_se_lee_en_ninguna_capacidad(
    overrides: dict[str, object],
) -> None:
    access = graph_provider_access(_inputs(**overrides))
    for capability in GRAPH_CAPABILITIES:
        assert access.fetchable[capability] == ("listenbrainz",)
        assert access.readable[capability] == ("listenbrainz",)


def test_fallo_sostenido_de_listenbrainz_no_se_pide_pero_se_lee() -> None:
    access = graph_provider_access(_inputs(listenbrainz_failing_capabilities=frozenset({SIMILAR_ARTISTS})))
    assert access.fetchable[SIMILAR_ARTISTS] == ("lastfm",)
    assert access.readable[SIMILAR_ARTISTS] == ("lastfm", "listenbrainz")
    for capability in GRAPH_CAPABILITIES:
        if capability != SIMILAR_ARTISTS:
            assert "listenbrainz" in access.fetchable[capability]


def test_sin_token_solo_el_material_por_artista_de_listenbrainz_deja_de_pedirse() -> None:
    access = graph_provider_access(_inputs(listenbrainz_token_configured=False))
    assert access.fetchable[ARTIST_TOP_TRACKS] == ("lastfm",)
    assert access.readable[ARTIST_TOP_TRACKS] == ("lastfm", "listenbrainz")
    for capability in _OTHER_LB:
        assert access.fetchable[capability] == ("lastfm", "listenbrainz")


def test_token_con_fallo_sostenido_en_material_por_artista_no_se_pide() -> None:
    access = graph_provider_access(_inputs(listenbrainz_failing_capabilities=frozenset({ARTIST_TOP_TRACKS})))
    assert access.fetchable[ARTIST_TOP_TRACKS] == ("lastfm",)


def test_lastfm_sin_nada_y_listenbrainz_sin_token_ni_filas_no_aporta_ninguno() -> None:
    access = graph_provider_access(
        _inputs(
            lastfm_key_configured=False,
            listenbrainz_token_configured=False,
            listenbrainz_failing_capabilities=frozenset(c for c in GRAPH_CAPABILITIES),
        )
    )
    assert not access.contributes("lastfm")
    assert not access.contributes("listenbrainz")


def test_aporta_por_filas_legibles_aunque_no_se_pida_nada() -> None:
    access = graph_provider_access(
        _inputs(lastfm_pro_required=True, lastfm_has_readable_rows=True)
    )
    assert all("lastfm" not in providers for providers in access.fetchable.values())
    assert access.contributes("lastfm")


def test_listenbrainz_con_todo_en_fallo_aporta_si_tiene_filas_legibles() -> None:
    access = graph_provider_access(
        _inputs(
            listenbrainz_failing_capabilities=frozenset(GRAPH_CAPABILITIES),
            listenbrainz_has_readable_rows=True,
        )
    )
    assert all("listenbrainz" not in providers for providers in access.fetchable.values())
    assert access.contributes("listenbrainz")


def test_aporta_si_se_le_puede_pedir_alguna_capacidad_sin_filas() -> None:
    access = graph_provider_access(_inputs())
    assert access.contributes("lastfm")
    assert access.contributes("listenbrainz")

