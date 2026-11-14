"""Guardar y leer el expediente de una resolución (migración `0011`).

Lo que se persiste no es «el resultado»: es **el razonamiento**. Invariante 4
del contrato (§14): *toda decisión automática debe ser reproducible a partir del
desglose guardado*. Por eso se escriben también los candidatos descartados con
su motivo -- §13.3.3 y §5.2 --, y el objetivo tal y como se buscó, aunque sea
redundante con el catálogo: los datos del catálogo pueden cambiar, y entonces la
decisión dejaría de poder explicarse.

El módulo recibe una conexión y no la abre: así escribir el expediente puede ir
en la misma transacción que la operación que lo motivó, que es lo que evita un
expediente huérfano o una acción sin rastro.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import CursorResult, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from melora.matching.models import (
    DiscardedCandidate,
    DiscardReason,
    MatchTarget,
    RequestKind,
    Resolution,
    ResolutionState,
    ScoredCandidate,
)
from melora.platform.errors import MeloraError
from melora.platform.live_track import lock_live_track_id

#: El índice único de `0020`: un `video_id` pertenece a una sola pista.
_VIDEO_UNIQUE_INDEX = "ux_track_recording_video"

_TAKEN_REASON = DiscardReason.TAKEN_BY_OTHER_TRACK.value


class VideoIdTakenByOtherTrackError(MeloraError):
    """Ese `video_id` ya es de otra pista (ADR-0020 §4.1.1).

    Tras este error la transacción de quien llama **está abortada** en
    PostgreSQL: cada llamador decide cómo salir. No lleva la pista que lo tiene
    porque el error de la base no la trae y leerla costaría otra consulta.
    """

    def __init__(self, video_id: str) -> None:
        super().__init__(f"El video_id {video_id} ya es de otra pista.")
        self.video_id = video_id


def violated_constraint(exc: IntegrityError) -> str | None:
    """El nombre de la restricción que rechazó la escritura, si lo hay.

    El error estructurado lo trae asyncpg, y `exc.orig` es el envoltorio DBAPI
    que el dialecto pone encima: el de verdad está en su `__cause__`. Se busca
    ahí y no en el texto del mensaje porque `constraint_name` es un campo del
    protocolo de PostgreSQL y el mensaje es prosa traducible.
    """
    original = getattr(exc, "orig", None)
    asyncpg_error = getattr(original, "__cause__", None) or original
    return getattr(asyncpg_error, "constraint_name", None)

_INSERT_RESOLUTION = text(
    "INSERT INTO match_resolution "
    "(id, track_id, target_title, target_artists, target_album, "
    " target_duration_s, target_explicit, source_reference, request_kind, "
    " requested_by_user_id, state, resolved_by_stage, failure_kind) "
    "VALUES (:id, :track_id, :title, :artists, :album, :duration_s, :explicit, "
    " :source_reference, :request_kind, :requested_by_user_id, "
    " :state, :stage, :failure_kind)"
)

_INSERT_CANDIDATE = text(
    "INSERT INTO match_candidate "
    "(id, resolution_id, video_id, title, artists, album_title, duration_s, "
    " explicit, video_type, score, breakdown, band, stage, degradations, "
    " discard_reason, discard_detail, rank) "
    "VALUES (:id, :resolution_id, :video_id, :title, :artists, :album_title, "
    " :duration_s, :explicit, :video_type, :score, :breakdown, :band, :stage, "
    " :degradations, :discard_reason, :discard_detail, :rank)"
)


async def save(
    connection: AsyncConnection,
    target: MatchTarget,
    resolution: Resolution,
    *,
    request_kind: RequestKind = RequestKind.USER_PLAY,
    requested_by_user_id: uuid.UUID | None = None,
    source_reference: str | None = None,
    track_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Escribe el expediente completo y devuelve su id.

    Se guarda **siempre**, también cuando no hubo candidatos o cuando el
    proveedor falló. Un expediente de un fallo es lo que permite distinguir
    «nadie lo ha intentado» de «se intentó y YouTube Music no contestó», y esa
    distinción es la que hace que un reintento sea una decisión y no una
    casualidad.
    """
    resolution_id = uuid.uuid4()
    await connection.execute(
        _INSERT_RESOLUTION,
        {
            "id": resolution_id,
            "title": target.title,
            "artists": _json(list(target.artists)),
            "album": target.album,
            "duration_s": target.duration_s,
            "explicit": target.explicit,
            "source_reference": source_reference,
            "track_id": track_id,
            "request_kind": request_kind.value,
            "requested_by_user_id": requested_by_user_id,
            "state": resolution.state.value,
            "stage": (
                resolution.resolved_by_stage.value
                if resolution.resolved_by_stage is not None
                else None
            ),
            "failure_kind": resolution.failure_kind,
        },
    )

    await record_candidates(connection, resolution_id, resolution)
    return resolution_id


