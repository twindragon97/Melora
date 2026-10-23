"""`interfaces/http/track_row.py`: proyección de fila por usuario (M6 §7 paso 4,
ADR-0011 §10.2, §10.5, §10.6).

Dominio puro -- sin FastAPI ni SQL -- así que se prueba entero aquí, sin
PostgreSQL. Cubre los siete resultados de la precedencia y su orden, la
tabla de `available_actions[]` recortada por lo servible y por permisos, y
`download_summary` sobre la proyección ya enmascarada.
"""

from __future__ import annotations

import pytest

from melora.catalog.availability import TrackAvailability
from melora.identity.permissions import Permission
from melora.interfaces.http import track_row
from melora.interfaces.http.track_row import (
    OwnBatchItemPhase,
    OwnJobPhase,
    RowAvailability,
    RowAvailabilityInputs,
    available_actions,
    derive_row_availability,
    download_summary,
    own_batch_item_phase,
    strongest_batch_item_phase,
)

_NADA = RowAvailabilityInputs(
    shared_availability=TrackAvailability.METADATA_ONLY,
    has_own_pending_pick=False,
    own_active_job_phase=None,
    own_last_attempt_failed=False,
)


def _con(**cambios: object) -> RowAvailabilityInputs:
    base = {
        "shared_availability": _NADA.shared_availability,
        "has_own_pending_pick": _NADA.has_own_pending_pick,
        "own_active_job_phase": _NADA.own_active_job_phase,
        "own_last_attempt_failed": _NADA.own_last_attempt_failed,
    }
    base.update(cambios)
    return RowAvailabilityInputs(**base)


# --- Los siete resultados, uno a uno -----------------------------------------


def test_metadata_only_sin_nada_propio_es_not_available() -> None:
    assert derive_row_availability(_NADA) is RowAvailability.NOT_AVAILABLE


def test_asset_available_es_available() -> None:
    entradas = _con(shared_availability=TrackAvailability.AVAILABLE)
    assert derive_row_availability(entradas) is RowAvailability.AVAILABLE


def test_asset_unavailable_sin_nada_propio_es_not_available() -> None:
    entradas = _con(shared_availability=TrackAvailability.UNAVAILABLE)
    assert derive_row_availability(entradas) is RowAvailability.NOT_AVAILABLE


def test_pick_propio_pendiente_es_needs_pick() -> None:
    entradas = _con(has_own_pending_pick=True)
    assert derive_row_availability(entradas) is RowAvailability.NEEDS_PICK


def test_solicitud_propia_en_fase_matching_es_matching() -> None:
    entradas = _con(own_active_job_phase=OwnJobPhase.MATCHING)
    assert derive_row_availability(entradas) is RowAvailability.MATCHING


def test_solicitud_propia_en_fase_queued_es_queued() -> None:
    entradas = _con(own_active_job_phase=OwnJobPhase.QUEUED)
    assert derive_row_availability(entradas) is RowAvailability.QUEUED


def test_solicitud_propia_en_fase_downloading_es_downloading() -> None:
    entradas = _con(own_active_job_phase=OwnJobPhase.DOWNLOADING)
    assert derive_row_availability(entradas) is RowAvailability.DOWNLOADING


def test_ultimo_intento_propio_fallido_es_failed() -> None:
    entradas = _con(own_last_attempt_failed=True)
    assert derive_row_availability(entradas) is RowAvailability.FAILED


# --- El orden de la precedencia, no solo el resultado final -----------------


def test_audio_disponible_domina_sobre_una_solicitud_propia_activa() -> None:
    """Paso 1 antes que el paso 3: tener audio ya listo prevalece aunque el
    usuario tenga además una solicitud propia activa (por ejemplo, la pidió
    y otro proceso terminó de traerla mientras tanto).
    """
    entradas = _con(
        shared_availability=TrackAvailability.AVAILABLE,
        own_active_job_phase=OwnJobPhase.DOWNLOADING,
    )
    assert derive_row_availability(entradas) is RowAvailability.AVAILABLE


def test_pick_pendiente_domina_sobre_una_solicitud_propia_activa() -> None:
    """Paso 2 antes que el paso 3."""
    entradas = _con(has_own_pending_pick=True, own_active_job_phase=OwnJobPhase.QUEUED)
    assert derive_row_availability(entradas) is RowAvailability.NEEDS_PICK


