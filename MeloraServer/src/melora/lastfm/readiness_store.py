"""Evaluador de readiness de personalización.

Una evaluación es una sola transacción: toma `lastfm_link FOR SHARE` y después `personalization_readiness
FOR UPDATE` (el mismo orden que el borrado, para no cruzarse), lee las entradas del usuario, llama a la
función pura `evaluate_readiness`, escribe y, si cambió lo **publicado**, emite `NOTIFY`. Todas las
consultas filtran por `user_id`; las tablas compartidas sólo se leen por clave de artista. No hay llamadas
a Last.fm. Los registros llevan el usuario de Melora y recuentos, nunca un nombre.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from melora.catalog.normalization import normalize_name
from melora.data.advisory_lock import acquire_personalization_instance_gate, acquire_personalization_user_lock
from melora.listenbrainz.graph_writer import CLAIM_LEASE, claimable_row_sql
from melora.listenbrainz.mbid_map import lock_artist_keys, request_artist_rows
from melora.personalization.generation_state_store import request_initial_on
from melora.personalization.graph_freshness import (
    GRACE_PARAMS,
    SIMILAR_DUE,
    TAGS_DUE,
    child_row_fresh,
    own_row_fresh,
)
from melora.personalization.graph_inputs_reader import read_graph_inputs
from melora.personalization.graph_provider_access import (
    ARTIST_TAGS,
    SIMILAR_ARTISTS,
    graph_provider_access,
)
from melora.platform.config import load_lastfm_credentials
from melora.lastfm.readiness_inputs import (
    SweepFacts,
    has_pending_seeds,
    initial_sweep_done,
    merge_artist_counts,
    next_eval_at,
    union_explicit,
)
from melora.lastfm.readiness_policy import ReadinessConfig, ReadinessInputs, ReadinessResult, evaluate_readiness
from melora.lastfm.readiness_publish import has_published_mix, publish_state

logger = logging.getLogger(__name__)


def _lastfm_key_configured() -> bool:
    return load_lastfm_credentials() is not None

#: «≥ 5 similares» y «≥ 3 etiquetas» para que una semilla cuente.
MIN_SIMILAR_ARTISTS = 5
MIN_ARTIST_TAGS = 3
LOCAL_WINDOW = timedelta(days=30)

_LOCK_LINK = text("SELECT status FROM lastfm_link WHERE user_id = :user_id FOR SHARE")
_SELECT_HAS_LINK = text("SELECT EXISTS (SELECT 1 FROM lastfm_link WHERE user_id = :user_id)")
_LOCK_READINESS = text(
    "SELECT engine_state, published_state, reason_code, below_threshold_evals, initial_sweep_done_at, "
    "evaluated_at, next_eval_at FROM personalization_readiness WHERE user_id = :user_id FOR UPDATE"
)
_SELECT_SETTING = text("SELECT use_listening_history FROM personalization_settings WHERE user_id = :user_id")
_SELECT_TOP_ARTISTS = text(
    "SELECT artist_key, period, COALESCE(playcount, 0) AS playcount FROM personalization_signal "
    "WHERE user_id = :user_id AND kind = 'top_artist'"
)
_SELECT_RECENT_ARTISTS = text(
    "SELECT artist_key, COALESCE(playcount, 0) AS playcount FROM personalization_signal "
    "WHERE user_id = :user_id AND kind = 'recent_artist'"
)
_SELECT_LOVED = text(
    "SELECT artist_key, title_key FROM personalization_signal WHERE user_id = :user_id AND kind = 'loved'"
)
_SELECT_HAS_SIGNAL = text("SELECT EXISTS (SELECT 1 FROM personalization_signal WHERE user_id = :user_id)")
_SELECT_RECENT_TOTAL = text(
    "SELECT observed_total FROM lastfm_signal_sync WHERE user_id = :user_id AND signal = 'recent'"
)
_SELECT_TOP_ARTISTS_READ = text(
    "SELECT count(*) FROM lastfm_signal_sync WHERE user_id = :user_id AND signal LIKE 'top_artists_%' "
    "AND (last_success_at IS NOT NULL OR last_outcome = 'empty')"
)
_SELECT_LIKES = text(
    "SELECT artist.name_normalized AS artist_key, track.title_normalized AS title_key FROM track_like "
    "JOIN track ON track.id = track_like.track_id JOIN artist ON artist.id = track.primary_artist_id "
    "WHERE track_like.user_id = :user_id"
)
_SELECT_FOLLOWED = text(
    "SELECT artist.name_normalized AS artist_key FROM followed_artist "
    "JOIN artist ON artist.id = followed_artist.artist_id WHERE followed_artist.user_id = :user_id"
)
_SELECT_FOLLOWED_EXTERNAL = text("SELECT name FROM followed_external_artist WHERE user_id = :user_id")
# Un solo salto A -> B **a propósito**: `listen` no se reescribe al fusionar, así que las escuchas de
# la absorbida (A) se cuentan bajo el artista de la superviviente (B), igual que `profile_store`. Vale porque 0071
# comprime las cadenas a un salto en cada merge (y el undo restaura un estado ya comprimido;
# `test_chain_is_compressed_to_one_hop`). Si algún día hubiera cadenas largas (p. ej. si apareciera `TrackAlias`,
# hoy no implementada), hay que revisar estos sitios: `COALESCE(merged_into_id, id)` no sigue cadenas.
_SELECT_LOCAL_LISTENS = text(
    "SELECT artist.name_normalized AS artist_key, count(*) AS listens FROM listen "
    "JOIN track ON track.id = listen.track_id "
    "JOIN track live ON live.id = COALESCE(track.merged_into_id, track.id) "
    "JOIN artist ON artist.id = live.primary_artist_id "
    "WHERE listen.user_id = :user_id GROUP BY artist.name_normalized"
)
_SELECT_LOCAL_30D = text(
    "SELECT count(*) FROM listen WHERE user_id = :user_id AND started_at >= :since"
)


def _waiting_row_claimable(column: Literal["similar", "tags"]) -> str:
    """Condición SQL de que una fila `waiting` aún puede recibir respuesta de `column`.

    Sólo cuentan las filas de ListenBrainz: una de Last.fm que nunca responde dejaría al usuario en el plazo corto
    sin fin. A cambio, tras el barrido inicial de Last.fm una semilla nueva sin responder espera el plazo normal. Siguen la condición del reclamo del lector
    (`claimable_row_sql`): MBID presente y sin plazo de refresco vigente. Una fila arrendada cuenta mientras el
    arrendamiento no pase de `CLAIM_LEASE` (en vuelo o limitada); una aplazada más allá, no. No se mira la
    demanda: cada evaluación la renueva para las semillas (`_TOUCH_SEEDS`).
    """
    if column not in ("similar", "tags"):
        raise ValueError(f"columna sin estado de espera: {column!r}")
    return f"({claimable_row_sql(column, 'waiting', lease_grace=CLAIM_LEASE)})"


# Semillas: los `top_artist` de Last.fm unidos a los artistas más escuchados en Melora (si el usuario permite
# usar su historial), con el peso máximo de los dos (no se suman: la misma escucha puede estar en ambos) y
# desempate por clave. Siempre las `seed_probe_count` de las fracciones. Las escuchas se cuentan bajo el artista
# superviviente de una fusión, igual que `_SELECT_LOCAL_LISTENS`. El rol del worker no lee `artist.name`: de
# las escuchas la semilla lleva como nombre su clave normalizada (la de Last.fm conserva el suyo con `max`).
_SELECT_SEEDS = text(
    # «Sondeada»: una misma fila de un proveedor legible, no caducada, ya respondió similares y etiquetas.
    # Una fila pendiente (estados NULL) o caducada no cuenta.
    "SELECT seed.artist_key, seed.artist_name, "
    "EXISTS (SELECT 1 FROM graph_artist cache WHERE cache.artist_key = seed.artist_key "
    "AND cache.similar_status IS NOT NULL AND cache.tags_status IS NOT NULL "
    "AND cache.provider = ANY(:similar_providers) AND cache.provider = ANY(:tag_providers) "
    f"AND {own_row_fresh('cache', SIMILAR_DUE)} AND {own_row_fresh('cache', TAGS_DUE)}) AS is_probed, "
    # «Pendiente»: aún puede llegar algo, o sea una fila de ListenBrainz, proveedor al que se le puede pedir, con un
    # estado sin responder. Una fila pendiente no tiene plazo, así que la frescura no se mira aquí.
    # Sólo espera si el lector podría reclamarla pronto; si no, nunca llegaría nada.
    "EXISTS (SELECT 1 FROM graph_artist waiting WHERE waiting.artist_key = seed.artist_key AND "
    "((waiting.similar_status IS NULL AND waiting.provider = ANY(:fetch_similar_providers) "
    f"AND {_waiting_row_claimable('similar')}) "
    "OR (waiting.tags_status IS NULL AND waiting.provider = ANY(:fetch_tag_providers) "
    f"AND {_waiting_row_claimable('tags')}))) "
    "AS is_pending, "
    # La cobertura cuenta el artista por proveedor legible (sin sumar entre proveedores: se mira cada uno por
    # separado); las filas de un proveedor que ahora no se lee, o de ListenBrainz caducadas, no cuentan.
    # Se cuenta por filas, sin mirar el estado; un vacío espurio que conservó filas no baja la dimensión.
    "COALESCE((SELECT max(n) FROM (SELECT count(*) AS n FROM graph_similar_artist sim "
    "WHERE sim.artist_key = seed.artist_key AND sim.provider = ANY(:similar_providers) "
    f"AND {child_row_fresh('sim', SIMILAR_DUE)} GROUP BY sim.provider) "
    "per_provider), 0) >= :min_similar AS has_enough_similar, "
    "COALESCE((SELECT max(n) FROM (SELECT count(*) AS n FROM graph_artist_tag tag "
    "WHERE tag.artist_key = seed.artist_key AND tag.provider = ANY(:tag_providers) "
    f"AND {child_row_fresh('tag', TAGS_DUE)} GROUP BY tag.provider) "
    "per_provider), 0) >= :min_tags AS has_enough_tags "
    "FROM (SELECT candidate.artist_key, max(candidate.artist_name) AS artist_name FROM ("
    "SELECT artist_key, artist_name, COALESCE(playcount, 0) AS weight FROM personalization_signal "
    "WHERE user_id = :user_id AND kind = 'top_artist' "
    "UNION ALL "
    "SELECT artist.name_normalized, artist.name_normalized, count(*) FROM listen "
    "JOIN track ON track.id = listen.track_id "
    "JOIN track live ON live.id = COALESCE(track.merged_into_id, track.id) "
    "JOIN artist ON artist.id = live.primary_artist_id "
    "WHERE listen.user_id = :user_id AND CAST(:use_history AS boolean) "
    "GROUP BY artist.name_normalized"
    ") candidate GROUP BY candidate.artist_key ORDER BY max(candidate.weight) DESC, candidate.artist_key "
    "LIMIT :seed_count) seed"
)
# Truncado al día. Basta para el LRU de la purga y evita que un JOIN por igualdad con `evaluated_at`
# agrupe las semillas de un usuario; además sólo escribe cuando cambia el día.
_TOUCH_SEEDS = text(
    "UPDATE graph_artist SET last_used_at = date_trunc('day', CAST(:now AS timestamptz)) "
    "WHERE artist_key = ANY(:keys) AND last_used_at < date_trunc('day', CAST(:now AS timestamptz))"
)
_WRITE_READINESS = text(
    "UPDATE personalization_readiness SET engine_state = :engine_state, "
    "coverage = :coverage, dimensions = CAST(:dimensions AS jsonb), "
    "below_threshold_evals = :below_evals, "
    "initial_sweep_done_at = COALESCE(initial_sweep_done_at, CASE WHEN :sweep_done THEN CAST(:now AS timestamptz) END), "
    "evaluated_at = :now, next_eval_at = :next_eval_at WHERE user_id = :user_id"
)


@dataclass(frozen=True, slots=True)
class _Seeds:
    keys: list[str]
    names: dict[str, str]
    probed: int
    pending_keys: frozenset[str]
    with_similars: int
    with_tags: int


class PostgresReadinessEvaluator:
    def __init__(
        self,
        engine: AsyncEngine,
        config: ReadinessConfig = ReadinessConfig(),
        *,
        lastfm_key_configured: Callable[[], bool] = _lastfm_key_configured,
    ) -> None:
        self._engine = engine
        self._config = config
        self._lastfm_key_configured = lastfm_key_configured

    async def evaluate_if_due(
        self, user_id: UUID, now: datetime, *, reads_made: bool = False, stalled_seeds: frozenset[str] = frozenset()
    ) -> ReadinessResult | None:
        """Evalúa si `next_eval_at` venció o, hasta el barrido inicial, si el turno hizo llamadas.

        `stalled_seeds`: semillas con fallos repetidos; ya no se esperan para dar el barrido por hecho.
        """
        return await self.evaluate(user_id, now, force=False, reads_made=reads_made, stalled_seeds=stalled_seeds)

    async def evaluate(
        self,
        user_id: UUID,
        now: datetime,
        *,
        force: bool = True,
        reads_made: bool = False,
        stalled_seeds: frozenset[str] = frozenset(),
    ) -> ReadinessResult | None:
        """Evalúa y guarda. `None`: sin fila de readiness, o no vencida (y sin `force`). No exige vínculo con Last.fm."""
        async with self._engine.begin() as connection:
            # Las claves de personalización van primero: la evaluación escribe readiness y puede pedir la demanda inicial.
            await acquire_personalization_instance_gate(connection, exclusive=False)
            await acquire_personalization_user_lock(connection, user_id)
            await connection.execute(_LOCK_LINK, {"user_id": user_id})  # sólo el orden de cerrojos; el vínculo es opcional
            row = (await connection.execute(_LOCK_READINESS, {"user_id": user_id})).mappings().first()
            if row is None:
                return None
            sweep_pending = row["initial_sweep_done_at"] is None
            if not force and row["next_eval_at"] > now and not (reads_made and sweep_pending):
                return None
            seeds = await self._read_seeds(connection, user_id)
            inputs = await self._read_inputs(connection, user_id, now, seeds, row)
            result = evaluate_readiness(inputs, self._config)
            sweep_done = not sweep_pending or initial_sweep_done(
                await self._sweep_facts(connection, user_id, seeds, stalled_seeds)
            )
            await self._write(connection, user_id, now, result, seeds, sweep_done, len(seeds.pending_keys))
            if result.engine_state == "ready" and row["engine_state"] != "ready":
                await request_initial_on(connection, user_id)  # cruzar a `ready` deja la demanda inicial
            await publish_state(connection, user_id)  # el único camino que escribe y avisa
        logger.info(
            "readiness.evaluated user=%s engine=%s published=%s reason=%s artists=%d seeds=%d",
            user_id,
            result.engine_state,
            result.published_state,
            result.reason_code,
            len(inputs.artists),
            len(seeds.keys),
        )
        return result

    async def seed_counts(self, user_id: UUID) -> tuple[int, int, int]:
        """Semillas seleccionadas, con suficientes similares y con suficientes etiquetas. Sólo lectura."""
        async with self._engine.connect() as connection:
            seeds = await self._read_seeds(connection, user_id)
        return len(seeds.keys), seeds.with_similars, seeds.with_tags

    async def _read_seeds(self, connection: AsyncConnection, user_id: UUID) -> _Seeds:
        use_history = (await connection.execute(_SELECT_SETTING, {"user_id": user_id})).scalar_one_or_none()
        access = graph_provider_access(
            await read_graph_inputs(connection, lastfm_key_configured=self._lastfm_key_configured())
        )
        rows = (
            await connection.execute(
                _SELECT_SEEDS,
                {
                    "user_id": user_id,
                    "use_history": True if use_history is None else use_history,
                    "similar_providers": list(access.readable[SIMILAR_ARTISTS]),
                    "tag_providers": list(access.readable[ARTIST_TAGS]),
                    "fetch_similar_providers": list(access.fetchable[SIMILAR_ARTISTS]),
                    "fetch_tag_providers": list(access.fetchable[ARTIST_TAGS]),
                    "min_similar": MIN_SIMILAR_ARTISTS,
                    "min_tags": MIN_ARTIST_TAGS,
                    "seed_count": self._config.seed_probe_count,
                    **GRACE_PARAMS,
                },
            )
        ).mappings().all()
        return _Seeds(
            [row["artist_key"] for row in rows],
            {row["artist_key"]: row["artist_name"] for row in rows},
            sum(1 for row in rows if row["is_probed"]),
            frozenset(row["artist_key"] for row in rows if row["is_pending"]),
            sum(1 for row in rows if row["has_enough_similar"]),
            sum(1 for row in rows if row["has_enough_tags"]),
        )

    async def _sweep_facts(
        self, connection: AsyncConnection, user_id: UUID, seeds: _Seeds, stalled_seeds: frozenset[str]
    ) -> SweepFacts:
        has_link = (await connection.execute(_SELECT_HAS_LINK, {"user_id": user_id})).scalar_one()
        # Sin vínculo no hay nada que esperar de Last.fm.
        top_artists_read = True
        if has_link:
            top_artist_signals_read = (
                await connection.execute(_SELECT_TOP_ARTISTS_READ, {"user_id": user_id})
            ).scalar_one()
            top_artists_read = top_artist_signals_read >= 2
        # Una semilla estancada cuenta como sondeada. Puede contar de más si ya estaba sondeada (fallo sólo en
        # uno de sus dos tipos); entonces el barrido se da por hecho algo antes, nunca se queda sin cerrar.
        probed = min(len(seeds.keys), seeds.probed + len(stalled_seeds.intersection(seeds.keys)))
        return SweepFacts(top_artists_read, len(seeds.keys), probed)

    async def _read_inputs(
        self, connection: AsyncConnection, user_id: UUID, now: datetime, seeds: _Seeds, readiness_row: Mapping[str, Any]
    ) -> ReadinessInputs:
        params = {"user_id": user_id}
        use_history = (await connection.execute(_SELECT_SETTING, params)).scalar_one_or_none()
        use_history = True if use_history is None else use_history
        overall: dict[str, int] = {}
        month: dict[str, int] = {}
        for row in (await connection.execute(_SELECT_TOP_ARTISTS, params)).mappings():
            target = month if row["period"] == "1month" else overall
            target[row["artist_key"]] = max(target.get(row["artist_key"], 0), row["playcount"])
        recent = {
            row["artist_key"]: row["playcount"]
            for row in (await connection.execute(_SELECT_RECENT_ARTISTS, params)).mappings()
        }
        loved = [(row["artist_key"], row["title_key"]) for row in (await connection.execute(_SELECT_LOVED, params)).mappings()]
        likes = [(row["artist_key"], row["title_key"]) for row in (await connection.execute(_SELECT_LIKES, params)).mappings()]
        explicit = union_explicit(loved, likes)
        followed = {row["artist_key"] for row in (await connection.execute(_SELECT_FOLLOWED, params)).mappings()}
        followed.update(
            normalize_name(row["name"]) for row in (await connection.execute(_SELECT_FOLLOWED_EXTERNAL, params)).mappings()
        )
        local_listens: dict[str, int] = {}
        local_30d = 0
        if use_history:  # apagado: `listen` ni se lee; la función también lo ignora
            local_listens = {
                row["artist_key"]: row["listens"]
                for row in (await connection.execute(_SELECT_LOCAL_LISTENS, params)).mappings()
            }
            local_30d = (await connection.execute(_SELECT_LOCAL_30D, {**params, "since": now - LOCAL_WINDOW})).scalar_one()
        recent_total = (await connection.execute(_SELECT_RECENT_TOTAL, params)).scalar_one_or_none()
        has_signal = (await connection.execute(_SELECT_HAS_SIGNAL, params)).scalar_one()
        return ReadinessInputs(
            is_linked=True,  # el vínculo ya no condiciona el motor: lo local basta
            has_lastfm_signal=has_signal or bool(local_listens),  # «señal» incluye el historial propio
            use_listening_history=use_history,
            artists=merge_artist_counts(
                overall=overall,
                month=month,
                recent_30d=recent,
                local_listens=local_listens,
                explicit=explicit,
                followed=followed,
            ),
            explicit_items=len(explicit),
            lastfm_recent_total=recent_total if recent_total is not None else sum(recent.values()),
            local_listens_30d=local_30d,
            seeds_with_enough_similars=seeds.with_similars,
            seeds_with_enough_tags=seeds.with_tags,
            distinct_seed_artists=len(seeds.keys),
            previous_engine_state=None if readiness_row["evaluated_at"] is None else readiness_row["engine_state"],
            previous_below_threshold_evals=readiness_row["below_threshold_evals"],
            has_published_mix=await has_published_mix(connection, user_id),
        )

    async def _write(
        self,
        connection: AsyncConnection,
        user_id: UUID,
        now: datetime,
        result: ReadinessResult,
        seeds: _Seeds,
        sweep_done: bool,
        pending_seeds: int,
    ) -> None:
        dimensions = {
            "dimensions": {
                item.name: {"observed": item.observed, "target": item.target, "score": item.score, "weight": item.weight}
                for item in result.dimensions
            },
            "failed_prerequisites": list(result.failed_prerequisites),
        }
        await connection.execute(
            _WRITE_READINESS,
            {
                "user_id": user_id,
                "engine_state": result.engine_state,
                "coverage": result.coverage,
                "dimensions": json.dumps(dimensions),
                "below_evals": result.below_threshold_evals,
                "sweep_done": sweep_done,
                "now": now,
                "next_eval_at": next_eval_at(
                    now, seeds_pending=has_pending_seeds(result.engine_state, pending=pending_seeds)
                ),
            },
        )
        if seeds.keys:
            # Primera sentencia sobre `graph_artist` de la transacción, en el mismo orden que la demanda del pool.
            await lock_artist_keys(connection, seeds.keys)
            await connection.execute(_TOUCH_SEEDS, {"now": now, "keys": seeds.keys})
            # El grafo de ListenBrainz no depende de ningún usuario: las semillas con MBID quedan pendientes
            # para el lector. Las filas pendientes (estados NULL, sin hijas) no cuentan en ninguna cobertura.
            await request_artist_rows(connection, seeds.names)