async def record_candidates(
    connection: AsyncConnection, resolution_id: uuid.UUID, resolution: Resolution
) -> None:
    """Escribe las filas `match_candidate` de un expediente ya insertado.

    Separado de `save` para el runner de importaciones (M20), cuyo expediente nace
    `queued` con la fila y recibe sus candidatos cuando el resolvedor lo procesa.
    """
    # El elegido va primero, pero desde M7 S3 su `rank` es su posición en
    # `ranked` y **no** es 0 si hay ocupados por encima: al elegido lo
    # identifica `match_resolution.chosen_video_id` (migración `0015`), no el
    # `rank`.
    ordered: list[ScoredCandidate] = []
    if resolution.chosen is not None:
        ordered.append(resolution.chosen)
    ordered.extend(resolution.alternatives)

    seen: set[str] = set()
    for index, scored in enumerate(ordered):
        if scored.candidate.video_id in seen:
            continue
        seen.add(scored.candidate.video_id)
        # El `rank` real es la posicion en `ranked`, ocupados intercalados; el
        # indice solo cubre un `ScoredCandidate` construido a mano.
        rank = scored.rank if scored.rank is not None else index
        await connection.execute(
            _INSERT_CANDIDATE, _scored_params(resolution_id, scored, rank)
        )

    for discarded in resolution.discarded:
        if discarded.candidate.video_id in seen:
            # Un mismo vídeo puede llegar por dos etapas y pasar en una y caer
            # en otra. Se queda la versión puntuada: el índice único es por
            # (expediente, vídeo), y lo informativo es que **sí** sirvió.
            continue
        seen.add(discarded.candidate.video_id)
        # Solo los ocupados tienen `rank`: su posicion real en `ranked`.
        rank = discarded.scored.rank if discarded.scored is not None else None
        await connection.execute(
            _INSERT_CANDIDATE, _discarded_params(resolution_id, discarded, rank)
        )


def _scored_params(
    resolution_id: uuid.UUID, scored: ScoredCandidate, rank: int
) -> dict[str, object]:
    candidate = scored.candidate
    return {
        "id": uuid.uuid4(),
        "resolution_id": resolution_id,
        "video_id": candidate.video_id,
        "title": candidate.title,
        "artists": _json([artist.name for artist in candidate.artists]),
        "album_title": candidate.album_title,
        "duration_s": candidate.duration_s,
        "explicit": candidate.explicit,
        "video_type": candidate.video_type,
        "score": scored.score,
        "breakdown": _json(scored.breakdown.as_dict()),
        "band": scored.band.value,
        "stage": scored.stage.value,
        "degradations": _json(list(scored.degradations)),
        "discard_reason": None,
        "discard_detail": None,
        "rank": rank,
    }


def _discarded_params(
    resolution_id: uuid.UUID, discarded: DiscardedCandidate, rank: int | None
) -> dict[str, object]:
    candidate = discarded.candidate
    scored = discarded.scored
    return {
        "id": uuid.uuid4(),
        "resolution_id": resolution_id,
        "video_id": candidate.video_id or f"sin-video-{uuid.uuid4().hex[:8]}",
        "title": candidate.title,
        "artists": _json([artist.name for artist in candidate.artists]),
        "album_title": candidate.album_title,
        "duration_s": candidate.duration_s,
        "explicit": candidate.explicit,
        "video_type": candidate.video_type,
        "score": scored.score if scored else None,
        "breakdown": _json(scored.breakdown.as_dict()) if scored else None,
        "band": scored.band.value if scored else None,
        "stage": discarded.stage.value,
        "degradations": _json(list(scored.degradations)) if scored else None,
        "discard_reason": discarded.reason.value,
        "discard_detail": discarded.detail,
        "rank": rank,
    }


def _json(value: object) -> str:
    """JSON para una columna `jsonb`.

    Se serializa aquí y no se deja al driver porque `asyncpg` manda un `str` a
    `jsonb` sin convertir, y pasarle una lista de Python acabaría en un error de
    tipo en tiempo de ejecución, no al escribir el código.
    """
    return json.dumps(value, ensure_ascii=False)


