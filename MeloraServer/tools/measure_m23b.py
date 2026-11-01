"""Mediciones S0 de M23b (spec docs/specifications/m23b-generation.md §15 y §15.1). Lo ejecuta el owner a mano.

SOLO LEE. La conexión a la base se abre en modo solo lectura (`default_transaction_read_only`) y, antes de
medir, el guion comprueba que un DELETE falla; si no falla, aborta. No crea `match_resolution`, ni `DownloadJob`,
ni materializa pistas: para YouTube Music usa `rank_candidates` + `decide` (DM-39), nunca `resolve_queued`.

Rol y contenedor: `api`, rol `melora_owner` (`Settings.owner_database_url`, el mismo que usa
`melora personalization show`). El rol `melora_app` de `api` solo tiene SELECT(user_id) sobre las señales y
`melora_worker` no recibe aquí su contraseña. Que el rol sea el propietario es aceptable porque la sesión es de
solo lectura.

Qué imprime: recuentos, tamaños y medias. La única excepción son los nombres de las etiquetas de la medición 6.
Nunca nombres de artistas ni de canciones, ni la clave de API, ni el token ni la sesión de Last.fm. No guarda nada
en disco. Last.fm: 1 llamada por segundo. YouTube Music: 1 cada 5 s. No llama a `user.*`, así que no necesita el
usuario de Last.fm.

Ejecución (PowerShell, desde MeloraServer):

    docker compose -f docker-compose.yml -f docker-compose.dev.yml cp tools/measure_m23b.py api:/tmp/measure_m23b.py
    docker compose -f docker-compose.yml -f docker-compose.dev.yml exec api python /tmp/measure_m23b.py --user joel

`--solo <n>` repite una medición suelta (la 7 hay que repetirla a los 7 días). Las 3 y 4 salen de las mismas
resoluciones, así que `--solo 3` y `--solo 4` hacen lo mismo.
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import logging
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

BASE_URL = "https://ws.audioscrobbler.com/2.0/"
REQUEST_TIMEOUT = 15.0
LASTFM_INTERVAL_SECONDS = 1.0
YTM_INTERVAL_SECONDS = 5.0
DEFAULT_TOTAL_LIMIT_SECONDS = 3 * 3600
ALL_MEASUREMENTS = (1, 2, 3, 4, 5, 6, 7)
#: Last.fm: errores que merecen un único reintento (8 operación fallida, 11 servicio fuera, 16 temporal, 29 límite).
RETRYABLE_LASTFM_ERRORS = frozenset({8, 11, 16, 29})
LASTFM_RETRIES = 1
#: Igual que FULL_SEED_COUNT de artist_graph.py: semillas de un usuario con el motor activo.
SEED_LIMIT = 25
PAIRS_PER_CASE = 50
MAX_SIMILAR_SEED_CALLS = 260
TOP_TRACKS_SAMPLE_ARTISTS = 10
AFFINITY_THRESHOLDS = (0.15, 0.25, 0.35)
MATCH_FLOORS = (0.10, 0.25, 0.46)
DAILY_AFFINITY = 0.25
DAILY_MIN_SEEDS = 3
DAILY_MIN_SHARE = 0.10
DAILY_MAX_GROUPS = 6
MIN_SIMILARS_TO_GROUP = 5
TAG_FILL_TAGS = 3
TAG_FILL_DENYLIST = frozenset({"seen live"})
ABORT_AFTER_CONSECUTIVE_TRANSIENT = 5
ENOUGH_ROWS = 10
MAX_UNKNOWN_AGE_SHARE = 0.5
# Criterio de §15.1 (SUPOSICIÓN): proporciones mínimas de canciones con >= 10 filas.
CRITERION_GLOBAL = 0.70
CRITERION_PER_SOURCE = 0.50

_LIVE = re.compile(r"\b(live|en vivo|en directo|unplugged)\b", re.IGNORECASE)
_REMASTER = re.compile(r"\bremaster(ed)?\b", re.IGNORECASE)
_FEAT = re.compile(r"\b(feat|ft|featuring)\b\.?", re.IGNORECASE)
_OTHER = re.compile(r"\b(acoustic|ac[uú]stic[oa]|karaoke|demo|instrumental|radio edit|remix|reprise)\b", re.IGNORECASE)
_MARKERS = (("directo", _LIVE), ("remaster", _REMASTER), ("otro", _OTHER), ("feat", _FEAT))


class DeadlineReached(Exception):
    """Se agotó --limite-total-segundos."""


# --------------------------------------------------------------------------------------------------
# Lógica pura: sin red, sin base de datos.
# --------------------------------------------------------------------------------------------------


def pct(part: int, whole: int) -> str:
    return "n/a" if whole == 0 else f"{round(100 * part / whole)}%"


def mean(values: Sequence[float]) -> str:
    return "n/a" if not values else f"{sum(values) / len(values):.1f}"


def title_markers(title: str) -> frozenset[str]:
    """Categorías de marcador del título: directo, remaster, otro (acústica, karaoke, remix...), feat."""
    return frozenset(name for name, pattern in _MARKERS if pattern.search(title))


def looks_unwanted_for_deep_cuts(title: str) -> bool:
    """«Parece directo, remaster o similar» (§3.5): cualquier marcador salvo `feat`."""
    return bool(title_markers(title) - {"feat"})


def year_band(year: int | None) -> str:
    if year is None:
        return "desconocida"
    if year < 2015:
        return "antes de 2015"
    if year < 2020:
        return "2015-2019"
    return "2020 en adelante"


def pick_evenly(items: Sequence[Any], count: int) -> list[Any]:
    """`count` elementos repartidos de principio a fin (el primero y el último incluidos si count >= 2)."""
    if count <= 0 or not items:
        return []
    if count >= len(items):
        return list(items)
    if count == 1:
        return [items[0]]
    step = (len(items) - 1) / (count - 1)
    indexes = sorted({round(i * step) for i in range(count)})
    return [items[i] for i in indexes]


def pick_big_medium_small(items: Sequence[Any]) -> list[Any]:
    """El primero, el del medio y el último de una lista ya ordenada de mayor a menor."""
    if not items:
        return []
    return [items[0], *([items[len(items) // 2]] if len(items) > 2 else []), *([items[-1]] if len(items) > 1 else [])]


@dataclass(frozen=True, slots=True)
class Seed:
    key: str
    weight: float


def affinity(a: str, b: str, graph: Mapping[str, Mapping[str, float]]) -> float:
    """§3.3: max(match(a→b), match(b→a), jaccard(similares(a)+a, similares(b)+b))."""
    similar_a = graph.get(a, {})
    similar_b = graph.get(b, {})
    left = set(similar_a) | {a}
    right = set(similar_b) | {b}
    jaccard = len(left & right) / len(left | right)
    return max(similar_a.get(b, 0.0), similar_b.get(a, 0.0), jaccard)


def _mean_affinity(key: str, members: Iterable[str], graph: Mapping[str, Mapping[str, float]]) -> float:
    scores = [affinity(key, member, graph) for member in members]
    return sum(scores) / len(scores)


@dataclass(frozen=True, slots=True)
class Grouping:
    raw_groups: int
    clear_groups: int
    final_sizes: tuple[int, ...]
    members: tuple[tuple[str, ...], ...]
    seeds_without_graph: int


def group_seeds(
    seeds: Sequence[Seed],
    graph: Mapping[str, Mapping[str, float]],
    threshold: float,
    *,
    min_seeds: int = DAILY_MIN_SEEDS,
    min_share: float = DAILY_MIN_SHARE,
    max_groups: int = DAILY_MAX_GROUPS,
) -> Grouping:
    """Agrupación voraz con enlace medio de §3.3."""
    weight_of = {seed.key: seed.weight for seed in seeds}
    total_weight = sum(weight_of.values())
    eligible = sorted(
        (seed for seed in seeds if len(graph.get(seed.key, {})) >= MIN_SIMILARS_TO_GROUP),
        key=lambda seed: (-seed.weight, seed.key),
    )
    groups: list[list[str]] = []
    for seed in eligible:
        scored = [(_mean_affinity(seed.key, group, graph), index) for index, group in enumerate(groups)]
        best = max(scored, key=lambda item: (item[0], -item[1]), default=None)
        if best is not None and best[0] >= threshold:
            groups[best[1]].append(seed.key)
        else:
            groups.append([seed.key])

    def group_weight(group: Sequence[str]) -> float:
        return sum(weight_of[key] for key in group)

    clear = [
        group
        for group in groups
        if len(group) >= min_seeds and total_weight > 0 and group_weight(group) >= min_share * total_weight
    ]
    clear.sort(key=lambda group: (-group_weight(group), group[0]))
    kept = [list(group) for group in clear[:max_groups]]
    placed = {key for group in kept for key in group}
    leftovers = [seed.key for seed in seeds if seed.key not in placed]
    if not kept:
        kept = [[seed.key for seed in seeds]] if seeds else []
    else:
        for key in leftovers:
            scored = [(_mean_affinity(key, group, graph), -index) for index, group in enumerate(kept)]
            kept[-max(scored)[1]].append(key)
    return Grouping(
        raw_groups=len(groups),
        clear_groups=len(clear),
        final_sizes=tuple(len(group) for group in kept),
        members=tuple(tuple(group) for group in kept),
        seeds_without_graph=sum(1 for seed in seeds if not graph.get(seed.key)),
    )


def similar_counts(
    seeds: Sequence[Seed],
    graph: Mapping[str, Mapping[str, float]],
    known_artists: set[str],
    floor: float,
) -> tuple[int, int]:
    """(artistas similares distintos con match >= suelo, de ellos los que el usuario no conoce)."""
    distinct = {
        similar for seed in seeds for similar, match in graph.get(seed.key, {}).items() if match >= floor
    }
    return len(distinct), len(distinct - known_artists)


def choose_tags(
    seed_weights: Mapping[str, float],
    artist_tags: Mapping[str, Mapping[str, tuple[str, int]]],
    *,
    count: int = TAG_FILL_TAGS,
    denylist: frozenset[str] = TAG_FILL_DENYLIST,
) -> list[tuple[str, float]]:
    """§3.6: las `count` etiquetas con mayor Σ count(s,t)·peso(s). Devuelve (nombre, puntuación)."""
    scores: dict[str, float] = {}
    names: dict[str, str] = {}
    for seed, weight in seed_weights.items():
        for tag_key, (tag_name, tag_count) in artist_tags.get(seed, {}).items():
            if tag_key in denylist or tag_name.lower() in denylist:
                continue
            scores[tag_key] = scores.get(tag_key, 0.0) + tag_count * weight
            names[tag_key] = tag_name
    best = sorted(scores, key=lambda key: (-scores[key], key))[:count]
    return [(names[key], scores[key]) for key in best]


def top_tags_unfiltered(
    seed_weights: Mapping[str, float], artist_tags: Mapping[str, Mapping[str, tuple[str, int]]], count: int = 6
) -> list[str]:
    return [name for name, _ in choose_tags(seed_weights, artist_tags, count=count, denylist=frozenset())]


# ---- Last.fm: lectura de respuestas --------------------------------------------------------------


def as_list(value: Any) -> list[dict]:
    """Last.fm a veces devuelve un único elemento como objeto en vez de lista."""
    if value is None:
        return []
    if isinstance(value, dict):
        return [value]
    return [item for item in value if isinstance(item, dict)]


def rows_of(payload: Any, container: str, inner: str) -> list[dict]:
    block = payload.get(container) if isinstance(payload, dict) else None
    return as_list(block.get(inner)) if isinstance(block, dict) else []


def total_of(payload: Any, container: str) -> str:
    block = payload.get(container) if isinstance(payload, dict) else None
    attr = block.get("@attr") if isinstance(block, dict) else None
    return str(attr.get("total")) if isinstance(attr, dict) and "total" in attr else "-"


def key_names(items: list[dict]) -> str:
    names: list[str] = []
    for item in items:
        for key in item:
            if key not in names:
                names.append(key)
    return ",".join(names) or "-"


def mbid_percent(items: list[dict]) -> str:
    filled = sum(1 for item in items if isinstance(item.get("mbid"), str) and item["mbid"])
    return pct(filled, len(items))


def rows_with_duration(items: list[dict]) -> int:
    """Filas cuyo `duration` es un número > 0 (Last.fm lo manda como texto)."""
    count = 0
    for row in items:
        try:
            count += int(row.get("duration") or 0) > 0
        except (TypeError, ValueError):
            continue
    return count


def has_rank(items: list[dict]) -> bool:
    return any(isinstance(item.get("@attr"), dict) and "rank" in item["@attr"] for item in items)


def similar_pairs(payload: Any) -> list[tuple[str, str]]:
    """(artista, título) de cada fila de track.getSimilar."""
    pairs: list[tuple[str, str]] = []
    for row in rows_of(payload, "similartracks", "track"):
        artist = row.get("artist")
        name = artist.get("name") if isinstance(artist, dict) else artist
        title = row.get("name")
        if isinstance(name, str) and isinstance(title, str) and name and title:
            pairs.append((name, title))
    return pairs


@dataclass(frozen=True, slots=True)
class Reply:
    http_status: int | None
    payload: Any

    @property
    def error_code(self) -> int | None:
        if isinstance(self.payload, dict) and "error" in self.payload:
            code = self.payload["error"]
            return code if isinstance(code, int) else -1
        return None

    @property
    def is_error(self) -> bool:
        return self.error_code is not None or self.http_status != 200


# ---- Tallies de resolución (3 y 4) y de track.getSimilar (7) -------------------------------------


@dataclass(frozen=True, slots=True)
class ResolveSample:
    case: str
    state: str  # caso A: resolución con la duración de Last.fm si la hay
    top_band: str
    provider_calls: int
    duration_kind: str = ""  # con | vacia | error
    a_degradations: tuple[str, ...] = ()
    b_verdict: str = ""  # aceptado | empate | no (caso B: sin duración); "" si no hubo ranking
    b_duration_diff_s: int | None = None  # |duración de Last.fm - duración del mejor candidato de B|


LASTFM_DURATION_WITH = "con"
LASTFM_DURATION_EMPTY = "vacia"
LASTFM_DURATION_ERROR = "error"
B_ACCEPTED = "aceptado"
B_TIE = "empate"
B_REJECTED = "no"


def lastfm_duration(reply: Reply | None) -> tuple[str, int | None]:
    """Clasifica la respuesta de track.getInfo: (con|vacia|error, segundos). `track.duration` viene en ms."""
    if reply is None or reply.is_error:
        return LASTFM_DURATION_ERROR, None
    track = reply.payload.get("track") if isinstance(reply.payload, dict) else None
    if not isinstance(track, dict):
        return LASTFM_DURATION_ERROR, None
    try:
        milliseconds = int(track.get("duration") or 0)
    except (TypeError, ValueError):
        return LASTFM_DURATION_EMPTY, None
    if milliseconds <= 0:
        return LASTFM_DURATION_EMPTY, None
    return LASTFM_DURATION_WITH, round(milliseconds / 1000)


def rule_b_verdict(ranked: Sequence[Any], weights: Any) -> str:
    """Regla estricta del caso B (sin duración) sobre el mejor candidato de `ranked`. Pura.

    Acepta si: título exacto, artistas completos, audio oficial y como única degradación DURATION_UNKNOWN.
    Si además el segundo empata en puntuación con el mejor, es `empate` y no cuenta como aceptado."""
    from melora.matching.models import Degradation

    if not ranked:
        return B_REJECTED
    best = ranked[0]
    passes = (
        best.breakdown.title_core == weights.title_core_exact
        and best.breakdown.artists == weights.artists_full
        and best.breakdown.video_type == weights.official_audio
        and tuple(best.degradations) == (Degradation.DURATION_UNKNOWN.value,)
    )
    if not passes:
        return B_REJECTED
    if len(ranked) > 1 and ranked[1].score == best.score:
        return B_TIE
    return B_ACCEPTED


def tally_resolutions(samples: Sequence[ResolveSample], case: str, *, exact_s: int, tolerated_s: int) -> list[str]:
    own = [sample for sample in samples if sample.case == case]
    states = Counter(sample.state for sample in own)
    bands = Counter(sample.top_band for sample in own)
    transient = states.get("transient_failure", 0)
    valid_samples = [sample for sample in own if sample.state != "transient_failure"]
    valid = len(valid_samples)
    auto = states.get("resolved_auto", 0)
    high = bands.get("high", 0)
    calls = [sample.provider_calls for sample in own]
    durations = Counter(sample.duration_kind for sample in own)
    with_duration = [sample for sample in valid_samples if sample.duration_kind == LASTFM_DURATION_WITH]
    auto_with_duration = sum(1 for sample in with_duration if sample.state == "resolved_auto")
    degradations = Counter(code for sample in valid_samples for code in sample.a_degradations)
    verdicts = Counter(sample.b_verdict for sample in valid_samples)
    accepted = [sample for sample in valid_samples if sample.b_verdict == B_ACCEPTED]
    comparable = [sample for sample in accepted if sample.duration_kind == LASTFM_DURATION_WITH and sample.b_duration_diff_s is not None]
    over_exact = sum(1 for sample in comparable if sample.b_duration_diff_s > exact_s)
    over_tolerated = sum(1 for sample in comparable if sample.b_duration_diff_s > tolerated_s)
    lines = [
        f"  [{case}] resoluciones={len(own)} fallos_transitorios={transient} (H se calcula sobre {valid})",
        "    salida: " + (", ".join(f"{state}={n}" for state, n in sorted(states.items())) or "-"),
        "    banda del mejor candidato: " + (", ".join(f"{band}={n}" for band, n in sorted(bands.items())) or "-"),
        f"    duración de Last.fm (track.getInfo): con={durations.get(LASTFM_DURATION_WITH, 0)} "
        f"vacía={durations.get(LASTFM_DURATION_EMPTY, 0)} error={durations.get(LASTFM_DURATION_ERROR, 0)}",
        f"    A: H_A(resuelta en automático)={pct(auto, valid)} H(mejor en banda Alta)={pct(high, valid)}",
        f"    A: H_A sólo con duración de Last.fm={pct(auto_with_duration, len(with_duration))} (válidos con duración={len(with_duration)})",
        "    A: degradaciones del mejor candidato: "
        + (", ".join(f"{code}={n}" for code, n in sorted(degradations.items())) or "ninguna"),
        f"    B (sin duración, regla estricta): H_B={pct(len(accepted), valid)} aceptados={len(accepted)} "
        f"empate={verdicts.get(B_TIE, 0)} (sobre {valid} válidos)",
        f"    B error aproximado (aceptados con duración de Last.fm, n={len(comparable)}): "
        f"difieren más de {exact_s} s={over_exact} más de {tolerated_s} s={over_tolerated}",
        f"    llamadas reales a YouTube Music por resolución: media={mean(calls)} máx={max(calls) if calls else 'n/a'}",
    ]
    return lines


@dataclass(frozen=True, slots=True)
class SimilarOutcome:
    source: str  # top_track | loved
    kind: str  # rich | few | empty | error
    rows: int
    markers: frozenset[str]
    year: str


def classify_similar(reply: Reply | None, rows: int) -> str:
    if reply is None or reply.is_error:
        return "error"
    if rows >= ENOUGH_ROWS:
        return "rich"
    return "few" if rows > 0 else "empty"


def tally_similar(outcomes: Sequence[SimilarOutcome]) -> list[str]:
    lines: list[str] = []
    per_source: dict[str, float] = {}
    for source in ("top_track", "loved"):
        own = [o for o in outcomes if o.source == source]
        kinds = Counter(o.kind for o in own)
        answered = [o.rows for o in own if o.kind != "error"]
        empties = [o for o in own if o.kind == "empty"]
        ages = Counter(o.year for o in empties)
        markers = Counter(marker for o in empties for marker in o.markers)
        with_marker = sum(1 for o in empties if o.markers)
        unknown_share = ages.get("desconocida", 0) / len(empties) if empties else 0.0
        per_source[source] = kinds.get("rich", 0) / len(own) if own else 0.0
        lines += [
            f"  [{source}] total={len(own)} con>=10={kinds.get('rich', 0)} con1-9={kinds.get('few', 0)} "
            f"vacías_200={kinds.get('empty', 0)} error={kinds.get('error', 0)} media_filas={mean(answered)}",
            "    edad de las vacías: " + (", ".join(f"{band}={n}" for band, n in sorted(ages.items())) or "-"),
            "    "
            + (
                "CONCLUSIÓN SOBRE LA EDAD: NO (desconocida pasa del 50 %)"
                if unknown_share > MAX_UNKNOWN_AGE_SHARE
                else "edad: concluible (desconocida <= 50 %)"
            ),
            f"    vacías con marcador en el título: {with_marker}/{len(empties)} "
            + "("
            + ", ".join(f"{name}={markers.get(name, 0)}" for name in ("directo", "remaster", "feat", "otro"))
            + ")",
        ]
    distinct_total = len(outcomes)
    rich_total = sum(1 for o in outcomes if o.kind == "rich")
    global_share = rich_total / distinct_total if distinct_total else 0.0
    lines += [
        f"  porcentaje con >=10 filas, global={pct(rich_total, distinct_total)} "
        f"(top_track={round(100 * per_source['top_track'])}%, loved={round(100 * per_source['loved'])}%)",
        f"  criterio 1 (global >= 70 %): {'CUMPLE' if global_share >= CRITERION_GLOBAL else 'NO CUMPLE'}",
        "  criterio 2 (cada fuente >= 50 %): "
        + ("CUMPLE" if all(share >= CRITERION_PER_SOURCE for share in per_source.values()) else "NO CUMPLE"),
        "  criterio 3: repetir con --solo 7 a los 7 días o más y comparar el porcentaje global (no puede caer >10 puntos)",
    ]
    return lines


# --------------------------------------------------------------------------------------------------
# Datos de entrada
# --------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ArtistSignal:
    key: str
    name: str
    playcount: int


@dataclass(frozen=True, slots=True)
class TrackSignal:
    artist_key: str
    title_key: str
    artist_name: str
    title: str


@dataclass(slots=True)
class Snapshot:
    top_artists: list[ArtistSignal] = field(default_factory=list)
    top_tracks: list[TrackSignal] = field(default_factory=list)
    loved: list[TrackSignal] = field(default_factory=list)
    known_artists: set[str] = field(default_factory=set)
    known_tracks: set[tuple[str, str]] = field(default_factory=set)
    similar: dict[str, dict[str, float]] = field(default_factory=dict)
    similar_names: dict[str, str] = field(default_factory=dict)
    tags: dict[str, dict[str, tuple[str, int]]] = field(default_factory=dict)

    @property
    def seeds(self) -> list[Seed]:
        return [Seed(artist.key, float(artist.playcount)) for artist in self.top_artists[:SEED_LIMIT]]


class LastFmSource:
    """Contrato mínimo de lo que usan las mediciones. Lo implementan `LastFmClient` y los dobles de prueba."""

    errors: Counter[str]

    async def get(self, method: str, **params: Any) -> Reply | None:  # pragma: no cover - interfaz
        raise NotImplementedError


class LastFmClient(LastFmSource):
    """Solo GET sin firma ni sesión. Respeta el intervalo, reintenta poco y cuenta los errores por tipo."""

    def __init__(
        self,
        http: Any,
        api_key: str,
        *,
        sleep: Callable[[float], Awaitable[None]],
        clock: Callable[[], float],
        interval: float = LASTFM_INTERVAL_SECONDS,
        deadline: float | None = None,
    ) -> None:
        self._http = http
        self._api_key = api_key
        self._sleep = sleep
        self._clock = clock
        self._interval = interval
        self._deadline = deadline
        self._last: float | None = None
        self._cache: dict[tuple, Reply | None] = {}
        self.errors = Counter()
        self.calls = 0

    async def get(self, method: str, **params: Any) -> Reply | None:
        key = (method, tuple(sorted(params.items())))
        if key not in self._cache:
            self._cache[key] = await self._fetch(method, params)
        return self._cache[key]

    async def _fetch(self, method: str, params: dict[str, Any]) -> Reply | None:
        reply: Reply | None = None
        for attempt in range(LASTFM_RETRIES + 1):
            await self._pace()
            reply = await self._once(method, params)
            retryable = reply is None or reply.http_status is None or reply.http_status >= 500 or (
                reply.error_code in RETRYABLE_LASTFM_ERRORS
            )
            if not retryable or attempt == LASTFM_RETRIES:
                break
            await self._sleep(2 * self._interval)
        return reply

    async def _pace(self) -> None:
        if self._deadline is not None and self._clock() >= self._deadline:
            raise DeadlineReached
        if self._last is not None:
            wait = self._interval - (self._clock() - self._last)
            if wait > 0:
                await self._sleep(wait)
        self._last = self._clock()

    async def _once(self, method: str, params: dict[str, Any]) -> Reply | None:
        import httpx

        query = {"method": method, "api_key": self._api_key, "format": "json", **params}
        self.calls += 1
        try:
            response = await self._http.get(BASE_URL, params=query, timeout=REQUEST_TIMEOUT)
        except httpx.HTTPError as exc:
            self.errors[f"red:{type(exc).__name__}"] += 1
            return None
        try:
            payload = response.json()
        except ValueError:
            payload = None
        reply = Reply(response.status_code, payload)
        if reply.error_code is not None:
            self.errors[f"lastfm:{reply.error_code}"] += 1
        elif response.status_code != 200:
            self.errors[f"http:{response.status_code}"] += 1
        return reply


@dataclass(slots=True)
class Deps:
    snapshot: Snapshot
    lastfm: LastFmSource
    resolve: Callable[[str, str, str, int | None], Awaitable[ResolveSample]]
    years: Callable[[Sequence[tuple[str, str]]], Awaitable[dict[tuple[str, str], int | None]]]
    out: Callable[[str], None]
    current_database: str = "?"


# --------------------------------------------------------------------------------------------------
# Mediciones
# --------------------------------------------------------------------------------------------------


async def _top_tracks(deps: Deps, name: str) -> tuple[Reply | None, list[dict]]:
    reply = await deps.lastfm.get("artist.getTopTracks", artist=name, limit=50, autocorrect=1)
    return reply, rows_of(reply.payload if reply else None, "toptracks", "track")


def _status(reply: Reply | None) -> str:
    if reply is None:
        return "sin respuesta"
    error = reply.error_code
    return f"HTTP {reply.http_status} error={'-' if error is None else error}"


async def measure_1(deps: Deps) -> list[str]:
    artists = deps.snapshot.top_artists
    lines = ["M1 artist.getTopTracks limit=50 autocorrect=1: forma en artista grande, medio y pequeño"]
    for label, artist in zip(("grande", "medio", "pequeño"), pick_big_medium_small(artists)):
        reply, rows = await _top_tracks(deps, artist.name)
        lines.append(
            f"  {label} (playcount={artist.playcount}): {_status(reply)} filas={len(rows)} "
            f"total={total_of(reply.payload if reply else None, 'toptracks')} claves={key_names(rows)} "
            f"mbid={mbid_percent(rows)} rank_en_@attr={has_rank(rows)}"
        )
    return lines


async def measure_2(deps: Deps) -> list[str]:
    artists = pick_evenly(deps.snapshot.top_artists, TOP_TRACKS_SAMPLE_ARTISTS)
    lines = [f"M2 filas y títulos de los puestos 11-50 en {len(artists)} artistas repartidos por su lista"]
    short = answered = tail = flagged = 0
    categories: Counter[str] = Counter()
    for artist in artists:
        reply, rows = await _top_tracks(deps, artist.name)
        if reply is None or reply.is_error:
            continue
        answered += 1
        short += len(rows) < 50
        for row in rows[10:50]:
            title = row.get("name") if isinstance(row.get("name"), str) else ""
            tail += 1
            markers = title_markers(title)
            categories.update(markers)
            flagged += looks_unwanted_for_deep_cuts(title)
    lines += [
        f"  artistas respondidos={answered} con menos de 50 filas={short}",
        f"  títulos 11-50 examinados={tail}; directo/remaster/similar={flagged} ({pct(flagged, tail)})",
        "  por categoría: " + ", ".join(f"{name}={categories.get(name, 0)}" for name in ("directo", "remaster", "otro", "feat")),
    ]
    return lines


def _target_names(pairs: Sequence[TrackSignal]) -> list[tuple[str, str]]:
    return [(pair.artist_name, pair.title) for pair in pairs]


async def similar_tracks_of(deps: Deps, seed: TrackSignal, *, limit: int = 20) -> tuple[Reply | None, list[tuple[str, str]]]:
    reply = await deps.lastfm.get("track.getSimilar", artist=seed.artist_name, track=seed.title, limit=limit)
    return reply, similar_pairs(reply.payload if reply else None)


ADJACENT_MATCH_FLOOR = 0.25
ADJACENT_TRACKS_PER_ARTIST = 2
ADJACENT_TOP_TRACKS = 10


def adjacent_candidates(snapshot: Snapshot, floor: float = ADJACENT_MATCH_FLOOR) -> list[str]:
    """Artistas similares de las semillas con match >= suelo que el usuario no conoce, de mayor a menor match (§3.4)."""
    best: dict[str, float] = {}
    for similars in snapshot.similar.values():
        for key, match in similars.items():
            if match >= floor and key not in snapshot.known_artists and key in snapshot.similar_names:
                best[key] = max(best.get(key, 0.0), match)
    return sorted(best, key=lambda key: (-best[key], key))


async def pick_adjacent_unheard(deps: Deps, wanted: int) -> list[tuple[str, str]]:
    """El material de Discovery (§3.4): de artistas adyacentes no conocidos, hasta 2 de sus 10 primeras de
    artist.getTopTracks que el usuario no tenga. No usa track.getSimilar."""
    from melora.catalog.normalization import normalize_name, normalize_title

    snapshot = deps.snapshot
    found: list[tuple[str, str]] = []
    for key in pick_evenly(adjacent_candidates(snapshot), wanted):
        name = snapshot.similar_names[key]
        reply = await deps.lastfm.get("artist.getTopTracks", artist=name, limit=ADJACENT_TOP_TRACKS, autocorrect=1)
        taken = 0
        for row in rows_of(reply.payload if reply else None, "toptracks", "track")[:ADJACENT_TOP_TRACKS]:
            title = row.get("name")
            if not isinstance(title, str) or (normalize_name(name), normalize_title(title)) in snapshot.known_tracks:
                continue
            found.append((name, title))
            taken += 1
            if taken == ADJACENT_TRACKS_PER_ARTIST or len(found) >= wanted:
                break
        if len(found) >= wanted:
            break
    return found


async def measure_3_and_4(deps: Deps, pairs_per_case: int = PAIRS_PER_CASE) -> list[str]:
    from melora.matching.settings import MatchingSettings

    duration_limits = MatchingSettings().duration
    snapshot = deps.snapshot
    own = pick_evenly(_target_names(snapshot.top_tracks), pairs_per_case)
    cases = [("top_track", own)]
    unheard = await pick_adjacent_unheard(deps, pairs_per_case)
    cases.append(("adyacentes_no_escuchadas", unheard))
    lines = ["M3 y M4 resolución contra YouTube Music (rank_candidates + decide; sin materializar ni escribir)"]
    samples: list[ResolveSample] = []
    for case, pairs in cases:
        consecutive_transient = 0
        for done, (artist, title) in enumerate(pairs, start=1):
            info = await deps.lastfm.get("track.getInfo", artist=artist, track=title)
            duration_kind, duration_s = lastfm_duration(info)
            sample = await deps.resolve(case, artist, title, duration_s)
            samples.append(replace(sample, duration_kind=duration_kind))
            consecutive_transient = consecutive_transient + 1 if sample.state == "transient_failure" else 0
            if done % 10 == 0:
                deps.out(f"  ... {case}: {done}/{len(pairs)}")
            if consecutive_transient >= ABORT_AFTER_CONSECUTIVE_TRANSIENT:
                lines.append(f"  [{case}] PARADO tras {consecutive_transient} fallos transitorios seguidos")
                break
        lines += tally_resolutions(samples, case, exact_s=duration_limits.exact_s, tolerated_s=duration_limits.tolerated_s)
    calls = [sample.provider_calls for sample in samples]
    lines.append(f"M4 llamadas por resolución, todas: media={mean(calls)} máx={max(calls) if calls else 'n/a'}")
    return lines


async def measure_5(deps: Deps) -> list[str]:
    snapshot = deps.snapshot
    seeds = snapshot.seeds
    lines = [
        f"M5 tamaños con sus señales: semillas={len(seeds)} "
        f"sin_grafo={sum(1 for seed in seeds if not snapshot.similar.get(seed.key))}"
    ]
    for threshold in AFFINITY_THRESHOLDS:
        grouping = group_seeds(seeds, snapshot.similar, threshold)
        lines.append(
            f"  afinidad {threshold:.2f}: grupos_voraces={grouping.raw_groups} claros={grouping.clear_groups} "
            f"Daily_finales={len(grouping.final_sizes)} tamaños={list(grouping.final_sizes)}"
        )
    for floor in MATCH_FLOORS:
        distinct, unknown = similar_counts(seeds, snapshot.similar, snapshot.known_artists, floor)
        lines.append(f"  suelo {floor:.2f}: similares_distintos={distinct} de_ellos_no_conocidos={unknown}")
    return lines


async def measure_6(deps: Deps) -> list[str]:
    snapshot = deps.snapshot
    seeds = snapshot.seeds
    grouping = group_seeds(seeds, snapshot.similar, DAILY_AFFINITY)
    weight_of = {seed.key: seed.weight for seed in seeds}
    lines = [f"M6 etiquetas de §3.6 por grupo Daily (afinidad {DAILY_AFFINITY}) y tag.getTopTracks limit=50"]
    queried: dict[str, str] = {}
    for number, members in enumerate(grouping.members, start=1):
        group_weights = {key: weight_of[key] for key in members}
        chosen = choose_tags(group_weights, snapshot.tags)
        lines.append(f"  grupo {number} ({len(members)} semillas) etiquetas elegidas: {[name for name, _ in chosen] or 'ninguna'}")
        lines.append(f"    primeras sin denylist: {top_tags_unfiltered(group_weights, snapshot.tags)}")
        for name, _ in chosen:
            if name not in queried:
                reply = await deps.lastfm.get("tag.getTopTracks", tag=name, limit=50)
                rows = rows_of(reply.payload if reply else None, "tracks", "track")
                queried[name] = (
                    f"{_status(reply)} filas={len(rows)} claves={key_names(rows)} "
                    f"mbid={mbid_percent(rows)} rank_en_@attr={has_rank(rows)} con_duration={rows_with_duration(rows)}"
                )
            lines.append(f"    tag.getTopTracks[{name}]: {queried[name]}")
    return lines


async def measure_7(deps: Deps, max_calls: int = MAX_SIMILAR_SEED_CALLS) -> list[str]:
    snapshot = deps.snapshot
    distinct: dict[tuple[str, str], TrackSignal] = {}
    sources: dict[tuple[str, str], set[str]] = {}
    for source, tracks in (("top_track", snapshot.top_tracks), ("loved", snapshot.loved)):
        for track in tracks:
            identity = (track.artist_key, track.title_key)
            distinct.setdefault(identity, track)
            sources.setdefault(identity, set()).add(source)
    ordered = list(distinct)[:max_calls]
    lines = [f"M7 track.getSimilar limit=20 sin autocorrect: canciones distintas={len(distinct)} consultadas={len(ordered)}"]
    raw: list[tuple[tuple[str, str], str, int, Reply | None]] = []
    for identity in ordered:
        reply, pairs = await similar_tracks_of(deps, distinct[identity])
        kind = classify_similar(reply, len(pairs))
        raw.append((identity, kind, len(pairs), reply))
    empties = [identity for identity, kind, _, _ in raw if kind == "empty"]
    try:
        years = await deps.years(empties)
    except Exception as exc:  # noqa: BLE001 - se cuenta como edad desconocida y se dice
        lines.append(f"  cruce con el catálogo FALLÓ ({type(exc).__name__}); edades = desconocida")
        years = {}
    outcomes = [
        SimilarOutcome(source, kind, rows, title_markers(distinct[identity].title), year_band(years.get(identity)))
        for identity, kind, rows, _ in raw
        for source in sorted(sources[identity])
    ]
    return lines + tally_similar(outcomes)


MEASUREMENTS: dict[int, Callable[[Deps], Awaitable[list[str]]]] = {
    1: measure_1,
    2: measure_2,
    3: measure_3_and_4,
    5: measure_5,
    6: measure_6,
    7: measure_7,
}


def plan(solo: int | None) -> list[int]:
    """Qué funciones se ejecutan. 4 sale de las mismas resoluciones que 3."""
    if solo is None:
        return [1, 2, 3, 5, 6, 7]
    return [3 if solo == 4 else solo]


async def run_all(deps: Deps, solo: int | None) -> int:
    summary: list[str] = []
    failures = 0
    stopped = False
    for number in plan(solo):
        try:
            lines = await MEASUREMENTS[number](deps)
        except DeadlineReached:
            lines = [f"M{number} PARADO: límite total de tiempo alcanzado"]
            stopped = True
        except Exception as exc:  # noqa: BLE001 - un traceback podría arrastrar datos de la petición
            lines = [f"M{number} FALLÓ ({type(exc).__name__}); se sigue con la siguiente"]
            failures += 1
        for line in lines:
            deps.out(line)
        summary += lines
        if stopped:
            break
    errors = getattr(deps.lastfm, "errors", Counter())
    summary.append("Errores de Last.fm: " + (", ".join(f"{k}={v}" for k, v in sorted(errors.items())) or "ninguno"))
    deps.out("")
    deps.out("RESUMEN (copiar y pegar)")
    deps.out(f"base={deps.current_database} solo={solo if solo is not None else 'todas'}")
    for line in summary:
        deps.out(line)
    return 3 if stopped else (1 if failures else 0)


# --------------------------------------------------------------------------------------------------
# Entradas reales: base de datos de solo lectura, Last.fm y YouTube Music
# --------------------------------------------------------------------------------------------------

_SELECT_SIGNALS = (
    "SELECT kind, artist_key, title_key, artist_name, title, COALESCE(playcount, 0) AS playcount, event_at "
    "FROM personalization_signal WHERE user_id = :user_id "
    "AND kind IN ('top_artist', 'top_track', 'loved', 'recent_artist', 'recent_track')"
)
_SELECT_SIMILAR = 'SELECT artist_key, similar_key, similar_name, "match" FROM lastfm_similar_artist WHERE artist_key = ANY(:keys)'
_SELECT_TAGS = "SELECT artist_key, tag_key, tag_name, weight FROM lastfm_artist_tag WHERE artist_key = ANY(:keys)"
_SELECT_YEARS = (
    "SELECT k.a AS artist_key, k.t AS title_key, MIN(COALESCE(album.release_year, EXTRACT(YEAR FROM album.release_date)::smallint))::int AS year "
    "FROM unnest(CAST(:artists AS text[]), CAST(:titles AS text[])) AS k(a, t) "
    "JOIN artist ON artist.name_normalized = k.a "
    "JOIN track ON track.primary_artist_id = artist.id AND track.title_normalized = k.t "
    "JOIN album_track ON album_track.track_id = track.id "
    "JOIN album ON album.id = album_track.album_id "
    "GROUP BY k.a, k.t"
)


def build_snapshot(signal_rows: Sequence[Mapping[str, Any]]) -> Snapshot:
    """Convierte filas de `personalization_signal` en el Snapshot (sin grafo). Pura."""
    snapshot = Snapshot()
    artist_playcount: dict[str, tuple[int, str]] = {}
    track_playcount: dict[tuple[str, str], tuple[int, TrackSignal]] = {}
    loved: dict[tuple[str, str], tuple[Any, TrackSignal]] = {}
    for row in signal_rows:
        kind, artist_key = row["kind"], row["artist_key"]
        if kind in ("top_artist", "recent_artist"):
            snapshot.known_artists.add(artist_key)
        if kind == "top_artist":
            best = artist_playcount.get(artist_key, (-1, ""))
            if row["playcount"] > best[0]:
                artist_playcount[artist_key] = (row["playcount"], row["artist_name"])
            continue
        if kind == "recent_artist":
            continue
        identity = (artist_key, row["title_key"])
        snapshot.known_tracks.add(identity)
        snapshot.known_artists.add(artist_key)
        if row["title"] is None:
            continue
        signal = TrackSignal(artist_key, row["title_key"], row["artist_name"], row["title"])
        if kind == "top_track" and row["playcount"] > track_playcount.get(identity, (-1, signal))[0]:
            track_playcount[identity] = (row["playcount"], signal)
        elif kind == "loved":
            loved[identity] = (row["event_at"], signal)
    snapshot.top_artists = [
        ArtistSignal(key, name, count)
        for key, (count, name) in sorted(artist_playcount.items(), key=lambda item: (-item[1][0], item[0]))
    ]
    snapshot.top_tracks = [signal for _, signal in sorted(track_playcount.values(), key=lambda item: -item[0])]
    snapshot.loved = [
        signal
        for _, signal in sorted(loved.values(), key=lambda item: item[0].timestamp() if item[0] else 0.0, reverse=True)
    ]
    return snapshot


async def _load_snapshot(engine: Any, user_id: Any) -> Snapshot:
    from sqlalchemy import text

    async with engine.connect() as connection:
        rows = (await connection.execute(text(_SELECT_SIGNALS), {"user_id": user_id})).mappings().all()
        snapshot = build_snapshot(rows)
        keys = [artist.key for artist in snapshot.top_artists[:SEED_LIMIT]]
        for row in (await connection.execute(text(_SELECT_SIMILAR), {"keys": keys})).mappings():
            snapshot.similar.setdefault(row["artist_key"], {})[row["similar_key"]] = float(row["match"])
            snapshot.similar_names[row["similar_key"]] = row["similar_name"]
        for row in (await connection.execute(text(_SELECT_TAGS), {"keys": keys})).mappings():
            snapshot.tags.setdefault(row["artist_key"], {})[row["tag_key"]] = (row["tag_name"], int(row["weight"]))
    return snapshot


async def _years(engine: Any, pairs: Sequence[tuple[str, str]]) -> dict[tuple[str, str], int | None]:
    from sqlalchemy import text

    if not pairs:
        return {}
    async with engine.connect() as connection:
        result = await connection.execute(
            text(_SELECT_YEARS), {"artists": [a for a, _ in pairs], "titles": [t for _, t in pairs]}
        )
        return {(row["artist_key"], row["title_key"]): row["year"] for row in result.mappings()}


async def assert_read_only(engine: Any) -> str:
    """Comprueba la base y que un DELETE (que no borraría nada) falla. Si no falla, la sesión no es de solo lectura."""
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    async with engine.connect() as connection:
        name = (await connection.execute(text("SELECT current_database()"))).scalar_one()
        try:
            await connection.execute(text("DELETE FROM personalization_signal WHERE false"))
        except DBAPIError:
            return str(name)
    raise RuntimeError("la conexión NO es de solo lectura: se aborta sin medir")


class CountingThrottledProvider:
    """Envuelve el proveedor de YouTube Music: una llamada cada `interval` s y las cuenta por resolución."""

    def __init__(self, inner: Any, *, interval: float, sleep: Callable[[float], Awaitable[None]], clock: Callable[[], float]):
        self._inner = inner
        self._interval = interval
        self._sleep = sleep
        self._clock = clock
        self._last: float | None = None
        self.calls = 0
        # Memoria por argumentos: la misma llamada con la misma consulta no se repite ni se cuenta (A y B
        # buscan lo mismo). Sólo guarda respuestas; un error no se memoriza.
        self._memory: dict[tuple[str, str, str], Any] = {}

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self._inner, name)
        if not inspect.iscoroutinefunction(attribute):
            return attribute

        async def wrapped(*args: Any, **kwargs: Any) -> Any:
            key = (name, repr(args), repr(sorted(kwargs.items())))
            if key in self._memory:
                return self._memory[key]
            result = await self._throttled_call(attribute, args, kwargs)
            self._memory[key] = result
            return result

        return wrapped

    async def _throttled_call(self, attribute: Callable[..., Awaitable[Any]], args: tuple, kwargs: dict) -> Any:
        if self._last is not None:
            wait = self._interval - (self._clock() - self._last)
            if wait > 0:
                await self._sleep(wait)
        self._last = self._clock()
        self.calls += 1
        return await attribute(*args, **kwargs)


def build_resolver(
    provider: Any, *, interval: float, sleep: Callable[[float], Awaitable[None]], clock: Callable[[], float]
) -> Callable[[str, str, str, int | None], Awaitable[ResolveSample]]:
    from melora.matching.models import MatchTarget
    from melora.matching.resolver import Ranking, decide, rank_candidates
    from melora.matching.settings import MatchingSettings

    settings = MatchingSettings()
    counting = CountingThrottledProvider(provider, interval=interval, sleep=sleep, clock=clock)

    async def resolve(case: str, artist: str, title: str, duration_s: int | None) -> ResolveSample:
        before = counting.calls
        # Caso A: con la duración de Last.fm si la hay.
        with_duration = await rank_candidates(MatchTarget(title=title, artists=(artist,), duration_s=duration_s), counting, settings)
        if not isinstance(with_duration, Ranking):
            return ResolveSample(case, with_duration.state.value, "ninguna", counting.calls - before)
        resolution = decide(with_duration, settings)
        best = with_duration.ranked[0] if with_duration.ranked else None
        # Caso B: sin duración. Si A ya la llevaba vacía es la misma búsqueda y sale de la memoria.
        without_duration = await rank_candidates(MatchTarget(title=title, artists=(artist,)), counting, settings)
        if not isinstance(without_duration, Ranking):
            return ResolveSample(case, without_duration.state.value, "ninguna", counting.calls - before)
        best_b = without_duration.ranked[0] if without_duration.ranked else None
        diff = (
            abs(duration_s - best_b.candidate.duration_s)
            if duration_s is not None and best_b is not None and best_b.candidate.duration_s is not None
            else None
        )
        return ResolveSample(
            case,
            resolution.state.value,
            best.band.value if best else "ninguna",
            counting.calls - before,
            a_degradations=tuple(best.degradations) if best else (),
            b_verdict=rule_b_verdict(without_duration.ranked, settings.weights),
            b_duration_diff_s=diff,
        )

    return resolve


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Mediciones S0 de M23b (solo lectura)")
    parser.add_argument("--user", required=True, help="usuario de Melora (p. ej. joel)")
    parser.add_argument("--solo", type=int, choices=ALL_MEASUREMENTS, help="repite una sola medición")
    parser.add_argument("--limite-total-segundos", type=int, default=DEFAULT_TOTAL_LIMIT_SECONDS)
    parser.add_argument("--pares", type=int, default=PAIRS_PER_CASE, help="pares por caso en la medición 3")
    return parser.parse_args(argv)


async def main_async(args: argparse.Namespace, out: Callable[[str], None]) -> int:
    import httpx
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from melora.lastfm.personalization_commands import find_user_id
    from melora.platform.config import load_settings
    from melora.providers.factory import build_catalog_provider

    api_key = os.environ.get("MELORA_LASTFM_API_KEY", "")
    if not api_key:
        out("RECHAZADO: falta MELORA_LASTFM_API_KEY en el entorno del contenedor")
        return 2
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    settings = load_settings()
    engine = create_async_engine(
        settings.owner_database_url,
        poolclass=NullPool,
        hide_parameters=True,
        connect_args={"server_settings": {"default_transaction_read_only": "on"}},
    )
    started = time.monotonic()
    try:
        database = await assert_read_only(engine)
        out(f"Base: {database} (solo lectura comprobada)")
        user_id = await find_user_id(engine, args.user)
        if user_id is None:
            out("RECHAZADO: no existe ese usuario de Melora")
            return 2
        snapshot = await _load_snapshot(engine, user_id)
        out(
            f"Señales: artistas={len(snapshot.top_artists)} top_track={len(snapshot.top_tracks)} "
            f"loved={len(snapshot.loved)} con_grafo={len(snapshot.similar)}"
        )
        async with httpx.AsyncClient(follow_redirects=False) as http:
            lastfm = LastFmClient(
                http, api_key, sleep=asyncio.sleep, clock=time.monotonic, deadline=started + args.limite_total_segundos
            )
            needs_ytm = args.solo in (None, 3, 4)
            resolver = (
                build_resolver(build_catalog_provider(), interval=YTM_INTERVAL_SECONDS, sleep=asyncio.sleep, clock=time.monotonic)
                if needs_ytm
                else _no_resolver
            )
            deps = Deps(snapshot, lastfm, resolver, lambda pairs: _years(engine, pairs), out, database)
            return await run_all(deps, args.solo)
    finally:
        await engine.dispose()


async def _no_resolver(case: str, artist: str, title: str, duration_s: int | None) -> ResolveSample:  # pragma: no cover - no se usa
    raise RuntimeError("esta ejecución no resuelve contra YouTube Music")


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        return asyncio.run(main_async(args, print))
    except Exception as exc:  # noqa: BLE001 - un traceback podría imprimir datos de conexión o de la petición
        print(f"ERROR inesperado del guion ({type(exc).__name__}); no se imprime el detalle")
        return 1


if __name__ == "__main__":
    sys.exit(main())
