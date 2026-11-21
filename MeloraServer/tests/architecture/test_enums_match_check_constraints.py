"""AT-11: cada enum del dominio cabe en el `CHECK` que lo guarda.

Nace de un defecto real de M11, encontrado **al empezar M12** y no por ninguno
de sus tres gates. La revisión (CR-3) añadió la etapa C -- el estante de vídeos
-- y con ella `Stage.VIDEO_SEARCH`. La migración `0011` ya estaba escrita, y su
`_STAGES` seguía siendo `("search", "album_rescue")`.

Resultado: **cualquier expediente con un candidato del estante de vídeos falla
al guardarse**, con una violación de `CHECK`, y como `store.save` va a propósito
en la misma transacción que la operación que lo motivó, se cae la operación
entera. No había datos mal porque nada en producción llamaba todavía a
`resolve()`; habría estallado en cuanto M12 lo conectara.

**Por qué ninguna prueba lo vio.** La del resolvedor afirma
`resultado.chosen.stage is Stage.VIDEO_SEARCH` y es correcta -- pero corre sin
base de datos. Las de integración sí escriben, y ninguna fabricaba un candidato
de esa etapa. Entre las dos quedaba justo este hueco: el valor existía en Python
y no existía en el esquema, y nadie comparaba las dos listas.

**Por qué una prueba de arquitectura y no una de integración.** Una de
integración cerraría el caso de `video_search` y dejaría abierto el siguiente,
que llega ya: M12 añade `dismissed` y `expired` a los estados y va a tocar
`request_kind`. Lo que no puede volver a pasar es que las dos listas se separen
**en silencio**. Así que se comparan directamente, y añadir un miembro a un enum
sin tocar su migración es un fallo de esta prueba, no un fallo en producción tres
milestones después.

Se lee el fuente con `ast` y no se importa la migración, por el mismo motivo que
AT-1..AT-3 y AT-10 (`_source_tree.py`): las migraciones ejecutan
`load_settings()` al importarse.

**Lo que esto no cubre, y por qué no.** `audit_event` también tiene `CHECK` sobre
`outcome`, `actor_kind` y los dos roles, y la migración `0007` los escribe como
literales **dentro de cadenas SQL** (`"outcome IN ('succeeded', …)"`), no como
tuplas de Python, así que `ast.literal_eval` no los alcanza. Cubrirlos exigiría
parsear el fragmento de SQL, y no se hace: los tres son conjuntos congelados por
ADR-0006 -- tres salidas, dos clases de actor, tres roles -- mientras que los de
aquí crecen con el algoritmo, que es de donde vino el defecto. Si alguno de
aquéllos llega a crecer, ése es el momento de escribir el parser, no antes.

`audit_event.action` no necesita nada: **no tiene `CHECK`**, es texto libre a
propósito para que el catálogo de acciones pueda crecer sin migración.
"""

from __future__ import annotations

import ast

import pytest

from melora.acquisition.models import (
    BrakeReason,
    BulkDeferredReason,
    BulkFailureClass,
    BulkItemState,
    BulkSourceKind,
    BulkState,
    FailureClass,
    JobPhase,
    JobState,
    RequesterOrigin,
    RequesterState,
    SchedulerOutcome,
)
from melora.media.artwork_models import ArtworkKind, ArtworkPersistence, ArtworkState
from melora.identity.lastfm_models import LastFmLinkStatus, LastFmPendingOutcome
from melora.library.models import PlaylistImportFailure, PlaylistImportState
from melora.playback.models import ListenContextKind
from melora.personalization.mix_models import MixKind, MixOrigin, MixSeedKind, RadioEntryKind
from melora.matching.models import (
    Band,
    DiscardReason,
    RequestKind,
    ResolutionState,
    Stage,
)
from tests.architecture._source_tree import SRC_ROOT, parse

MIGRATIONS_ROOT = SRC_ROOT / "migrations" / "versions"

