"""Normalizador de URL de artwork del proveedor, versión 1 (m27-artwork §1.1).

Un único parser, `httpx.URL`, el mismo que usará el descargador de S3: si dos
parsers discreparan sobre el host de una URL, la lista de permitidos se podría
esquivar (auditoría M2/L4). No hace E/S.
"""

from __future__ import annotations

import ipaddress
from typing import Literal

import httpx

ARTWORK_URL_NORMALIZER_VERSION = 1

#: Hosts de imagen permitidos. `i.ytimg.com` queda fuera hasta que S1b mida si
#: `get_song_details` lo usa (m27-artwork §1.3).
ALLOWED_ARTWORK_HOSTS = frozenset(
    {"yt3.googleusercontent.com", "lh3.googleusercontent.com", "yt3.ggpht.com"}
)

ArtworkKind = Literal["cover", "artist"]


def strip_size_suffix(url: str) -> str | None:
    """La URL sin consulta ni sufijo de tamaño, o `None` si no se acepta.

    El id de la imagen nunca contiene `=`, así que el sufijo es todo lo que
    sigue al último `=` (`...=w544-h544-l90-rj`). Se rechaza: lo que no es
    `https`, un puerto distinto de 443, el `userinfo`, una IP literal y todo
    host fuera de la lista.
    """
    try:
        parsed = httpx.URL(url)
    except (httpx.InvalidURL, ValueError):
        return None
    if parsed.scheme != "https" or parsed.userinfo:
        return None
    if parsed.port not in (None, 443):
        return None
    host = parsed.host
    if _is_ip_literal(host) or host not in ALLOWED_ARTWORK_HOSTS:
        return None
    path = parsed.path
    if "=" in path:
        path = path[: path.rindex("=")]
    if len(path) <= 1:
        return None
    return f"https://{host}{path}"


def canonical_source_url(url: str, kind: ArtworkKind) -> str | None:
    """`source_url_canonical`: la URL sin sufijo más el tipo (el de artista lleva `-p`)."""
    base = strip_size_suffix(url)
    return None if base is None else f"{kind}:{base}"


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True
