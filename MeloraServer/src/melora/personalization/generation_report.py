"""Líneas de generación de `melora personalization show` y la orden `generate`.

Corren con el rol propietario, como el resto de la CLI de personalización. La salida lleva **sólo recuentos**: ni
artistas, ni pistas, ni etiquetas, ni el usuario de Last.fm. Las cachés de duración y de resolución son compartidas,
así que se cuentan sobre las claves de este usuario y nunca se muestran filas.

Los números se calculan con la misma `prepare_turn` que verá el worker, y las líneas son para medir, no para
facturar. Aproximaciones, a propósito:
- `groups`: «clear» son los grupos que devuelve `group_seeds` (que ya reparte los sobrantes; si ninguno es claro hay
  uno solo con todas las semillas); `unassigned` son las semillas con menos de `MIN_SIMILARS_TO_GROUP` similares,
  que sólo entran a un grupo como sobrantes.
- `similar`: artistas distintos que aparecen como similares de las semillas en cualquier proveedor legible, sin las
  semillas ni los excluidos de Discovery; `above_floor`, los que llegan al suelo de algún proveedor (cada uno con el
  suyo). Es el espacio de puntuación, no el pool recortado a 40.
- `providers`: qué proveedores aportaron filas a cada capacidad; sólo nombres de proveedor.
- `tag_tracks_used`: candidatos de relleno ya decididos como `resolved` (por memoria o por catálogo), no los que
  acabaron en un mix publicado.
- Todo se cuenta sobre la tanda ya asentada por `settle_plan`, que saca las claves muertas sin `track_id`: lo
  rechazado, sin coincidencia o sin duración que queda es lo que tiene `track_id` (catálogo o `resolved`).
- `resolve.no_duration`: candidatos planificados que sólo quedan decididos por no tener duración (sin memoria ni
  catálogo); tras `settle_plan` sólo es distinto de 0 si se agotan sus rondas. `durations.null`: las filas nulas
  vigentes sobre las claves de la tanda, tengan o no otra decisión.
- `wanted` no mira la demanda: es lo que se pediría si la hubiera.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from melora.catalog.normalization import NORMALIZER_VERSION
from melora.lastfm.tag_cache_store import PostgresTagCacheStore
from melora.personalization.batch_plan import DAILY, DEEP_CUTS, DISCOVERY
from melora.personalization.candidate_memory import NoDuration, Unqueried
from melora.personalization.candidate_memory_store import PostgresCandidateMemoryStore
from melora.personalization.daily_groups import MIN_SIMILARS_TO_GROUP, group_seeds, grouping_provider
from melora.personalization.generation_snapshot_store import PostgresGenerationSnapshotStore
from melora.personalization.generation_turn import prepare_turn
from melora.personalization.graph_provider_access import ARTIST_TAGS, ARTIST_TOP_TRACKS, SIMILAR_ARTISTS, TAG_TRACKS
from melora.personalization.profile_store import PostgresProfileStore
from melora.personalization.scoring import MATCH_FLOORS, SimilarInput, provider_similar
from melora.personalization.turn_queue import wanted_track_durations
from melora.platform.config import load_lastfm_credentials

_NO_DEMAND = "none"
_NO_OUTCOME = "none"
_NO_PROVIDER = "-"
# Capacidad y etiqueta con que se muestra en la línea `providers`, en este orden.
_CAPABILITY_LABELS = (
    (SIMILAR_ARTISTS, "similar"),
    (ARTIST_TOP_TRACKS, "top_tracks"),
    (ARTIST_TAGS, "tags"),
    (TAG_TRACKS, "tag_tracks"),
)
_CAPABILITY_ORDER = tuple(capability for capability, _ in _CAPABILITY_LABELS)

# Mismo criterio que `_BOOTSTRAP_MISSING` (generation_state_store): sólo quien está `ready` y vinculado. Sin esto la
# orden crearía una fila de demanda para alguien a quien el worker no debe generarle nada. `FOR SHARE OF l`: ver
# `_BOOTSTRAP_MISSING`; la purga de instancia no debe dejar una fila huérfana tras de sí.
_REQUEST_GENERATION = text(
    "INSERT INTO mix_generation_state (user_id, demand, not_before) "
    "SELECT r.user_id, 'initial', now() FROM personalization_readiness r "
    "JOIN lastfm_link l ON l.user_id = r.user_id AND l.status = 'linked' "
    "WHERE r.user_id = :user_id AND r.engine_state = 'ready' FOR SHARE OF l "
    "ON CONFLICT (user_id) DO UPDATE SET not_before = now() RETURNING demand"
)
_SELECT_STATE = text(
    "SELECT demand, last_outcome, needs_tag_fill FROM mix_generation_state WHERE user_id = :user_id"
)
_SELECT_MIXES = text(
    "SELECT m.kind, (SELECT count(*) FROM mix_item i WHERE i.mix_id = m.id AND i.generation = m.current_generation) "
    "AS items FROM mix m WHERE m.user_id = :user_id ORDER BY m.kind, m.slot"
)
_SELECT_HOME = text(
    "SELECT surface, count(*) AS total FROM recommendation_item WHERE user_id = :user_id GROUP BY surface"
)
_SELECT_CACHED_BY_SOURCE = text(
    "SELECT d.source, count(*) AS total FROM "
    "unnest(CAST(:artist_keys AS text[]), CAST(:title_keys AS text[])) AS k(artist_key, title_key) "
    "JOIN graph_track_duration d ON d.artist_key = k.artist_key AND d.title_key = k.title_key "
    "WHERE d.normalizer_version = :version AND d.expires_at > now() GROUP BY d.source"
)


@dataclass(frozen=True, slots=True)
class GenerationReport:
    daily_sizes: tuple[int, ...]
    discovery_size: int
    deep_cuts_size: int
    demand: str
    last_outcome: str
    group_count: int
    group_seed_sizes: tuple[int, ...]
    unassigned_seeds: int
    providers: tuple[tuple[str, tuple[str, ...]], ...]
    similar_candidates: int
    similar_above_floor: int
    fill_daily: int
    fill_discovery: int
    tag_tracks_used: int
    resolved: int
    rejected: int
    no_match: int
    no_duration: int
    wanted: int
    cached: int
    cached_get_info: int
    cached_tag: int
    cached_null: int
    quick_picks: int
    because_you_played: int


def count_similar(
    seed_keys: Collection[str], excluded: Collection[str], similar: SimilarInput
) -> tuple[int, int]:
    """(candidatos, por encima del suelo) sobre la unión de vecinos de las semillas en todos los proveedores.

    Un vecino está por encima del suelo si en algún proveedor llega al suelo de ese proveedor; las escalas de los
    proveedores no se comparan entre sí.
    """
    graphs = provider_similar(similar).graphs()
    candidates: set[str] = set()
    above_floor: set[str] = set()
    for provider, graph in graphs:
        for seed_key in seed_keys:
            for other, match in graph.get(seed_key, {}).items():
                if other in excluded:
                    continue
                candidates.add(other)
                if match >= MATCH_FLOORS[provider]:
                    above_floor.add(other)
    return len(candidates), len(above_floor)


async def request_generation(engine: AsyncEngine, user_id: uuid.UUID) -> str | None:
    """Adelanta el turno del usuario poniendo `not_before = now()` y devuelve su demanda.

    No genera: el bucle del worker recoge el turno, así que respeta presupuesto y disyuntor. Una fila que ya existe
    sólo cambia `not_before` (con demanda `none` no habrá turno); sin fila, nace con demanda `initial`.
    Devuelve `None`, sin escribir nada, si el motor del usuario no está `ready` o no está vinculado.
    """
    async with engine.begin() as connection:
        return (await connection.execute(_REQUEST_GENERATION, {"user_id": user_id})).scalar_one_or_none()


async def load_generation_report(
    engine: AsyncEngine, user_id: uuid.UUID, clock=lambda: datetime.now(UTC)
) -> GenerationReport:
    async with engine.connect() as connection:
        state = (await connection.execute(_SELECT_STATE, {"user_id": user_id})).mappings().first()
        mixes = (await connection.execute(_SELECT_MIXES, {"user_id": user_id})).mappings().all()
        home = {
            row["surface"]: row["total"]
            for row in (await connection.execute(_SELECT_HOME, {"user_id": user_id})).mappings()
        }
    needs_tag_fill = bool(state and state["needs_tag_fill"])
    inputs = await prepare_turn(
        user_id,
        profile_store=PostgresProfileStore(engine),
        snapshot_store=PostgresGenerationSnapshotStore(
            engine, lastfm_key_configured=load_lastfm_credentials() is not None
        ),
        memory_store=PostgresCandidateMemoryStore(engine),
        tag_store=PostgresTagCacheStore(engine),
        tag_fill=needs_tag_fill,
        # Sin fila de demanda no hay turno que lo asiente: `None` hace que la cola no omita ningún mix.
        demand=state["demand"] if state else None,
        now=clock(),
    )
    async with engine.connect() as connection:
        by_source = {
            row["source"]: row["total"]
            for row in (
                await connection.execute(
                    _SELECT_CACHED_BY_SOURCE,
                    {
                        "artist_keys": [artist for artist, _ in inputs.keys],
                        "title_keys": [title for _, title in inputs.keys],
                        "version": NORMALIZER_VERSION,
                    },
                )
            ).mappings()
        }

    similar = inputs.snapshot.similar
    groups = group_seeds(inputs.seeds, similar)
    grouped_by = grouping_provider(inputs.seeds, similar)
    seed_keys = {seed.artist_key for seed in inputs.seeds}
    similar_candidates, similar_above_floor = count_similar(
        seed_keys, seed_keys | inputs.snapshot.discovery_excluded, similar
    )

    outcomes = [hit.outcome for hit in inputs.memory.values()]
    fill_keys = [key for mix in inputs.planned for key in mix.fill_candidates]
    has_current = {key for key, duration in inputs.durations.items() if not isinstance(duration, Unqueried)}
    wanted = [key for key in wanted_track_durations(inputs.queue, has_current) if key in inputs.names]

    def fill_of(kind: str) -> int:
        return sum(len(mix.fill_candidates) for mix in inputs.planned if mix.ref[0] == kind)

    return GenerationReport(
        daily_sizes=tuple(row["items"] for row in mixes if row["kind"] == DAILY),
        discovery_size=sum(row["items"] for row in mixes if row["kind"] == DISCOVERY),
        deep_cuts_size=sum(row["items"] for row in mixes if row["kind"] == DEEP_CUTS),
        demand=state["demand"] if state else _NO_DEMAND,
        last_outcome=(state["last_outcome"] if state else None) or _NO_OUTCOME,
        group_count=len(groups),
        group_seed_sizes=tuple(len(group.seed_keys) for group in groups),
        unassigned_seeds=sum(
            1
            for seed in inputs.seeds
            if grouped_by is None or len(similar.neighbours(seed.artist_key, grouped_by)) < MIN_SIMILARS_TO_GROUP
        ),
        providers=tuple(
            (capability, tuple(inputs.snapshot.contributing.get(capability, ())))
            for capability in _CAPABILITY_ORDER
        ),
        similar_candidates=similar_candidates,
        similar_above_floor=similar_above_floor,
        fill_daily=fill_of(DAILY),
        fill_discovery=fill_of(DISCOVERY),
        tag_tracks_used=sum(
            1
            for key in fill_keys
            if (key in inputs.memory and inputs.memory[key].outcome == "resolved") or key in inputs.catalog
        ),
        resolved=outcomes.count("resolved"),
        rejected=outcomes.count("rejected"),
        no_match=outcomes.count("no_match"),
        no_duration=sum(
            1
            for key in inputs.keys
            if isinstance(inputs.durations.get(key), NoDuration) and key not in inputs.memory and key not in inputs.catalog
        ),
        wanted=len(wanted),
        cached=len(has_current),
        cached_get_info=by_source.get("track_get_info", 0),
        cached_tag=by_source.get("tag_top_tracks", 0),
        cached_null=sum(1 for duration in inputs.durations.values() if isinstance(duration, NoDuration)),
        quick_picks=home.get("quick_picks", 0),
        because_you_played=home.get("because_you_played", 0),
    )


def render_generation_report(report: GenerationReport) -> str:
    daily = f"daily {len(report.daily_sizes)}"
    if report.daily_sizes:
        daily += f" ({', '.join(str(size) for size in report.daily_sizes)})"
    seeds = ", ".join(str(size) for size in report.group_seed_sizes)
    labels = dict(_CAPABILITY_LABELS)
    providers = "  ".join(
        f"{labels.get(capability, capability)} {','.join(names) or _NO_PROVIDER}"
        for capability, names in report.providers
    )
    return "\n".join(
        (
            f"mixes:     {daily}  discovery {report.discovery_size}  deep_cuts {report.deep_cuts_size}  "
            f"demand {report.demand}  last_outcome {report.last_outcome}",
            f"groups:    {report.group_count} clear, seeds ({seeds}), unassigned {report.unassigned_seeds}",
            f"providers: {providers}",
            f"similar:   candidates {report.similar_candidates}  above_floor {report.similar_above_floor}",
            f"fill:      daily {report.fill_daily}  discovery {report.fill_discovery}  "
            f"tag_tracks_used {report.tag_tracks_used}",
            f"resolve:   resolved {report.resolved}  rejected {report.rejected}  no_match {report.no_match}  "
            f"no_duration {report.no_duration}",
            f"durations: wanted {report.wanted}  cached {report.cached} (get_info {report.cached_get_info}, "
            f"tag {report.cached_tag})  null {report.cached_null}",
            f"home:      quick_picks {report.quick_picks}  because_you_played {report.because_you_played}",
        )
    )