async def record_confirmed_match(
    connection: AsyncConnection,
    *,
    track_id: uuid.UUID,
    video_id: str,
    confidence: str,
    resolution_id: uuid.UUID | None = None,
) -> bool:
    """Afirma que esta pista canónica **es** esta grabación (D-84).

    Separado de `save` a propósito: guardar un expediente es registrar lo que se
    pensó; escribir aquí es afirmar una identidad en la pool **global**. Que
    sean dos llamadas distintas obliga a que la segunda sea una decisión y no
    un efecto secundario de la primera.

    `ON CONFLICT` actualiza en vez de insertar otra fila: el índice único deja
    una grabación por pista, y una segunda fila dejaría la identidad ambigua.

    **Y la actualización es condicional** (hallazgo F1 de la auditoría de M12).
    Antes no lo era, y como 28 de cada 30 pistas se resuelven solas, casi nunca
    queda un expediente pendiente que corte el camino: cada nuevo
    `POST /resolution` volvía a resolver y sobreescribía la identidad. Un
    `matched_manual` que una persona había revisado quedaba degradado a
    `matched_auto` apuntando a lo que YouTube Music devolviera ese día, y
    cualquier usuario deshacía la revisión de otro sin querer y sin dejar
    rastro.

    La precedencia la aplica `confidence_rank` (migración `0015`), que vive en
    la base: `asserted` > `matched_manual` > `matched_auto`. Así no depende de
    que quien escriba se acuerde, que es justo lo que falló.

    Devuelve si la afirmación **quedó en pie**. Quien llama lo necesita: una
    escritura rechazada por precedencia no es un error -- es que ya había algo
    mejor -- pero sí es algo distinto de haber afirmado una identidad, y la
    auditoría no debe decir que se afirmó algo que no se afirmó.

    Lanza `VideoIdTakenByOtherTrackError` si el `video_id` ya es de otra pista
    (y solo por ese índice; cualquier otra violación sale tal cual). No abre
    ningún savepoint: la transacción de quien llama queda abortada.
    """
    try:
        result = await connection.execute(
            text(
                "INSERT INTO track_recording "
                "(id, track_id, video_id, confidence, resolution_id) "
                "VALUES (:id, :track_id, :video_id, :confidence, :resolution_id) "
                "ON CONFLICT (track_id) DO UPDATE SET "
                "  video_id = EXCLUDED.video_id, "
                "  confidence = EXCLUDED.confidence, "
                "  resolution_id = EXCLUDED.resolution_id, "
                "  last_verified_at = now() "
                "WHERE confidence_rank(EXCLUDED.confidence) "
                "      >= confidence_rank(track_recording.confidence) "
                "RETURNING id"
            ),
            {
                "id": uuid.uuid4(),
                "track_id": track_id,
                "video_id": video_id,
                "confidence": confidence,
                "resolution_id": resolution_id,
            },
        )
    except IntegrityError as exc:
        if violated_constraint(exc) != _VIDEO_UNIQUE_INDEX:
            raise
        raise VideoIdTakenByOtherTrackError(video_id) from exc
    return result.scalar_one_or_none() is not None


async def read_state(
    connection: AsyncConnection,
    resolution_id: uuid.UUID,
    *,
    requested_by_user_id: uuid.UUID | None,
) -> str | None:
    """El estado de un expediente **de un usuario**, o `None`.

    `requested_by_user_id` es obligatorio y sin valor por defecto a propósito
    (hallazgo M11-7). La versión anterior no lo pedía, y eso la convertía en un
    primitivo de IDOR listo para usar: en cuanto M12 exponga un
    `GET /resolutions/{id}`, el aislamiento de D-34 dependería de que quien
    escriba la ruta se acuerde de añadir el filtro. Pedirlo en la firma hace que
    olvidarlo sea un error de tipos y no un descuido.

    `None` significa «sin dueño» -- una importación de sistema, una
    reconciliación --, y entonces solo se encuentran los expedientes sin
    solicitante. No es un comodín: un `None` no abre los de otros.
    """
    return await connection.scalar(
        text(
            "SELECT state FROM match_resolution "
            "WHERE id = :id AND requested_by_user_id IS NOT DISTINCT FROM :user_id"
        ),
        {"id": resolution_id, "user_id": requested_by_user_id},
    )


_SELECT_CONFIRMED_IDENTITY_SQL = text(
    "SELECT video_id, confidence FROM track_recording WHERE track_id = :track_id"
)


async def confirmed_identity_of(
    connection: AsyncConnection, track_id: uuid.UUID
) -> tuple[str, str] | None:
    """`(video_id, confidence)` si esta pista ya tiene identidad, o `None`.

    Sin filtro por usuario, y es correcto: `track_recording` es la pool
    **compartida** (D-03), no estado privado. Lo privado es quién pidió qué, y
    eso vive en el expediente.

    Existe por el hallazgo F1: volver a resolver una pista ya identificada
    costaba seis llamadas al proveedor para llegar al mismo sitio, y en el peor
    caso cambiaba la identidad. Preguntar primero es más barato **y** más
    seguro.
    """
    row = (
        await connection.execute(_SELECT_CONFIRMED_IDENTITY_SQL, {"track_id": track_id})
    ).one_or_none()
    return (row[0], row[1]) if row is not None else None


