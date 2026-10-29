"""Graba respuestas reales de Spotify, saneadas, para las pruebas sin red de M20.

Lo ejecuta el owner a mano (las pruebas nunca tocan la red). Escrito desde los
hechos medidos en docs/research/spotify-import-2026-10.md; no deriva de Downtify.

Ejemplo (PowerShell, desde MeloraServer):
    .venv\\Scripts\\python.exe tools\\record_spotify_fixtures.py --playlist URL --album URL --track URL
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

EMBED_URL = "https://open.spotify.com/embed/{kind}/{spotify_id}"
PATHFINDER_URL = "https://api-partner.spotify.com/pathfinder/v1/query"
PERSISTED_QUERY_HASH = "a65e12194ed5fc443a1cdebed5fabe33ca5b07b987185d63c72483867ad13cb4"
PAGE_SIZE = 100
MAX_PAGES = 200
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
REQUEST_TIMEOUT = httpx.Timeout(10.0, connect=5.0)

USER_MARKER = "owner-redacted"
USER_URI_MARKER = f"spotify:user:{USER_MARKER}"
REDACTED_USER = {
    "__typename": "User",
    "name": USER_MARKER,
    "uri": USER_URI_MARKER,
    "username": USER_MARKER,
}
# Claves que no deben sobrevivir en ningún sitio del documento.
SECRET_KEYS = frozenset({"accessToken", "accessTokenExpirationTimestampMs", "authorization"})
# `authors` es el dueño visible en el embed (el proveedor lee de ahí su nombre); `owner` y
# `creator` por si aparecen en otra forma del payload.
USER_KEYS = frozenset({"ownerV2", "addedBy", "authors", "owner", "creator"})

_USER_URI = re.compile(r"spotify:user:[^\s\"'<>/?#]+")
_BEARER = re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+")
_SPOTIFY_URL = re.compile(
    r"^(?:https?://open\.spotify\.com/(?:intl-[a-z]{2,3}(?:-[a-zA-Z]{2,4})?/)?"
    r"|spotify:)(?P<kind>playlist|album|track)[/:](?P<id>[0-9A-Za-z]{22})(?:[/?#].*)?$"
)
_NEXT_DATA = re.compile(
    r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL
)


class SanitizationError(Exception):
    """El documento todavía contiene algo que no debe llegar a disco."""


class RecordingError(Exception):
    """No se pudo grabar (enlace, red o forma inesperada de la respuesta)."""


def sanitize(document: Any, token: str | None, expiration_ms: int | str | None = None) -> Any:
    """Devuelve una copia sin token, sin su caducidad y sin datos de cuentas.

    Pura: no toca red ni disco. `token` es el valor a buscar literalmente en
    cualquier cadena, además de eliminar las claves de secretos por nombre.
    """
    return _sanitize_node(document, token, None if expiration_ms is None else str(expiration_ms))


def _sanitize_node(node: Any, token: str | None, expiration: str | None) -> Any:
    if isinstance(node, dict):
        cleaned: dict[str, Any] = {}
        for key, value in node.items():
            if key.lower() in {name.lower() for name in SECRET_KEYS}:
                continue
            if key in USER_KEYS:
                cleaned[key] = _redacted_user(value)
                continue
            cleaned[key] = _sanitize_node(value, token, expiration)
        return cleaned
    if isinstance(node, list):
        return [_sanitize_node(item, token, expiration) for item in node]
    if isinstance(node, str):
        return _sanitize_text(node, token, expiration)
    return node


def _redacted_user(original: Any) -> Any:
    if original is None:
        return None
    if isinstance(original, list):
        return [dict(REDACTED_USER) for _ in original]
    return dict(REDACTED_USER)


def _sanitize_text(text: str, token: str | None, expiration: str | None) -> str:
    if token:
        text = text.replace(token, "token-redacted")
    if expiration:
        text = re.sub(rf"(?<!\d){re.escape(expiration)}(?!\d)", "expiry-redacted", text)
    text = _BEARER.sub("Bearer token-redacted", text)
    return _USER_URI.sub(USER_URI_MARKER, text)


def assert_clean(document: Any, token: str | None) -> None:
    """Aborta si el texto serializado todavía contiene el token original."""
    if not token:
        return
    serialized = json.dumps(document, ensure_ascii=False)
    if token in serialized or json.dumps(token)[1:-1] in serialized:
        raise SanitizationError("El token sigue presente tras sanear; no se escribe nada.")


def fixture_name(kind: str, spotify_id: str, part: str) -> str:
    """`part` es `embed` o `page-<n>`."""
    return f"{kind}-{spotify_id}-{part}.json"


def parse_spotify_link(link: str, expected_kind: str) -> str:
    match = _SPOTIFY_URL.match(link.strip())
    if match is None or match["kind"] != expected_kind:
        raise RecordingError(f"El enlace no es una URL/URI de Spotify de tipo {expected_kind}.")
    return match["id"]


def extract_next_data(html: str) -> dict[str, Any]:
    match = _NEXT_DATA.search(html)
    if match is None:
        raise RecordingError("El embed no contiene __NEXT_DATA__.")
    return json.loads(match.group(1))


def extract_session(next_data: dict[str, Any]) -> tuple[str, int | None]:
    try:
        session = next_data["props"]["pageProps"]["state"]["settings"]["session"]
        return session["accessToken"], session.get("accessTokenExpirationTimestampMs")
    except (KeyError, TypeError) as error:
        raise RecordingError("El embed no trae el token donde se esperaba.") from error


def _get(client: httpx.Client, url: str, **kwargs: Any) -> httpx.Response:
    response = client.get(url, **kwargs)
    if response.status_code != 200:
        # Solo el estado: la URL de pathfinder y las cabeceras pueden llevar datos sensibles.
        raise RecordingError(f"Respuesta HTTP {response.status_code} de {httpx.URL(url).host}.")
    return response


def fetch_embed(client: httpx.Client, kind: str, spotify_id: str) -> dict[str, Any]:
    response = _get(
        client,
        EMBED_URL.format(kind=kind, spotify_id=spotify_id),
        headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
    )
    return extract_next_data(response.text)


def fetch_playlist_pages(client: httpx.Client, spotify_id: str, token: str) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    offset = 0
    while len(pages) < MAX_PAGES:
        variables = {
            "uri": f"spotify:playlist:{spotify_id}",
            "offset": offset,
            "limit": PAGE_SIZE,
            "enableWatchFeedEntrypoint": False,
            "includeEpisodeContentRatingsV2": False,
        }
        extensions = {"persistedQuery": {"version": 1, "sha256Hash": PERSISTED_QUERY_HASH}}
        response = _get(
            client,
            PATHFINDER_URL,
            params={
                "operationName": "fetchPlaylist",
                "variables": json.dumps(variables, separators=(",", ":")),
                "extensions": json.dumps(extensions, separators=(",", ":")),
            },
            headers={
                "User-Agent": USER_AGENT,
                "Accept-Language": "en-US,en;q=0.9",
                "Authorization": f"Bearer {token}",
                "app-platform": "WebPlayer",
            },
        )
        page = response.json()
        pages.append(page)
        content = (page.get("data") or {}).get("playlistV2", {}).get("content") or {}
        items = content.get("items") or []
        offset += len(items)
        if not items or offset >= int(content.get("totalCount", 0)):
            break
    return pages


def record_link(client: httpx.Client, kind: str, link: str) -> tuple[dict[str, Any], str]:
    """Devuelve ({nombre: documento saneado}, token) de un enlace; no escribe nada."""
    spotify_id = parse_spotify_link(link, kind)
    embed = fetch_embed(client, kind, spotify_id)
    token, expiration = extract_session(embed)
    documents = {fixture_name(kind, spotify_id, "embed"): embed}
    if kind == "playlist":
        for number, page in enumerate(fetch_playlist_pages(client, spotify_id, token)):
            documents[fixture_name(kind, spotify_id, f"page-{number}")] = page
    sanitized = {name: sanitize(doc, token, expiration) for name, doc in documents.items()}
    for document in sanitized.values():
        assert_clean(document, token)
    return sanitized, token


def write_fixtures(output_dir: Path, documents: dict[str, Any], recorded_at: datetime) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = output_dir / "manifest.json"
    previous: dict[str, Any] = {}
    if manifest_path.exists():
        previous = json.loads(manifest_path.read_text(encoding="utf-8")).get("files", {})
    for name, document in documents.items():
        (output_dir / name).write_text(
            json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        previous[name] = {"recorded_at": recorded_at.isoformat()}
    manifest = {"updated_at": recorded_at.isoformat(), "files": dict(sorted(previous.items()))}
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Graba respuestas reales de Spotify (embed y pathfinder), les quita el token y los "
            "datos de cuentas, y las guarda como JSON para las pruebas sin red de Melora."
        ),
    )
    parser.add_argument("--playlist", action="append", default=[], metavar="URL",
                        help="Playlist a grabar (embed y todas las paginas). Repetible.")
    parser.add_argument("--album", action="append", default=[], metavar="URL",
                        help="Album a grabar (solo embed). Repetible.")
    parser.add_argument("--track", action="append", default=[], metavar="URL",
                        help="Cancion a grabar (solo embed). Repetible.")
    parser.add_argument("--out", type=Path, default=Path("tests/fixtures/spotify"),
                        help="Directorio de salida (por defecto tests/fixtures/spotify).")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    links = [("playlist", u) for u in args.playlist] + [("album", u) for u in args.album] + [
        ("track", u) for u in args.track
    ]
    if not links:
        print("Nada que grabar: indica --playlist, --album o --track.", file=sys.stderr)
        return 2
    collected: dict[str, Any] = {}
    try:
        with httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=False) as client:
            for kind, link in links:
                documents, _ = record_link(client, kind, link)
                collected.update(documents)
                print(f"Leido {kind}: {len(documents)} documento(s).")
    except (RecordingError, SanitizationError, httpx.HTTPError, ValueError) as error:
        print(f"Abortado sin escribir nada: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    write_fixtures(args.out, collected, datetime.now(timezone.utc))
    print(f"Escritos {len(collected)} fichero(s) y manifest.json en {args.out}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
