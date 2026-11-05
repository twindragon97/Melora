"""Decisiones puras del grafo compartido por artista (M23a S8, spec m23a-signals §3, §6, DM-12, DM-18, DM-19).

Sin base de datos, red ni reloj propio. La caché es compartida: ninguna de estas estructuras lleva usuario,
y lo que se decide aquí depende sólo del artista y de su plazo. El SQL está en `artist_graph_store.py` y la
lectura en `worker/signal_reader.py`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from melora.catalog.normalization import normalize_name
from melora.lastfm.pacer import Priority
from melora.providers.lastfm_client import LastFmReadError, LastFmReadErrorKind

SIMILAR = "similar"
TAGS = "tags"
TOP_TRACKS = "top_tracks"
GRAPH_KINDS = (SIMILAR, TAGS, TOP_TRACKS)

STATUS_OK = "ok"
STATUS_EMPTY = "empty"
STATUS_UNKNOWN = "unknown"

#: Clase de prioridad del pacer para el grafo (§3).
GRAPH_PRIORITY = Priority.P4
#: Errores 6 seguidos en `artist.*` a partir de los cuales se avisa: sería un fallo nuestro de parámetros (§6).
UNKNOWN_STREAK_ALERT = 50

SIMILAR_LIMIT = "20"
TOP_TRACKS_LIMIT = "50"
#: Refresco con datos; vacío o desconocido se reintenta antes (§3).
FILLED_REFRESH = timedelta(days=30)
EMPTY_REFRESH = timedelta(days=7)
#: Tras un vacío que conservó las filas previas se reintenta pronto (CF6, como `user.*`): el segundo vacío ya borra.
CONSERVED_RETRY = timedelta(hours=24)

#: Semillas por usuario: 10 mientras `insufficient`, 25 después (§3, A14 §4.3).
INITIAL_SEED_COUNT = 10
FULL_SEED_COUNT = 25


@dataclass(frozen=True, slots=True)
class GraphSeed:
    artist_key: str
    artist_name: str


@dataclass(frozen=True, slots=True)
class CachedArtist:
    """Plazos de una fila de `lastfm_artist_cache`; `None` es «nunca pedido»."""

    similar_next_due_at: datetime | None
    tags_next_due_at: datetime | None
    #: Nombre canónico guardado (DM-19). Se pide con él y no con el del perfil de quien lleva la semilla (CF6).
    artist_name: str | None = None
    similar_status: str | None = None
    tags_status: str | None = None
    top_tracks_next_due_at: datetime | None = None
    top_tracks_status: str | None = None

    def has_valid_name(self) -> bool:
        """El nombre guardado sólo vale si alguna lectura `ok` lo respalda (CF10): un vacío guarda el de la semilla."""
        statuses = (self.similar_status, self.tags_status, self.top_tracks_status)
        return bool(self.artist_name) and STATUS_OK in statuses

    def next_due_at(self, kind: str) -> datetime | None:
        if kind == SIMILAR:
            return self.similar_next_due_at
        if kind == TAGS:
            return self.tags_next_due_at
        return self.top_tracks_next_due_at


@dataclass(frozen=True, slots=True)
class GraphWork:
    seed: GraphSeed
    kind: str


def pick_graph_work(
    seeds: Sequence[GraphSeed],
    cached: Mapping[str, CachedArtist],
    deferred: Mapping[tuple[str, str], datetime],
    now: datetime,
) -> GraphWork | None:
    """La primera semilla (por peso) con una petición vencida; `similar` antes que `tags`.

    `deferred` son los aplazamientos en memoria tras un error que no se guarda en la caché.
    """
    for seed in seeds:
        known = cached.get(seed.artist_key)
        for kind in GRAPH_KINDS:
            due_at = known.next_due_at(kind) if known else None
            if due_at is not None and due_at > now:
                continue
            retry_at = deferred.get((seed.artist_key, kind))
            if retry_at is not None and retry_at > now:
                continue
            # Una variante del nombre que normaliza igual no debe degradar una clave ya resuelta (CF6).
            if known is not None and known.has_valid_name():
                seed = GraphSeed(seed.artist_key, known.artist_name)
            return GraphWork(seed, kind)
    return None


def pool_top_tracks_work(
    pool: Sequence[GraphSeed],
    cached: Mapping[str, CachedArtist],
    deferred: Mapping[tuple[str, str], datetime],
    now: datetime,
) -> list[GraphWork]:
    """`top_tracks` que faltan o vencieron de los artistas del pool de Discovery, en el orden del pool (§7.1)."""
    work: list[GraphWork] = []
    for seed in pool:
        known = cached.get(seed.artist_key)
        due_at = known.top_tracks_next_due_at if known else None
        if due_at is not None and due_at > now:
            continue
        retry_at = deferred.get((seed.artist_key, TOP_TRACKS))
        if retry_at is not None and retry_at > now:
            continue
        if known is not None and known.has_valid_name():
            seed = GraphSeed(seed.artist_key, known.artist_name)
        work.append(GraphWork(seed, TOP_TRACKS))
    return work


def due_graph_work(
    wanted: Sequence[GraphWork],
    cached: Mapping[str, CachedArtist],
    deferred: Mapping[tuple[str, str], datetime],
    now: datetime,
) -> list[GraphWork]:
    """Del trabajo pedido, lo que falta o venció en la caché y no está aplazado, en el mismo orden."""
    due: list[GraphWork] = []
    for work in wanted:
        known = cached.get(work.seed.artist_key)
        due_at = known.next_due_at(work.kind) if known else None
        if due_at is not None and due_at > now:
            continue
        retry_at = deferred.get((work.seed.artist_key, work.kind))
        if retry_at is not None and retry_at > now:
            continue
        seed = work.seed
        if known is not None and known.has_valid_name():
            seed = GraphSeed(seed.artist_key, known.artist_name)
        due.append(GraphWork(seed, work.kind))
    return due


def graph_request(work: GraphWork) -> tuple[str, dict[str, str]]:
    """`autocorrect=1` sólo en `artist.*` (DM-19); el nombre es el del perfil, sin reescribir."""
    params = {"artist": work.seed.artist_name, "autocorrect": "1"}
    if work.kind == SIMILAR:
        return "artist.getSimilar", {**params, "limit": SIMILAR_LIMIT}
    if work.kind == TOP_TRACKS:
        return "artist.getTopTracks", {**params, "limit": TOP_TRACKS_LIMIT}
    return "artist.getTopTags", params


def autocorrect_moved(
    requested_key: str, queried_name: str | None, row_artist_names: Sequence[str] = ()
) -> bool:
    """¿`autocorrect` ha llevado la petición a otro artista? (DM-31).

    Con `autocorrect=1` Last.fm devuelve en `@attr.artist` el nombre que resolvió. Si normaliza a otra clave
    (`led zepelin` -> `Led Zeppelin`), los datos son de otro artista y guardarlos bajo la clave pedida los
    mezclaría con los de ése. Una grafía distinta que normaliza igual no cuenta. Sin nombre no hay nada que
    comparar y vale el de la semilla (DM-19), salvo que las filas traigan su propio artista: si alguna
    normaliza a otra clave, también es «movido» (`artist.getTopTracks` a veces llega sin `@attr.artist`).
    """
    if queried_name is not None:
        return normalize_name(queried_name) != requested_key
    return any(normalize_name(name) != requested_key for name in row_artist_names)


def status_for(row_count: int) -> str:
    return STATUS_OK if row_count else STATUS_EMPTY


def replaces_rows(new_status: str, previous_status: str | None) -> bool:
    """¿Esta lectura sustituye las filas hijas? Un vacío o desconocido sobre datos `ok` las conserva (DM-7).

    La caché es compartida y `artist.getSimilar`, como el de pistas, se vacía sin error (R1): el primer vacío
    no puede borrar el grafo de todos. El segundo consecutivo, con el estado previo ya `empty`/`unknown`, sí.
    """
    if new_status == STATUS_OK:
        return True
    return previous_status != STATUS_OK


def next_due_for(status: str, now: datetime, jitter_fraction: float, max_jitter: float) -> datetime:
    refresh = FILLED_REFRESH if status == STATUS_OK else EMPTY_REFRESH
    return now + refresh * (1 + min(max(jitter_fraction, 0.0), max_jitter))


def is_unknown_artist(error: LastFmReadError) -> bool:
    """Error 6 en `artist.*` es «artista desconocido»: se guarda y no se repite hasta su plazo (DM-18)."""
    return error.kind is LastFmReadErrorKind.UNKNOWN_ENTITY