def is_pending(state: str) -> bool:
    """Si el expediente sigue esperando a que alguien elija.

    Función con nombre en vez de una comparación suelta porque M12 añadirá
    estados (`expired`, `dismissed`) y la pregunta «¿sigue pendiente?» tiene que
    tener **una** respuesta, no una por sitio donde se compare.
    """
    return state == ResolutionState.NEEDS_CHOICE.value

#: El expediente entero, para la pantalla de M12. Los candidatos aparte, porque
#: una sola consulta con `JOIN` repetiría la cabecera por cada fila.
_SELECT_RESOLUTION_SQL = text(
    "SELECT id, track_id, target_title, target_artists, target_album, "
    "       target_duration_s, target_explicit, request_kind, state, "
    "       resolved_by_stage, failure_kind, created_at, updated_at "
    "FROM match_resolution "
    "WHERE id = :id AND requested_by_user_id IS NOT DISTINCT FROM :user_id"
)

#: Los candidatos en el orden en que se decidió: primero los que sobrevivieron
#: por `rank`, después los descartados. `rank` es `NULL` en los seis motivos de
#: filtro y está presente con `taken_by_other_track` (que conserva su
#: puntuación): `NULLS LAST` manda al final solo a los primeros.
_SELECT_CANDIDATES_SQL = text(
    "SELECT video_id, title, artists, album_title, duration_s, explicit, "
    "       video_type, score, breakdown, band, stage, degradations, "
    "       discard_reason, discard_detail, rank "
    "FROM match_candidate WHERE resolution_id = :id "
    "ORDER BY rank NULLS LAST, video_id"
)

#: El expediente pendiente de una pista para un usuario, si lo hay.
#:
#: Existe para que pulsar descargar dos veces no abra dos preguntas idénticas ni
#: cueste seis llamadas más a YouTube Music. El índice único parcial de la
#: migración `0014` es el que lo garantiza de verdad -- dos peticiones
#: simultáneas pasarían cualquier comprobación previa en Python --, y esto es la
#: consulta que evita llegar hasta ahí en el caso normal.
_SELECT_PENDING_FOR_TRACK_SQL = text(
    "SELECT id FROM match_resolution "
    "WHERE track_id = :track_id "
    "  AND requested_by_user_id IS NOT DISTINCT FROM :user_id "
    "  AND state = :pending"
)


async def find_pending_for_track(
    connection: AsyncConnection,
    *,
    track_id: uuid.UUID,
    requested_by_user_id: uuid.UUID | None,
) -> uuid.UUID | None:
    """El expediente que esta pista ya tiene abierto para este usuario, o `None`."""
    return await connection.scalar(
        _SELECT_PENDING_FOR_TRACK_SQL,
        {
            "track_id": track_id,
            "user_id": requested_by_user_id,
            "pending": ResolutionState.NEEDS_CHOICE.value,
        },
    )


#: Los `video_id` que son de **otra** pista (ADR-0020 §4.1.3). Global y no por
#: candidato porque los candidatos no se conocen antes de llamar al proveedor.
_SELECT_OCCUPIED_SQL = text(
    "SELECT video_id FROM track_recording WHERE track_id <> :track_id"
)

_SELECT_OCCUPIED_AMONG_SQL = text(
    "SELECT video_id FROM track_recording "
    "WHERE track_id <> :track_id AND video_id = ANY(:ids)"
)

_SELECT_CANDIDATE_ELIGIBILITY_SQL = text(
    "SELECT video_id, discard_reason FROM match_candidate WHERE resolution_id = :id"
)

#: Guardado por `state`, no solo por `id`: si otra petición lo resolvió entre la
#: lectura y esta escritura, no hay nada que caducar. Es el mismo razonamiento
#: que `_UPDATE_STATE_SQL` en el servicio. Es sobre `match_resolution`; nunca se
#: escribe en `match_candidate`.
_EXPIRE_PENDING_SQL = text(
    "UPDATE match_resolution SET state = :expired, updated_at = now() "
    "WHERE id = :id AND state = :pending"
)