def test_solicitud_propia_activa_domina_sobre_un_fallo_previo() -> None:
    """Paso 3 antes que el paso 4: un reintento en curso no es un fallo."""
    entradas = _con(
        own_active_job_phase=OwnJobPhase.MATCHING, own_last_attempt_failed=True
    )
    assert derive_row_availability(entradas) is RowAvailability.MATCHING


def test_sin_solicitud_propia_y_sin_audio_es_not_available_pase_lo_que_pase_global() -> None:
    """D-83, escrito como prueba: esta función no tiene ningún dato del
    estado global del job -- ni lo recibe -- así que no hay forma de que la
    precedencia lo filtre. `RowAvailabilityInputs` es la prueba de que la
    privacidad no depende de que el llamador "se acuerde" de no mirar el
    job de otro: no hay ningún campo por el que colarlo.
    """
    assert derive_row_availability(_NADA) is RowAvailability.NOT_AVAILABLE


# --- Ítem propio de un lote (M14 §3.5) ---------------------------------------


@pytest.mark.parametrize(
    ("fase", "esperado"),
    [
        (OwnBatchItemPhase.QUEUED, RowAvailability.QUEUED),
        (OwnBatchItemPhase.MATCHING, RowAvailability.MATCHING),
        (OwnBatchItemPhase.NEEDS_PICK, RowAvailability.NEEDS_PICK),
        (OwnBatchItemPhase.FAILED, RowAvailability.FAILED),
    ],
)
def test_item_de_lote_propio_solo_proyecta_su_estado(
    fase: OwnBatchItemPhase, esperado: RowAvailability
) -> None:
    assert derive_row_availability(_con(own_batch_item_phase=fase)) is esperado


@pytest.mark.parametrize("fase", list(OwnBatchItemPhase) + [None])
def test_audio_disponible_domina_sobre_cualquier_item_de_lote(
    fase: OwnBatchItemPhase | None,
) -> None:
    entradas = _con(shared_availability=TrackAvailability.AVAILABLE, own_batch_item_phase=fase)
    assert derive_row_availability(entradas) is RowAvailability.AVAILABLE


def test_item_needs_pick_domina_sobre_un_job_activo() -> None:
    entradas = _con(
        own_batch_item_phase=OwnBatchItemPhase.NEEDS_PICK,
        own_active_job_phase=OwnJobPhase.DOWNLOADING,
    )
    assert derive_row_availability(entradas) is RowAvailability.NEEDS_PICK


def test_pick_abierto_domina_sobre_un_item_deferred() -> None:
    entradas = _con(has_own_pending_pick=True, own_batch_item_phase=OwnBatchItemPhase.QUEUED)
    assert derive_row_availability(entradas) is RowAvailability.NEEDS_PICK


def test_job_activo_domina_sobre_un_item_deferred() -> None:
    entradas = _con(
        own_active_job_phase=OwnJobPhase.DOWNLOADING,
        own_batch_item_phase=OwnBatchItemPhase.MATCHING,
    )
    assert derive_row_availability(entradas) is RowAvailability.DOWNLOADING


def test_item_deferred_domina_sobre_un_fallo_previo() -> None:
    entradas = _con(own_batch_item_phase=OwnBatchItemPhase.QUEUED, own_last_attempt_failed=True)
    assert derive_row_availability(entradas) is RowAvailability.QUEUED


def test_job_activo_domina_sobre_un_item_failed() -> None:
    entradas = _con(
        own_active_job_phase=OwnJobPhase.QUEUED, own_batch_item_phase=OwnBatchItemPhase.FAILED
    )
    assert derive_row_availability(entradas) is RowAvailability.QUEUED


@pytest.mark.parametrize(
    ("estado", "motivo", "esperada"),
    [
        ("deferred", "quota", OwnBatchItemPhase.QUEUED),
        ("deferred", "daily_cap", OwnBatchItemPhase.QUEUED),
        ("deferred", "identity", OwnBatchItemPhase.MATCHING),
        ("deferred", "materialization", OwnBatchItemPhase.MATCHING),
        ("needs_pick", None, OwnBatchItemPhase.NEEDS_PICK),
        ("failed", None, OwnBatchItemPhase.FAILED),
        ("active", None, None),
        ("fulfilled", None, None),
        ("cancelled", None, None),
    ],
)
def test_estado_del_item_a_fase(
    estado: str, motivo: str | None, esperada: OwnBatchItemPhase | None
) -> None:
    assert own_batch_item_phase(estado, motivo) is esperada


