"""Mediciones de LECTURA de Last.fm (M23, R1-R8). Lo ejecuta el owner a mano.

Las pruebas nunca tocan la red (ver tests/unit/test_measure_lastfm_reads.py). Sólo GET, sin sesión
ni firma: ningún método usado necesita `sk` ni `api_sig`, y no se escribe nada en ningún perfil.
Única excepción: R8 hace un POST de artist.getSimilar, también sin firma ni `sk` (DM-5). R8 imprime
árboles de claves y tipos de `user.*` y de `artist.*`, nunca valores (salvo números de paginación).

Qué imprime: sólo formas (código HTTP, código de error de Last.fm, recuentos, mín/máx de `match`,
porcentajes de `mbid`, nombres de claves y de cabeceras) y los nombres de las pistas/artistas FIJOS
del guion. Nunca la clave de API, la URL de la petición, el --usuario, el `message` de un error ni
nombres de lo que escucha el usuario: de `user.*` sólo formas y recuentos.

El guion no toca la base de datos, no abre `.env`, no lee la entrada estándar, hace como máximo una
petición por segundo y se corta solo a los --limite-total-segundos.

Ejecución (PowerShell, desde MeloraServer). La imagen NO incluye `tools/`, así que hay que copiarlo:

    docker compose -f docker-compose.yml -f docker-compose.dev.yml cp tools/measure_lastfm_reads.py api:/tmp/measure_lastfm_reads.py
    docker compose -f docker-compose.yml -f docker-compose.dev.yml exec api python /tmp/measure_lastfm_reads.py --usuario <usuario de last.fm>

Opciones: --pasos R1,R3 (subconjunto; por defecto todos), --solo-privado (repite sólo R6, para ver
qué código da un perfil en privado), --limite-total-segundos N (por defecto 240).
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from collections.abc import Callable, Mapping
from typing import Any

import httpx

BASE_URL = "https://ws.audioscrobbler.com/2.0/"
REQUEST_TIMEOUT = 15.0
MIN_INTERVAL_SECONDS = 1.0
DEFAULT_TOTAL_LIMIT_SECONDS = 240
ALL_STEPS = ("R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8")
POST_ALLOWED_METHODS = frozenset({"artist.getSimilar"})
# Únicas claves de @attr cuyo valor numérico se imprime en los árboles de forma (paginación).
PAGINATION_KEYS = frozenset({"page", "perPage", "totalPages", "total"})
THIRTY_DAYS_SECONDS = 30 * 24 * 3600
MISSPELLED_ARTIST = "led zepelin"
INTERESTING_HEADERS = ("cache-control", "expires", "age", "etag", "last-modified", "retry-after")

# (grupo, artista, pista): 4 por grupo.
SIMILAR_TRACKS: tuple[tuple[str, str, str], ...] = (
    ("70-80", "AC/DC", "Back in Black"),
    ("70-80", "Led Zeppelin", "Stairway to Heaven"),
    ("70-80", "Queen", "Bohemian Rhapsody"),
    ("70-80", "Michael Jackson", "Billie Jean"),
    ("90-2000", "Nirvana", "Smells Like Teen Spirit"),
    ("90-2000", "Radiohead", "Creep"),
    ("90-2000", "Avantasia", "The Scarecrow"),
    ("90-2000", "Eminem", "Lose Yourself"),
    ("2010", "Adele", "Rolling in the Deep"),
    ("2010", "Daft Punk", "Get Lucky"),
    ("2010", "Majestica", "Power Train"),
    ("2010", "Imagine Dragons", "Radioactive"),
    ("2020-2026", "The Weeknd", "Blinding Lights"),
    ("2020-2026", "Dua Lipa", "Levitating"),
    ("2020-2026", "Harry Styles", "As It Was"),
    ("2020-2026", "Billie Eilish", "bad guy"),
)
UNKNOWN_ARTIST = "Zzqx Inexistente Melora Ñandú"
UNKNOWN_TRACK = "Zzqx Pista Inexistente Melora"
TOP_TRACKS_ARTIST = "Led Zeppelin"
TAG_NAME = "power metal"


class DeadlineReached(Exception):
    """Se agotó --limite-total-segundos."""


class Reply:
    def __init__(self, http_status: int | None, payload: Any, headers: Mapping[str, str]) -> None:
        self.http_status = http_status
        self.payload = payload
        self.headers = headers

    @property
    def error_code(self) -> int | str | None:
        if isinstance(self.payload, dict) and "error" in self.payload:
            return self.payload["error"]
        return None


def as_list(value: Any) -> list[dict]:
    """Last.fm a veces devuelve un único elemento como objeto en vez de lista."""
    if value is None:
        return []
    if isinstance(value, dict):
        return [value]
    return [item for item in value if isinstance(item, dict)]


def extract_items(payload: Any) -> tuple[list[dict], str | None]:
    """(elementos, @attr.total) del primer contenedor de la respuesta: {contenedor: {lista, @attr}}."""
    if not isinstance(payload, dict):
        return [], None
    for key, container in payload.items():
        if key == "error" or not isinstance(container, dict):
            continue
        attr = container.get("@attr")
        total = attr.get("total") if isinstance(attr, dict) else None
        items: list[dict] = []
        for inner_key, inner in container.items():
            if inner_key != "@attr":
                items = as_list(inner)
                break
        return items, None if total is None else str(total)
    return [], None


def mbid_percent(items: list[dict]) -> str:
    if not items:
        return "n/a"
    filled = sum(1 for item in items if isinstance(item.get("mbid"), str) and item["mbid"])
    return f"{round(100 * filled / len(items))}%"


def match_range(items: list[dict]) -> str:
    values: list[float] = []
    for item in items:
        try:
            values.append(float(item["match"]))
        except (KeyError, TypeError, ValueError):
            continue
    return f"{min(values):g}..{max(values):g}" if values else "n/a"


def has_image_url(item: dict) -> bool:
    images = item.get("image")
    return any(isinstance(image, dict) and image.get("#text") for image in as_list(images))


def key_names(items: list[dict]) -> str:
    names: list[str] = []
    for item in items:
        for key in item:
            if key not in names:
                names.append(key)
    return ",".join(names) or "-"


class Reader:
    def __init__(
        self,
        http: httpx.Client,
        api_key: str,
        *,
        out: Callable[[str], None],
        sleep: Callable[[float], None],
        clock: Callable[[], float],
        total_limit: float,
    ) -> None:
        self._http = http
        self._api_key = api_key
        self._out = out
        self._sleep = sleep
        self._clock = clock
        self._started = clock()
        self._total_limit = total_limit
        self._last_request: float | None = None
        self.first_headers: dict[str, Mapping[str, str]] = {}

    def get(self, method: str, **params: Any) -> Reply | None:
        """Una petición GET. Devuelve None si falló (ya impreso, sin detalle) para que el paso siga."""
        return self._send(method, params, post=False)

    def post_unsigned(self, method: str, **params: Any) -> Reply | None:
        """El único POST del guion (R8, DM-5): lectura sin firma ni sesión, con los parámetros en el cuerpo."""
        if method not in POST_ALLOWED_METHODS or "sk" in params or "api_sig" in params:
            raise ValueError("POST no permitido")
        return self._send(method, params, post=True)

    def _send(self, method: str, params: dict[str, Any], *, post: bool) -> Reply | None:
        if self._clock() - self._started >= self._total_limit:
            raise DeadlineReached
        if self._last_request is not None:
            wait = MIN_INTERVAL_SECONDS - (self._clock() - self._last_request)
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()
        query = {"method": method, "api_key": self._api_key, "format": "json", **params}
        try:
            if post:
                response = self._http.post(BASE_URL, data=query, timeout=REQUEST_TIMEOUT)
            else:
                response = self._http.get(BASE_URL, params=query, timeout=REQUEST_TIMEOUT)
        except httpx.HTTPError as exc:
            self._out(f"  {method}: FALLO de red ({type(exc).__name__})")
            return None
        try:
            payload = response.json()
        except ValueError:
            payload = None
        self.first_headers.setdefault(method, response.headers)
        return Reply(response.status_code, payload, response.headers)


def _status(reply: Reply) -> str:
    error = reply.error_code
    return f"HTTP {reply.http_status} error={'-' if error is None else error}"


def run_r1(reader: Reader, out: Callable[[str], None]) -> None:
    out("R1 track.getSimilar por década (limit=50)")
    empties: dict[str, int] = {}
    for group, artist, track in SIMILAR_TRACKS:
        reply = reader.get("track.getSimilar", artist=artist, track=track, limit=50)
        if reply is None:
            continue
        items, _ = extract_items(reply.payload)
        if not items:
            empties[group] = empties.get(group, 0) + 1
        out(
            f"  [{group}] {artist} · {track}: {_status(reply)} n={len(items)} "
            f"match={match_range(items)} mbid={mbid_percent(items)}"
        )
    out("  vacíos por grupo: " + (", ".join(f"{g}={n}" for g, n in empties.items()) or "ninguno"))


def run_r2(reader: Reader, out: Callable[[str], None]) -> None:
    out("R2 artist.getSimilar (limit=50)")
    artists = list(dict.fromkeys(artist for _, artist, _ in SIMILAR_TRACKS))[:8]
    for artist in artists:
        reply = reader.get("artist.getSimilar", artist=artist, limit=50)
        if reply is None:
            continue
        items, _ = extract_items(reply.payload)
        with_image = sum(1 for item in items if has_image_url(item))
        out(
            f"  {artist}: {_status(reply)} n={len(items)} match={match_range(items)} "
            f"mbid={mbid_percent(items)} image_con_url={with_image}/{len(items)}"
        )


def run_r3(reader: Reader, out: Callable[[str], None]) -> None:
    out(f"R3 límites de artist.getTopTracks ({TOP_TRACKS_ARTIST})")
    for limit, page in ((50, None), (200, None), (1000, None), (2000, None), (50, 50)):
        params: dict[str, Any] = {"artist": TOP_TRACKS_ARTIST, "limit": limit}
        if page is not None:
            params["page"] = page
        reply = reader.get("artist.getTopTracks", **params)
        if reply is None:
            continue
        items, total = extract_items(reply.payload)
        out(
            f"  limit={limit}{'' if page is None else f' page={page}'}: {_status(reply)} "
            f"n={len(items)} total={total} mbid={mbid_percent(items)}"
        )


def run_r4(reader: Reader, out: Callable[[str], None]) -> None:
    out("R4 etiquetas")
    calls = (
        ("artist.getTopTags", {"artist": TOP_TRACKS_ARTIST}),
        ("tag.getTopTracks", {"tag": TAG_NAME, "limit": 50}),
    )
    for method, params in calls:
        reply = reader.get(method, **params)
        if reply is None:
            continue
        items, _ = extract_items(reply.payload)
        has_count = any("count" in item for item in items)
        out(f"  {method}: {_status(reply)} n={len(items)} claves={key_names(items)} count={has_count}")


def run_r5(reader: Reader, out: Callable[[str], None]) -> None:
    out("R5 desconocidos")
    calls = (
        ("track.getSimilar", {"artist": UNKNOWN_ARTIST, "track": UNKNOWN_TRACK, "limit": 50}),
        ("artist.getTopTracks", {"artist": UNKNOWN_ARTIST, "limit": 50}),
    )
    for method, params in calls:
        reply = reader.get(method, **params)
        if reply is None:
            continue
        items, _ = extract_items(reply.payload)
        out(f"  {method}: {_status(reply)} n={len(items)}")


def _user_calls() -> tuple[tuple[str, str, dict[str, Any]], ...]:
    return (
        ("user.getTopArtists", "overall", {"period": "overall", "limit": 1000}),
        ("user.getTopArtists", "3month", {"period": "3month", "limit": 1000}),
        ("user.getTopArtists", "7day", {"period": "7day", "limit": 1000}),
        ("user.getTopTracks", "1month", {"period": "1month", "limit": 1000}),
        ("user.getRecentTracks", "limit=200", {"limit": 200}),
        ("user.getRecentTracks", "limit=1000", {"limit": 1000}),
        ("user.getLovedTracks", "limit=1000", {"limit": 1000}),
        ("user.getTopTags", "-", {}),
        ("user.getInfo", "-", {}),
    )


def run_r6(reader: Reader, out: Callable[[str], None], user: str) -> None:
    out("R6 lecturas user.*")
    for method, label, params in _user_calls():
        reply = reader.get(method, user=user, **params)
        if reply is None:
            continue
        head = f"  {method} [{label}]: {_status(reply)}"
        if method == "user.getInfo":
            container = reply.payload.get("user") if isinstance(reply.payload, dict) else None
            keys = ",".join(container) if isinstance(container, dict) else "-"
            out(f"{head} claves={keys}")
            continue
        items, total = extract_items(reply.payload)
        out(f"{head} n={len(items)} total={total} claves={key_names(items)} mbid={mbid_percent(items)}")


def run_r7(reader: Reader, out: Callable[[str], None], user: str | None) -> None:
    out("R7 cabeceras (una vez por método)")
    calls: list[tuple[str, dict[str, Any]]] = [
        ("track.getSimilar", {"artist": "AC/DC", "track": "Back in Black", "limit": 5}),
        ("artist.getSimilar", {"artist": "AC/DC", "limit": 5}),
        ("artist.getTopTracks", {"artist": "AC/DC", "limit": 5}),
        ("artist.getTopTags", {"artist": "AC/DC"}),
        ("tag.getTopTracks", {"tag": TAG_NAME, "limit": 5}),
    ]
    if user:
        calls.append(("user.getInfo", {"user": user}))
    for method, params in calls:
        reply = reader.get(method, **params)
        if reply is None:
            continue
        names = ",".join(sorted(name.lower() for name in reply.headers))
        values = " ".join(f"{name}={reply.headers[name]!r}" for name in INTERESTING_HEADERS if name in reply.headers)
        out(f"  {method}: {_status(reply)} cabeceras={names}")
        out(f"    valores: {values or '-'}")


def _scalar_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str(numérica)" if value.strip().lstrip("-").replace(".", "", 1).isdigit() else "str"
    return type(value).__name__


def shape_lines(value: Any, label: str, depth: int = 0, *, in_attr: bool = False) -> list[str]:
    """Árbol de claves y tipos del primer elemento de cada lista. Nunca imprime valores, salvo los
    números de paginación de @attr (page, perPage, totalPages, total)."""
    pad = "  " * depth
    if isinstance(value, dict):
        lines = [f"{pad}{label}: dict"]
        for key, inner in value.items():
            lines += shape_lines(inner, str(key), depth + 1, in_attr=(label == "@attr"))
        return lines
    if isinstance(value, list):
        lines = [f"{pad}{label}: list[{len(value)}]"]
        if value:
            lines += shape_lines(value[0], "[0]", depth + 1)
        return lines
    kind = _scalar_type(value)
    if in_attr and label in PAGINATION_KEYS and kind in ("int", "str(numérica)"):
        kind = f"{kind} = {value}"
    return [f"{pad}{label}: {kind}"]


def _attr_of(payload: Any) -> dict:
    """@attr del primer contenedor de la respuesta."""
    if isinstance(payload, dict):
        for key, container in payload.items():
            if key != "error" and isinstance(container, dict) and isinstance(container.get("@attr"), dict):
                return container["@attr"]
    return {}


def _inner_value(payload: Any) -> Any:
    """Lo que hay bajo la clave de la lista (objeto o lista), sin normalizar."""
    if isinstance(payload, dict):
        for key, container in payload.items():
            if key == "error" or not isinstance(container, dict):
                continue
            for inner_key, inner in container.items():
                if inner_key != "@attr":
                    return inner
    return None


def run_r8(reader: Reader, out: Callable[[str], None], user: str) -> None:
    out("R8 formas sin valores, from, autocorrect, objeto suelto, POST sin firma")
    out(" 1) formas")
    shape_calls: tuple[tuple[str, dict[str, Any]], ...] = (
        ("user.getTopArtists", {"user": user, "period": "overall"}),
        ("user.getTopTracks", {"user": user, "period": "1month"}),
        ("user.getRecentTracks", {"user": user, "limit": 5}),
        ("user.getLovedTracks", {"user": user, "limit": 5}),
        ("artist.getSimilar", {"artist": TOP_TRACKS_ARTIST, "limit": 5}),
        ("artist.getTopTags", {"artist": TOP_TRACKS_ARTIST, "limit": 5}),
    )
    for method, params in shape_calls:
        reply = reader.get(method, **params)
        if reply is None:
            continue
        out(f"  {method}: {_status(reply)}")
        for line in shape_lines(reply.payload, "respuesta", 2):
            out(line)

    out(" 2) user.getRecentTracks con from=hace 30 días, limit=200")
    reply = reader.get("user.getRecentTracks", user=user, limit=200, **{"from": int(time.time()) - THIRTY_DAYS_SECONDS})
    if reply is not None:
        items, total = extract_items(reply.payload)
        attr = items[0].get("@attr") if items else None
        nowplaying = isinstance(attr, dict) and "nowplaying" in attr
        out(f"  {_status(reply)} n={len(items)} total={total} nowplaying_en_primero={nowplaying}")

    out(f" 3) autocorrect con nombre mal escrito ({MISSPELLED_ARTIST})")
    for method in ("artist.getSimilar", "artist.getTopTags"):
        for autocorrect in (1, 0):
            reply = reader.get(method, artist=MISSPELLED_ARTIST, autocorrect=autocorrect, limit=5)
            if reply is None:
                continue
            items, _ = extract_items(reply.payload)
            corrected = _attr_of(reply.payload).get("artist")
            differs = isinstance(corrected, str) and corrected != MISSPELLED_ARTIST
            shown = corrected if isinstance(corrected, str) else "-"
            out(f"  {method} autocorrect={autocorrect}: {_status(reply)} n={len(items)} attr.artist_difiere={differs} attr.artist={shown}")

    out(" 4) limit=1: ¿objeto suelto o lista?")
    for method, params in (
        ("artist.getTopTags", {"artist": TOP_TRACKS_ARTIST, "limit": 1}),
        ("user.getLovedTracks", {"user": user, "limit": 1}),
    ):
        reply = reader.get(method, **params)
        if reply is None:
            continue
        inner = _inner_value(reply.payload)
        kind = "dict" if isinstance(inner, dict) else "list" if isinstance(inner, list) else "null"
        out(f"  {method}: {_status(reply)} elemento={kind}")

    out(" 5) POST sin firma ni sk (artist.getSimilar)")
    reply = reader.post_unsigned("artist.getSimilar", artist=TOP_TRACKS_ARTIST, limit=5)
    if reply is not None:
        items, _ = extract_items(reply.payload)
        out(f"  POST {_status(reply)} n={len(items)}")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Mide lecturas de Last.fm (M23)")
    parser.add_argument("--usuario", default="", help="usuario de Last.fm (necesario para R6)")
    parser.add_argument("--pasos", default=",".join(ALL_STEPS))
    parser.add_argument("--solo-privado", action="store_true", help="repite sólo R6")
    parser.add_argument("--limite-total-segundos", type=int, default=DEFAULT_TOTAL_LIMIT_SECONDS)
    return parser.parse_args(argv)


def main(
    argv: list[str] | None = None,
    *,
    http_client: httpx.Client | None = None,
    env: Mapping[str, str] | None = None,
    out: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    args = _parse_args(argv)
    steps = ["R6"] if args.solo_privado else [s.strip().upper() for s in args.pasos.split(",") if s.strip()]
    unknown = [step for step in steps if step not in ALL_STEPS]
    if not steps or unknown:
        out("RECHAZADO: --pasos vacío o con pasos desconocidos")
        return 2
    if args.solo_privado and not args.usuario:
        out("RECHAZADO: --solo-privado exige --usuario")
        return 2
    if args.limite_total_segundos < 1:
        out("RECHAZADO: --limite-total-segundos debe ser >= 1")
        return 2
    environment = os.environ if env is None else env
    api_key = environment.get("MELORA_LASTFM_API_KEY", "")
    if not api_key:
        out("RECHAZADO: falta MELORA_LASTFM_API_KEY en el entorno del contenedor")
        return 2

    # httpx registra la URL (con parámetros) a nivel INFO.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    owns_client = http_client is None
    http = http_client or httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=False)
    reader = Reader(http, api_key, out=out, sleep=sleep, clock=clock, total_limit=args.limite_total_segundos)
    runners: dict[str, Callable[[], None]] = {
        "R1": lambda: run_r1(reader, out),
        "R2": lambda: run_r2(reader, out),
        "R3": lambda: run_r3(reader, out),
        "R4": lambda: run_r4(reader, out),
        "R5": lambda: run_r5(reader, out),
        "R6": lambda: run_r6(reader, out, args.usuario),
        "R7": lambda: run_r7(reader, out, args.usuario or None),
        "R8": lambda: run_r8(reader, out, args.usuario),
    }
    try:
        out("Pasos: " + ", ".join(steps))
        for step in steps:
            if step in ("R6", "R8") and not args.usuario:
                out(f"{step} saltado: falta --usuario")
                continue
            runners[step]()
        out("Terminado")
        return 0
    except DeadlineReached:
        out("PARADO: límite total alcanzado")
        return 3
    except Exception as exc:  # noqa: BLE001 - un traceback podría imprimir datos de la petición
        out(f"ERROR inesperado del guion ({type(exc).__name__}); no se imprime el detalle")
        return 1
    finally:
        if owns_client:
            http.close()


if __name__ == "__main__":
    sys.exit(main())