async def occupied_video_ids(
    connection: AsyncConnection,
    *,
    track_id: uuid.UUID,
    among: frozenset[str] | None = None,
) -> frozenset[str]:
    """Los `video_id` con `track_recording` de otra pista que `track_id`.

    Sin `among` lee todos (`request`, que aún no conoce los candidatos). Con
    `among` solo mira esos: leer, elegir y caducar solo necesitan saber de los
    `video_id` del expediente, no de toda la tabla.
    """
    if among is None:
        rows = await connection.execute(_SELECT_OCCUPIED_SQL, {"track_id": track_id})
    else:
        rows = await connection.execute(
            _SELECT_OCCUPIED_AMONG_SQL, {"track_id": track_id, "ids": sorted(among)}
        )
    return frozenset(row[0] for row in rows)


async def has_eligible_candidate(
    connection: AsyncConnection,
    resolution_id: uuid.UUID,
    *,
    track_id: uuid.UUID,
    occupied: frozenset[str] | None = None,
) -> bool:
    """Si al expediente le queda algún candidato que se pueda elegir.

    Elegible: no está ocupado ahora **y** no quedó descartado como
    `taken_by_other_track` cuando se guardó. Los descartados por otros motivos
    (palabra negativa...) siguen siendo elegibles a mano (§5.2) mientras su
    vídeo siga libre. Con `occupied` (la lectura global de `request`) se usa tal
    cual; sin él se lee solo para los vídeos del expediente.
    """
    rows = (
        await connection.execute(
            _SELECT_CANDIDATE_ELIGIBILITY_SQL, {"id": resolution_id}
        )
    ).all()
    if occupied is None:
        occupied = await occupied_video_ids(
            connection,
            track_id=track_id,
            among=frozenset(video_id for video_id, _ in rows),
        )
    return any(
        video_id not in occupied and discard_reason != _TAKEN_REASON
        for video_id, discard_reason in rows
    )


def mark_occupied_at_read(
    dossier: dict[str, object], occupied: frozenset[str]
) -> dict[str, object]:
    """Copia del expediente con los ocupados al leer marcados como descartados.

    ADR-0020 §4.1.4. **Toda** fila cuyo `video_id` es ahora de otra pista sale
    con `taken_by_other_track`, tenga o no un motivo de filtro guardado
    (revisión (e)): si se dejara el de filtro, una descartada por palabra
    negativa -- elegible a mano -- se seguiría ofreciendo y cada toque daría
    409. Solo se marca la copia: la fila de `match_candidate` sigue diciendo la
    verdad sobre el momento de la decisión y aquí no se escribe nada.

    Una fila sin motivo conserva `score`, `breakdown` y `band`. Una que traía un
    motivo de filtro no tenía puntuación y **no se inventa**; su
    `discard_detail` deja de salir porque describía otro motivo. Una que ya era
    `taken_by_other_track` no se toca.
    """
    candidates = dossier["candidates"]
    assert isinstance(candidates, list)
    projected = [_project_row(row, occupied) for row in candidates]
    return {**dossier, "candidates": projected}


def _project_row(row: dict[str, object], occupied: frozenset[str]) -> dict[str, object]:
    if row["video_id"] not in occupied or row.get("discard_reason") == _TAKEN_REASON:
        return row
    projected = {**row, "discard_reason": _TAKEN_REASON}
    if row.get("discard_reason") is not None:
        projected["discard_detail"] = None
    return projected


async def expire_pending(connection: AsyncConnection, resolution_id: uuid.UUID) -> bool:
    """Pasa a `expired` un expediente que sigue pendiente. `False` si ya no lo era."""
    result = await connection.execute(
        _EXPIRE_PENDING_SQL,
        {
            "id": resolution_id,
            "expired": ResolutionState.EXPIRED.value,
            "pending": ResolutionState.NEEDS_CHOICE.value,
        },
    )
    return result.rowcount == 1


async def read_dossier(
    connection: AsyncConnection,
    resolution_id: uuid.UUID,
    *,
    requested_by_user_id: uuid.UUID | None,
) -> dict[str, object] | None:
    """El expediente y sus candidatos, **de un usuario**, o `None`.

    Devuelve filas crudas y no objetos de dominio a propósito: lo que M12
    enseña son los datos tal y como se decidieron, y reconstruir un
    `ScoredCandidate` aquí obligaría a inventar los campos que el candidato
    tenía y la fila no guarda. La capa HTTP les da forma; el dominio ya hizo su
    trabajo cuando se escribieron.
    """
    header = (
        await connection.execute(
            _SELECT_RESOLUTION_SQL,
            {"id": resolution_id, "user_id": requested_by_user_id},
        )
    ).mappings().one_or_none()
    if header is None:
        return None

    candidates = (
        await connection.execute(_SELECT_CANDIDATES_SQL, {"id": resolution_id})
    ).mappings().all()

    return {
        "resolution": dict(header),
        "candidates": [dict(row) for row in candidates],
    }