#: Cada enum del dominio con la tupla de la migración que fija su `CHECK`.
#:
#: El sentido de la comparación **no** es la igualdad, y la diferencia importa:
#: el esquema puede admitir valores que Python todavía no produce -- `0011` ya
#: dejó `resolved_manual`, `dismissed` y `expired` preparados para M12 --, pero
#: Python **no** puede producir ninguno que el esquema rechace. Exigir igualdad
#: prohibiría preparar el esquema por adelantado, que es justo lo que hay que
#: poder hacer en una migración.
_PINNED = (
    (ResolutionState, "_STATES"),
    (Stage, "_STAGES"),
    (Band, "_BANDS"),
    (DiscardReason, "_DISCARD_REASONS"),
    (RequestKind, "_REQUEST_KINDS"),
    # M13. Los cinco de la adquisición, y aquí la prueba vale doble: la máquina
    # de estados de ADR-0005 §2 tiene diez estados y el `CHECK` de `0016` los
    # escribe a mano, así que la ocasión de que las dos listas se separen es la
    # misma que produjo el defecto de `video_search`.
    (JobState, "_JOB_STATES"),
    (JobPhase, "_JOB_PHASES"),
    (RequesterOrigin, "_REQUESTER_ORIGINS"),
    (RequesterState, "_REQUESTER_STATES"),
    (FailureClass, "_FAILURE_CLASSES"),
    # M8 S2. Los contextos de una escucha (`0023`, `0025`, `0028`).
    (ListenContextKind, "_LISTEN_CONTEXT_KINDS"),
    # M14 S2. Descargas masivas (`0032`).
    (BulkSourceKind, "_BULK_SOURCE_KINDS"),
    (BulkState, "_BULK_STATES"),
    (BulkItemState, "_BULK_ITEM_STATES"),
    (BulkDeferredReason, "_BULK_DEFERRED_REASONS"),
    (BulkFailureClass, "_BULK_FAILURE_CLASSES"),
    # M15 S1. El planificador de descargas (`0035`).
    (BrakeReason, "_BRAKE_REASONS"),
    (SchedulerOutcome, "_SCHEDULER_OUTCOMES"),
    # M27 S2. Carátulas (`0039`).
    (ArtworkKind, "_ARTWORK_KINDS"),
    (ArtworkPersistence, "_ARTWORK_PERSISTENCE"),
    (ArtworkState, "_ARTWORK_STATES"),
    # M20 S1. Importar de Spotify (`0042`).
    (PlaylistImportState, "_PLAYLIST_IMPORT_STATES"),
    (PlaylistImportFailure, "_PLAYLIST_IMPORT_FAILURES"),
    # M21 S3. Vincular Last.fm (`0044`).
    (LastFmLinkStatus, "_LASTFM_LINK_STATUSES"),
    (LastFmPendingOutcome, "_LASTFM_PENDING_OUTCOMES"),
    # M23c S1. Mixes de artista, género y radio (`0051`).
    (MixKind, "_MIX_KINDS"),
    (MixSeedKind, "_MIX_SEED_KINDS"),
    (MixOrigin, "_MIX_ORIGINS"),
    (RadioEntryKind, "_RADIO_ENTRY_KINDS"),
)


def _literal_tuple(name: str) -> tuple[str, ...]:
    """El valor vigente de esa tupla: el de la migración **más reciente** que la
    define.

    No se nombra la migración a propósito. La primera versión de esta prueba
    ataba cada enum a un archivo concreto, y eso es un mantenimiento esperando a
    fallar: `0013` tuvo que reemplazar el constraint de `0011`, y la siguiente
    vez que un `CHECK` cambie habría que acordarse de venir aquí -- justo el
    tipo de «acordarse» que este proyecto ya ha demostrado que no funciona.

    «Más reciente» es el orden del nombre del archivo, que es la convención de
    numeración del proyecto (`0011_`, `0012_`, `0013_`) y coincide con la cadena
    de revisiones de Alembic. Si eso dejara de ser cierto habría que leer
    `down_revision`; se deja dicho aquí en vez de implementarlo porque hoy
    añadiría un grafo que nada necesita.
    """
    encontrado: tuple[str, ...] | None = None
    for path in sorted(MIGRATIONS_ROOT.glob("[0-9]*.py")):
        for node in parse(path).body:
            if not isinstance(node, ast.Assign):
                continue
            if name not in [t.id for t in node.targets if isinstance(t, ast.Name)]:
                continue
            value = ast.literal_eval(node.value)
            assert isinstance(value, tuple), f"{path.name}: {name} no es una tupla"
            encontrado = value
    if encontrado is None:
        raise AssertionError(f"ninguna migración define {name}")
    return encontrado


@pytest.mark.parametrize(
    ("enum_type", "tuple_name"),
    _PINNED,
    ids=[enum_type.__name__ for enum_type, _ in _PINNED],
)
def test_ningun_valor_del_dominio_lo_rechaza_el_esquema(
    enum_type: type, tuple_name: str
) -> None:
    permitidos = set(_literal_tuple(tuple_name))
    producidos = {member.value for member in enum_type}

    rechazados = sorted(producidos - permitidos)

    assert not rechazados, (
        f"{enum_type.__name__} produce valores que el CHECK vigente rechaza: "
        f"{rechazados}. Cualquier fila con uno de ellos falla al escribirse, y "
        f"como el expediente se guarda en la misma transacción que la operación "
        f"que lo motivó, se cae la operación entera. Añade una migración que "
        f"los incluya en {tuple_name}."
    )