def test_varios_items_propios_sobre_la_misma_pista_gana_el_que_pide_atencion() -> None:
    todas = [OwnBatchItemPhase.FAILED, OwnBatchItemPhase.QUEUED, OwnBatchItemPhase.NEEDS_PICK]
    assert strongest_batch_item_phase(todas) is OwnBatchItemPhase.NEEDS_PICK
    assert strongest_batch_item_phase(todas[:2]) is OwnBatchItemPhase.QUEUED
    assert strongest_batch_item_phase([]) is None


def test_un_item_deferred_anuncia_cancelar_aunque_no_haya_job() -> None:
    permisos = frozenset({Permission.DOWNLOADS_MANAGE_OWN})
    assert "cancel_own_request" in available_actions(RowAvailability.QUEUED, permissions=permisos)
    assert "cancel_own_request" in available_actions(RowAvailability.MATCHING, permissions=permisos)


# --- `available_actions[]` ---------------------------------------------------


def test_con_served_actions_vacio_ninguna_fila_ofrece_ninguna_accion() -> None:
    for disponibilidad in RowAvailability:
        assert (
            available_actions(
                disponibilidad, permissions=frozenset(), served_actions=frozenset()
            )
            == ()
        )


def test_con_download_servido_not_available_ofrece_download_si_hay_permiso() -> None:
    resultado = available_actions(
        RowAvailability.NOT_AVAILABLE,
        permissions=frozenset({Permission.DOWNLOADS_REQUEST}),
        served_actions=frozenset({"download"}),
    )
    assert resultado == ("download",)


def test_con_download_servido_pero_sin_permiso_no_aparece() -> None:
    resultado = available_actions(
        RowAvailability.NOT_AVAILABLE,
        permissions=frozenset(),
        served_actions=frozenset({"download"}),
    )
    assert resultado == ()


def test_matching_solo_ofrece_cancelar_aunque_todo_este_servido() -> None:
    """`matching` no tiene fila en ADR-0011 §10.6, pero sí tiene job -- en
    fase `requested`/`resolving` -- y ese job es cancelable de verdad
    (`_UNCLAIMED_JOB_STATES`, `acquisition/service.py`). Antes esta fila no
    anunciaba nada y el cliente ofrecía Cancel por su cuenta (D-35): un
    parpadeo entre "aparece" y "desaparece sin que nada cambiara" en el
    estado más frecuente del flujo. El resto de la tabla de `matching` sigue
    vacío a propósito, salvo `add_to_playlist` (M9 S6) y `like` (M10 S7): no dependen del audio.
    """
    todas_las_acciones = frozenset(
        {
            "download",
            "cancel_own_request",
            "reprioritize_own",
            "choose_version",
            "try_again",
            "play",
            "add_to_queue",
            "like",
            "add_to_playlist",
        }
    )
    resultado = available_actions(
        RowAvailability.MATCHING,
        permissions=frozenset(Permission),
        served_actions=todas_las_acciones,
    )
    assert resultado == ("cancel_own_request", "like", "add_to_playlist")


def test_matching_exige_downloads_manage_own_para_cancelar() -> None:
    resultado = available_actions(
        RowAvailability.MATCHING,
        permissions=frozenset(),
        served_actions=frozenset({"cancel_own_request"}),
    )
    assert resultado == ()

    con_permiso = available_actions(
        RowAvailability.MATCHING,
        permissions=frozenset({Permission.DOWNLOADS_MANAGE_OWN}),
        served_actions=frozenset({"cancel_own_request"}),
    )
    assert con_permiso == ("cancel_own_request",)


def test_queued_exige_downloads_manage_own_para_cancelar_y_reordenar() -> None:
    servidas = frozenset({"cancel_own_request", "reprioritize_own"})
    sin_permiso = available_actions(
        RowAvailability.QUEUED,
        permissions=frozenset(),
        served_actions=servidas,
        can_reprioritize_own=True,
    )
    con_permiso = available_actions(
        RowAvailability.QUEUED,
        permissions=frozenset({Permission.DOWNLOADS_MANAGE_OWN}),
        served_actions=servidas,
        can_reprioritize_own=True,
    )
    assert sin_permiso == ()
    assert con_permiso == ("cancel_own_request", "reprioritize_own")