@dataclass(frozen=True, slots=True)
class OpenPick:
    """Un pick abierto de este usuario: de identidad sobre una pista, o de importación sin pista.

    Un pick de importación (M20 [DM-9]) no tiene `track_id` ni `variant_key`; lleva el
    `display_snapshot` de su expediente (`target_*`). Uno de identidad lo deja en `None`.
    """

    track_id: uuid.UUID | None
    variant_key: str | None
    resolution_id: uuid.UUID
    display_snapshot: dict[str, object] | None = None


_LIST_OWN_OPEN_PICKS_SQL = text(
    "SELECT DISTINCT ON (r.track_id) r.id AS resolution_id, r.track_id, t.variant_key "
    "FROM match_resolution r JOIN track t ON t.id = r.track_id "
    "WHERE r.requested_by_user_id = :user_id AND r.state = :pending "
    "ORDER BY r.track_id, r.id"
)

# Picks de importación: expedientes sin pista que aún tienen una fila vacía en una playlist
# viva del propio usuario. Sin `DISTINCT ON`: cada expediente es un pick (varios `NULL` no se
# funden).
_LIST_OWN_IMPORT_PICKS_SQL = text(
    "SELECT r.id AS resolution_id, r.target_title, r.target_artists, r.target_duration_s "
    "FROM match_resolution r "
    "WHERE r.requested_by_user_id = :user_id AND r.state = :pending "
    "AND r.track_id IS NULL AND r.request_kind = 'import' "
    "AND EXISTS (SELECT 1 FROM playlist_item i JOIN playlist p ON p.id = i.playlist_id "
    "            WHERE i.resolution_id = r.id AND i.track_id IS NULL "
    "            AND p.user_id = :user_id AND p.deleted_at IS NULL) "
    "ORDER BY r.created_at, r.id"
)

# Picks de un `loved` de Last.fm (M22b S4e): expedientes sin pista que aún tienen su ítem en
# `lastfm_loved_item` del propio usuario; el `EXISTS` deja fuera los huérfanos tras desvincular.
_LIST_OWN_LOVED_PICKS_SQL = text(
    "SELECT r.id AS resolution_id, r.target_title, r.target_artists, r.target_duration_s "
    "FROM match_resolution r "
    "WHERE r.requested_by_user_id = :user_id AND r.state = :pending "
    "AND r.track_id IS NULL AND r.request_kind = :loved_kind "
    "AND EXISTS (SELECT 1 FROM lastfm_loved_item li "
    "            WHERE li.user_id = :user_id AND li.resolution_id = r.id) "
    "ORDER BY r.created_at, r.id"
)

_MILLISECONDS_PER_SECOND = 1000


def _import_display_snapshot(row) -> dict[str, object]:
    """Misma forma que el `display_snapshot` de una fila interna (`title`, `artists` como
    nombres, `duration` en ms, `thumbnail`); sale del expediente, no de Spotify."""
    artists = json.loads(row.target_artists) if isinstance(row.target_artists, str) else row.target_artists
    if not isinstance(artists, list):
        artists = []
    return {
        "title": row.target_title,
        "artists": [name for name in artists if isinstance(name, str)],
        "duration": None
        if row.target_duration_s is None
        else row.target_duration_s * _MILLISECONDS_PER_SECOND,
        "thumbnail": None,
    }


async def list_own_open_picks(
    connection: AsyncConnection, *, user_id: uuid.UUID
) -> list[OpenPick]:
    """Los picks de identidad abiertos **pedidos por este usuario** (D-83), con
    su `resolution_id`; versión sin acotar por pista de `find_pending_track_ids`.
    """
    rows = await connection.execute(
        _LIST_OWN_OPEN_PICKS_SQL,
        {"user_id": user_id, "pending": ResolutionState.NEEDS_CHOICE.value},
    )
    picks = [
        OpenPick(
            track_id=row.track_id, variant_key=row.variant_key, resolution_id=row.resolution_id
        )
        for row in rows
    ]
    import_rows = await connection.execute(
        _LIST_OWN_IMPORT_PICKS_SQL,
        {"user_id": user_id, "pending": ResolutionState.NEEDS_CHOICE.value},
    )
    picks.extend(
        OpenPick(
            track_id=None,
            variant_key=None,
            resolution_id=row.resolution_id,
            display_snapshot=_import_display_snapshot(row),
        )
        for row in import_rows
    )
    loved_rows = await connection.execute(
        _LIST_OWN_LOVED_PICKS_SQL,
        {
            "user_id": user_id,
            "pending": ResolutionState.NEEDS_CHOICE.value,
            "loved_kind": RequestKind.LOVED_SYNC.value,
        },
    )
    picks.extend(
        OpenPick(
            track_id=None,
            variant_key=None,
            resolution_id=row.resolution_id,
            display_snapshot=_import_display_snapshot(row),
        )
        for row in loved_rows
    )
    return picks