def test_la_prueba_encuentra_la_tupla_y_no_pasa_por_vacuidad() -> None:
    """Control: si la tupla no se encontrara, el conjunto saldría vacío y la
    comparación de arriba pasaría con cualquier cosa.

    Es el patrón que ya ha dejado ciegas doce comprobaciones en este proyecto
    -- una aserción que se cumple porque no hay nada que comparar --, así que se
    afirma que el lado del esquema **tiene contenido** y que un nombre que no
    existe es un error y no un silencio.
    """
    for _, tuple_name in _PINNED:
        assert _literal_tuple(tuple_name), f"{tuple_name} vacía"

    with pytest.raises(AssertionError, match="ninguna migración define"):
        _literal_tuple("_ESTA_TUPLA_NO_EXISTE")

    # Y que de verdad lee la última: `_STAGES` está definida en `0011` y en
    # `0013`, y la vigente es la de `0013`. Sin esto, un `break` mal puesto
    # devolvería la de `0011` y la prueba volvería a aprobar el defecto que la
    # hizo nacer.
    assert "video_search" in _literal_tuple("_STAGES")


def test_listen_context_kinds_es_tupla_literal_con_los_ocho_contextos() -> None:
    """M10 v2 S7a: `0031` añade `external_album` (D-215).

    M10 S12: `0028` redefine el CHECK de `listen.context_kind` con `liked_songs`
    (m10-saves §2.3); `0025` había añadido `playlist`.

    `_literal_tuple` lee la última migración que define el nombre; el enum del
    dominio se ata a ella con `_PINNED`. Esta prueba fija además el valor exacto
    de la especificación (m9-playlists §2.3).
    """
    assert _literal_tuple("_LISTEN_CONTEXT_KINDS") == (
        "album",
        "artist",
        "search",
        "genre",
        "playlist",
        "liked_songs",
        "external_album",
        "other",
    )


def test_tuplas_de_mixes_son_literales_con_los_valores_de_m23c() -> None:
    """M23c S1 (`0051`, m23c-mixes §2.1): `_MIX_KINDS` se redefine con los seis tipos."""
    assert _literal_tuple("_MIX_KINDS") == (
        "daily",
        "discovery",
        "deep_cuts",
        "artist",
        "genre",
        "radio",
    )
    assert _literal_tuple("_MIX_SEED_KINDS") == ("artist", "tag")
    assert _literal_tuple("_MIX_ORIGINS") == ("system", "on_demand")
    assert _literal_tuple("_RADIO_ENTRY_KINDS") == ("track", "album", "artist")


def test_estados_de_restore_reconciliation_son_tupla_literal_atada_al_check() -> None:
    """M25 P4-0 (`0077`, ADR-0004 §8.3): los cuatro estados de la reconciliacion.

    Todavia no hay enum de dominio (llega con la logica de reconciliacion): hasta
    entonces se fija el valor exacto y se exige que el `CHECK` se construya con esa
    tupla y no con una lista escrita aparte.
    """
    assert _literal_tuple("_RESTORE_RECONCILIATION_STATES") == (
        "idle",
        "pending",
        "running",
        "failed",
    )
    fuente = (MIGRATIONS_ROOT / "0077_restore_reconciliation.py").read_text(encoding="utf-8")
    assert '_in_list("state", _RESTORE_RECONCILIATION_STATES)' in fuente


def test_tuplas_de_descarga_masiva_son_literales_con_los_valores_de_m14() -> None:
    """M14 S1 (`0032`, m14-download-all §2 y §13.1).

    Todavía no hay enums de dominio (los trae el store, S2): hasta entonces esta
    prueba fija los valores exactos, y S2 los añade a `_PINNED`. Los nombres son
    distintos de `_FAILURE_CLASSES` (`0016`) a propósito: `_literal_tuple` toma la
    definición más reciente de cada nombre.
    """
    assert _literal_tuple("_BULK_STATES") == ("active", "finished", "cancelled")
    assert _literal_tuple("_BULK_ITEM_STATES") == (
        "deferred",
        "active",
        "needs_pick",
        "failed",
        "fulfilled",
        "cancelled",
    )
    assert _literal_tuple("_BULK_DEFERRED_REASONS") == (
        "quota",
        "identity",
        "materialization",
        "daily_cap",
    )
    assert _literal_tuple("_BULK_FAILURE_CLASSES") == (
        "previous_failure",
        "no_match",
        "pick_dismissed",
        "materialization_rejected",
        "provider_exhausted",
        "permission_revoked",
    )
    assert "external_album" in _literal_tuple("_BULK_SOURCE_KINDS")
    assert "liked" in _literal_tuple("_BULK_SOURCE_KINDS")