# --- `download_summary` ------------------------------------------------------


def test_una_fila_not_available_solo_suma_en_total() -> None:
    resumen = download_summary([RowAvailability.NOT_AVAILABLE])
    assert resumen["total"] == 1
    assert resumen["available"] == 0
    assert resumen["downloading"] == 0
    assert resumen["queued"] == 0
    assert resumen["needs_pick"] == 0
    assert resumen["failed"] == 0
    assert resumen["cancelled"] == 0


def test_matching_cuenta_en_queued_sin_clave_propia() -> None:
    """m14 §14 Q1: lo que se está identificando cuenta en `queued`."""
    resumen = download_summary([RowAvailability.MATCHING, RowAvailability.MATCHING])
    assert resumen["total"] == 2
    assert resumen["queued"] == 2
    assert "matching" not in resumen
    assert sum(v for k, v in resumen.items() if k not in ("total", "queued")) == 0


def test_el_resumen_conserva_exactamente_las_siete_claves() -> None:
    assert set(download_summary([], cancelled=3)) == {
        "total", "available", "downloading", "queued", "needs_pick", "failed", "cancelled",
    }


def test_cancelled_del_resumen_es_el_que_pasa_quien_compone_la_lista() -> None:
    assert download_summary([RowAvailability.AVAILABLE], cancelled=4)["cancelled"] == 4


def test_resumen_cuenta_cada_estado_con_su_propia_clave() -> None:
    filas = [
        RowAvailability.AVAILABLE,
        RowAvailability.AVAILABLE,
        RowAvailability.DOWNLOADING,
        RowAvailability.QUEUED,
        RowAvailability.NEEDS_PICK,
        RowAvailability.FAILED,
        RowAvailability.NOT_AVAILABLE,
        RowAvailability.MATCHING,
    ]
    resumen = download_summary(filas)
    assert resumen == {
        "total": 8,
        "available": 2,
        "downloading": 1,
        "queued": 2,
        "needs_pick": 1,
        "failed": 1,
        "cancelled": 0,
    }


def test_lista_vacia_da_todo_a_cero() -> None:
    resumen = download_summary([])
    assert resumen == {
        "total": 0,
        "available": 0,
        "downloading": 0,
        "queued": 0,
        "needs_pick": 0,
        "failed": 0,
        "cancelled": 0,
    }


def test_toda_accion_de_la_tabla_tiene_una_decision_de_permiso_explicita() -> None:
    """La guarda que hace que M13 y M14 no puedan colarse sin decidir.

    `_ACTION_REQUIRED_PERMISSION` admite `None` como valor legítimo ("este
    contrato no exige permiso adicional"), y eso es útil pero peligroso: una
    acción **ausente** del mapa también se comporta como `None` en
    `available_actions`, porque `.get()` devuelve `None` para lo que no está.
    Es decir, olvidarse de decidir el permiso de una acción nueva y decidir
    deliberadamente que no lleva permiso son indistinguibles en tiempo de
    ejecución.

    Mientras `SERVED_ACTIONS` estuvo vacío nada de esto se podía explotar --
    ninguna acción se emitía--, pero M13 ya añadió `download` y
    `cancel_own_request` (M14 añadirá las de bulk), y ese es exactamente el
    momento en que un olvido se convierte en un botón sin autorización. Esta
    prueba obliga a que la entrada exista.
    """
    sin_decidir = sorted(
        action
        for actions in track_row._ACTIONS_BY_AVAILABILITY.values()
        for action in actions
        if action not in track_row._ACTION_REQUIRED_PERMISSION
    )

    assert not sin_decidir, (
        "estas acciones de _ACTIONS_BY_AVAILABILITY no tienen entrada en "
        f"_ACTION_REQUIRED_PERMISSION: {', '.join(sin_decidir)}. Sin entrada "
        "la acción no se emite (falla cerrado), así que el síntoma sería un "
        "botón que no aparece nunca en vez de uno sin autorización -- pero "
        "sigue siendo una decisión que nadie tomó."
    )