_SELECT_PENDING_TRACK_IDS_SQL = text(
    "SELECT DISTINCT track_id FROM match_resolution "
    "WHERE track_id = ANY(:track_ids) AND requested_by_user_id = :user_id AND state = :pending"
)


async def find_pending_track_ids(
    connection: AsyncConnection, *, user_id: uuid.UUID, track_ids: Sequence[uuid.UUID]
) -> frozenset[uuid.UUID]:
    """Versión por lote de `find_pending_for_track`: qué pistas tienen un pick de
    identidad abierto **pedido por este usuario** (nunca el de otro, D-83).
    """
    if not track_ids:
        return frozenset()
    rows = await connection.execute(
        _SELECT_PENDING_TRACK_IDS_SQL,
        {
            "user_id": user_id,
            "track_ids": list(track_ids),
            "pending": ResolutionState.NEEDS_CHOICE.value,
        },
    )
    return frozenset(row.track_id for row in rows)


# --- Expedientes de importación (M20 S5a) ----------------------------------------------

_OPEN_IMPORT_STATES = "'queued', 'transient_failure'"

_READ_OPEN_IMPORT_SQL = text(
    "SELECT target_title, target_artists, target_album, target_duration_s, target_explicit, "
    "source_reference, requested_by_user_id FROM match_resolution "
    f"WHERE id = :id AND track_id IS NULL AND state IN ({_OPEN_IMPORT_STATES})"
)

# Mismo orden que `playlist_import_store._RESOLVED_MAPPINGS`: la elección manual gana.
_FIND_RESOLVED_MAPPING_SQL = text(
    "SELECT id, track_id FROM match_resolution "
    "WHERE source_reference = :source_reference AND track_id IS NOT NULL "
    "AND state IN ('resolved_auto', 'resolved_manual') "
    "ORDER BY (state = 'resolved_manual') DESC, created_at, id LIMIT 1"
)

# Rellenar la casilla de una fila ya existente NO sube `playlist.revision` (ADR-0032 §2,
# enmienda de ADR-0023 §2): una importación grande resolviéndose en segundo plano haría
# fallar con 409 cada edición del usuario.
_FILL_ITEMS_SQL = text(
    "UPDATE playlist_item SET track_id = :track_id, resolution_id = :target_resolution_id "
    "WHERE resolution_id = :resolution_id AND track_id IS NULL"
)

# `failure_kind` sólo puede existir en `transient_failure` (CHECK de 0011) y
# `chosen_video_id` sólo en estados resueltos (CHECK de 0015).
_SETTLE_QUEUED_SQL = text(
    "UPDATE match_resolution SET state = :state, resolved_by_stage = :stage, "
    "failure_kind = :failure_kind, chosen_video_id = :chosen_video_id, track_id = :track_id, "
    "updated_at = now() "
    f"WHERE id = :id AND track_id IS NULL AND state IN ({_OPEN_IMPORT_STATES})"
)

# La elección manual sobre un expediente sin pista (ADR-0032 §3.1). Condicionada al estado y a que
# siga sin pista: es la guarda frente a dos elecciones a la vez.
_SETTLE_CHOSEN_TRACKLESS_SQL = text(
    "UPDATE match_resolution SET state = 'resolved_manual', chosen_video_id = :chosen_video_id, "
    "track_id = :track_id, updated_at = now() "
    "WHERE id = :id AND track_id IS NULL AND state = 'needs_choice'"
)

_EXPIRE_SUPERSEDED_SQL = text(
    "UPDATE match_resolution SET state = 'expired', failure_kind = NULL, updated_at = now() "
    f"WHERE id = :id AND track_id IS NULL AND state IN ({_OPEN_IMPORT_STATES})"
)


@dataclass(frozen=True, slots=True)
class OpenImportTarget:
    target: MatchTarget
    source_reference: str
    user_id: uuid.UUID


async def read_open_import_target(
    connection: AsyncConnection, resolution_id: uuid.UUID
) -> OpenImportTarget | None:
    """Lo que el resolvedor busca para un expediente `queued`/`transient_failure` sin pista."""
    row = (await connection.execute(_READ_OPEN_IMPORT_SQL, {"id": resolution_id})).first()
    if row is None or row.requested_by_user_id is None or row.source_reference is None:
        return None
    artists = json.loads(row.target_artists) if isinstance(row.target_artists, str) else row.target_artists
    return OpenImportTarget(
        target=MatchTarget(
            title=row.target_title,
            artists=tuple(artists),
            album=row.target_album,
            duration_s=row.target_duration_s,
            explicit=row.target_explicit,
        ),
        source_reference=row.source_reference,
        user_id=row.requested_by_user_id,
    )


async def find_resolved_mapping(
    connection: AsyncConnection, source_reference: str
) -> tuple[uuid.UUID, uuid.UUID] | None:
    """(expediente, pista) ya resueltos para esa referencia, de cualquier usuario."""
    row = (
        await connection.execute(_FIND_RESOLVED_MAPPING_SQL, {"source_reference": source_reference})
    ).first()
    return None if row is None else (row.id, row.track_id)


async def _fill_items(
    connection: AsyncConnection,
    track_id: uuid.UUID,
    target_resolution_id: uuid.UUID,
    resolution_id: uuid.UUID,
) -> CursorResult:
    """Rellena las filas de playlist con la pista **viva**, bloqueada en esta transacción (M24d §4.6)."""
    return await connection.execute(
        _FILL_ITEMS_SQL,
        {
            "track_id": await lock_live_track_id(connection, track_id),
            "target_resolution_id": target_resolution_id,
            "resolution_id": resolution_id,
        },
    )


async def adopt_resolved_mapping(
    connection: AsyncConnection,
    *,
    resolution_id: uuid.UUID,
    mapped_resolution_id: uuid.UUID,
    track_id: uuid.UUID,
) -> int:
    """Apunta las filas de este expediente al mapeo ya resuelto y caduca el sobrante.

    Devuelve cuántas filas rellenó; -1 si el expediente ya no estaba abierto (otro camino lo
    resolvió) y el llamante debe deshacer la transacción.
    """
    filled = await _fill_items(connection, track_id, mapped_resolution_id, resolution_id)
    expired = await connection.execute(_EXPIRE_SUPERSEDED_SQL, {"id": resolution_id})
    if expired.rowcount == 0:
        return -1
    return filled.rowcount


async def settle_chosen_trackless(
    connection: AsyncConnection,
    resolution_id: uuid.UUID,
    *,
    video_id: str,
    track_id: uuid.UUID,
) -> int:
    """Cierra como `resolved_manual` un expediente sin pista y rellena sus filas de playlist.

    Devuelve cuántas filas rellenó; -1 si el expediente ya no estaba pendiente (otra elección ganó)
    y no se escribió nada. No sube `playlist.revision` (ADR-0032 §2).
    """
    # M24d §4.6: el expediente y las filas de playlist llevan la **misma** pista viva, bloqueada desde aqui.
    # M24d §4.6: el expediente y las filas de playlist llevan la **misma** pista viva, bloqueada desde aqui.
    track_id = await lock_live_track_id(connection, track_id)
    updated = await connection.execute(
        _SETTLE_CHOSEN_TRACKLESS_SQL,
        {"id": resolution_id, "chosen_video_id": video_id, "track_id": track_id},
    )
    if updated.rowcount == 0:
        return -1
    filled = await _fill_items(connection, track_id, resolution_id, resolution_id)
    return filled.rowcount


async def settle_queued(
    connection: AsyncConnection,
    resolution_id: uuid.UUID,
    resolution: Resolution,
    *,
    track_id: uuid.UUID | None = None,
) -> int:
    """Escribe el resultado del resolvedor sobre un expediente de importación abierto.

    Con `track_id` (sólo `resolved_auto`) rellena en el sitio las filas de playlist que
    lo referencian. Devuelve cuántas filas rellenó; -1 si el expediente ya no estaba
    abierto (otro camino lo resolvió) y no se escribió nada.
    """
    if track_id is not None:
        # M24d §4.6: el expediente y las filas de playlist llevan la **misma** pista viva, bloqueada desde aqui.
        track_id = await lock_live_track_id(connection, track_id)
    updated = await connection.execute(
        _SETTLE_QUEUED_SQL,
        {
            "id": resolution_id,
            "state": resolution.state.value,
            "stage": (
                resolution.resolved_by_stage.value
                if resolution.resolved_by_stage is not None
                else None
            ),
            "failure_kind": resolution.failure_kind,
            "chosen_video_id": (
                resolution.chosen.candidate.video_id if resolution.chosen is not None else None
            ),
            "track_id": track_id,
        },
    )
    if updated.rowcount == 0:
        return -1
    await record_candidates(connection, resolution_id, resolution)
    if track_id is None:
        return 0
    filled = await _fill_items(connection, track_id, resolution_id, resolution_id)
    return filled.rowcount