def test_el_conjunto_servible_no_contiene_acciones_que_la_tabla_no_conozca() -> None:
    """El recíproco: `SERVED_ACTIONS` no puede anunciar algo que la tabla de
    estados no sepa ofrecer en ninguna fila. Sería una acción servible que
    ninguna fila llega a listar, o sea, un endpoint sin puerta de entrada.
    """
    conocidas = {
        action
        for actions in track_row._ACTIONS_BY_AVAILABILITY.values()
        for action in actions
    }

    assert track_row.SERVED_ACTIONS <= conocidas, (
        "SERVED_ACTIONS contiene acciones que ninguna fila puede ofrecer: "
        f"{sorted(track_row.SERVED_ACTIONS - conocidas)}"
    )


def test_produccion_sirve_hoy_download_y_cancelacion_propia() -> None:
    """Ancla el contrato real (el valor por defecto de `SERVED_ACTIONS`), no
    uno hipotético pasado por parámetro como las pruebas anteriores.

    `POST /me/downloads` y `POST /me/downloads/{job_id}/cancel` ya existen
    (M13, `routes/downloads.py`), así que `download` y `cancel_own_request`
    tienen que aparecer de verdad con el permiso adecuado -- sin esto, nada
    detecta que alguien vuelva a vaciar `SERVED_ACTIONS` por accidente, ya
    que las pruebas de arriba pasan `served_actions` explícito y nunca
    ejercitan el valor por defecto.

    `reprioritize_own` sólo sale con `can_reprioritize_own=True` (M15 S7b1) y `try_again` (sin endpoint propio
    hoy -- se pide con `on_failed` del mismo `POST /me/downloads`, deuda
    contra ADR-0011 §92) siguen sin servirse a propósito.
    """
    assert available_actions(
        RowAvailability.NOT_AVAILABLE,
        permissions=frozenset({Permission.DOWNLOADS_REQUEST}),
    ) == ("download",)

    assert available_actions(
        RowAvailability.QUEUED,
        permissions=frozenset({Permission.DOWNLOADS_MANAGE_OWN}),
    ) == ("cancel_own_request",)

    assert available_actions(
        RowAvailability.DOWNLOADING,
        permissions=frozenset({Permission.DOWNLOADS_MANAGE_OWN}),
    ) == ("cancel_own_request",)

    assert available_actions(
        RowAvailability.MATCHING,
        permissions=frozenset({Permission.DOWNLOADS_MANAGE_OWN}),
    ) == ("cancel_own_request",)

    assert available_actions(
        RowAvailability.FAILED, permissions=frozenset(Permission)
    ) == ("like", "add_to_playlist")


def test_el_permiso_de_cada_accion_esta_fijado_uno_a_uno() -> None:
    """La guarda anterior comprobaba que **existe la clave**, nunca el valor.

    La auditoría de M6 lo dijo con un ejemplo concreto: poner `try_again` a
    `None` dejaba toda la batería en verde, porque nada afirmaba cuál era su
    permiso. Comprobar que hay una entrada y comprobar que la entrada es la
    correcta no son lo mismo, y el docstring de la guarda prometía lo segundo.

    Los pares se escriben a mano a propósito: derivarlos del propio mapa sería
    tautológico y no protegería de nada.
    """
    esperado: dict[str, Permission] = {
        "download": Permission.DOWNLOADS_REQUEST,
        "cancel_own_request": Permission.DOWNLOADS_MANAGE_OWN,
        "reprioritize_own": Permission.DOWNLOADS_MANAGE_OWN,
        "try_again": Permission.DOWNLOADS_MANAGE_OWN,
        "choose_version": Permission.DOWNLOADS_MANAGE_OWN,
        "play": Permission.PLAYBACK_USE,
        "add_to_queue": Permission.PLAYBACK_USE,
        "like": Permission.LIBRARY_MANAGE_OWN,
        "add_to_playlist": Permission.PLAYLISTS_MANAGE_OWN,
    }

    assert track_row._ACTION_REQUIRED_PERMISSION == esperado


def test_ninguna_accion_se_emite_sin_decision_de_permiso() -> None:
    """El comportamiento, no solo la tabla.

    Una acción sin entrada en `_ACTION_REQUIRED_PERMISSION` **no se emite**,
    aunque esté servida y el solicitante tenga todos los permisos del catálogo.
    Antes valía lo contrario: una ausencia se comportaba como "no exige
    permiso", así que la acción salía para cualquiera -- y cinco de las nueve
    entradas eran exactamente eso.
    """
    inventada = "accion_que_nadie_ha_decidido"

    assert track_row._is_permitted(inventada, frozenset(Permission)) is False


def test_las_cinco_acciones_que_fallaban_abiertas_ahora_exigen_su_permiso() -> None:
    """Regresión de la dirección del fallo (auditoría de M6, hallazgo C).

    `play`, `add_to_queue`, `like`, `add_to_playlist` y `choose_version`
    valían `None`, así que el día que entraran en `SERVED_ACTIONS` se habrían
    anunciado a cualquier sesión, incluida una a la que se le hubiera retirado
    `playback.use` o `library.manage.own`. Se comprueba con la acción servida
    y el permiso ausente, que es el caso que importaba.
    """
    servidas = frozenset({"play", "add_to_queue", "like", "add_to_playlist"})
    sin_permisos: frozenset[Permission] = frozenset()

    acciones = available_actions(
        RowAvailability.AVAILABLE,
        permissions=sin_permisos,
        served_actions=servidas,
    )

    assert acciones == ()

    con_reproduccion = available_actions(
        RowAvailability.AVAILABLE,
        permissions=frozenset({Permission.PLAYBACK_USE}),
        served_actions=servidas,
    )
    assert set(con_reproduccion) == {"play", "add_to_queue"}, (
        "con playback.use salen las dos de reproducción y ninguna de biblioteca"
    )


@pytest.mark.parametrize("availability", list(RowAvailability))
def test_add_to_playlist_se_anuncia_en_todos_los_estados_con_el_permiso(availability) -> None:
    """M9 S6 (§2.2.4): pertenecer a una playlist no depende del audio."""
    con_permiso = available_actions(
        availability, permissions=frozenset({Permission.PLAYLISTS_MANAGE_OWN})
    )
    assert "add_to_playlist" in con_permiso


@pytest.mark.parametrize("availability", list(RowAvailability))
def test_add_to_playlist_no_se_anuncia_sin_el_permiso(availability) -> None:
    sin_permiso = available_actions(
        availability, permissions=frozenset(Permission) - {Permission.PLAYLISTS_MANAGE_OWN}
    )
    assert "add_to_playlist" not in sin_permiso


def test_una_fila_externa_nunca_anuncia_add_to_playlist() -> None:
    """D-178: el cuerpo externo no pasa por `available_actions` ni lleva la clave."""
    from melora.interfaces.http.routes.external_pages import _external_track_body

    class _Externa:
        video_id = "abc"
        title = "t"
        artists = ("a",)
        album_title = None
        duration_ms = 1
        explicit = False

    cuerpo = _external_track_body(_Externa(), RowAvailability.NOT_AVAILABLE)  # type: ignore[arg-type]
    assert "available_actions" not in cuerpo
    assert "add_to_playlist" not in str(cuerpo)


@pytest.mark.parametrize("availability", list(RowAvailability))
def test_like_se_anuncia_en_todos_los_estados_con_el_permiso(availability) -> None:
    """M10 S7 (§2.2.5): dar like no depende del audio; una sola acción para los dos sentidos."""
    con_permiso = available_actions(
        availability, permissions=frozenset({Permission.LIBRARY_MANAGE_OWN})
    )
    assert "like" in con_permiso
    assert "unlike" not in con_permiso


@pytest.mark.parametrize("availability", list(RowAvailability))
def test_like_no_se_anuncia_sin_el_permiso(availability) -> None:
    sin_permiso = available_actions(
        availability, permissions=frozenset(Permission) - {Permission.LIBRARY_MANAGE_OWN}
    )
    assert "like" not in sin_permiso


def test_like_esta_en_los_siete_estados_de_la_tabla_y_en_lo_servido() -> None:
    assert "like" in track_row.SERVED_ACTIONS
    assert len(RowAvailability) == 7
    for availability in RowAvailability:
        assert "like" in track_row._ACTIONS_BY_AVAILABILITY[availability]


def test_una_fila_externa_nunca_anuncia_like() -> None:
    """D-178: el cuerpo externo no pasa por `available_actions` ni lleva la clave."""
    from melora.interfaces.http.routes.external_pages import _external_track_body

    class _Externa:
        video_id = "abc"
        title = "t"
        artists = ("a",)
        album_title = None
        duration_ms = 1
        explicit = False

    cuerpo = _external_track_body(_Externa(), RowAvailability.NOT_AVAILABLE)  # type: ignore[arg-type]
    assert "available_actions" not in cuerpo
    assert "like" not in str(cuerpo)
