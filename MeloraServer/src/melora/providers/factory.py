"""Construcción del proveedor de catálogo: el único sitio que importa `ytmusicapi`.

Separado del adaptador a propósito. `youtube_music.py` **recibe** un cliente y no
sabe construirlo, lo que tiene dos consecuencias que valen el módulo extra:

- La batería de pruebas corre **sin el paquete instalado**, porque el adaptador
  nunca lo importa.
- La construcción real, que necesita leer ajustes y puede fallar, vive donde se
  puede fallar bien: en el arranque.

AT-10 vigila que `ytmusicapi` no se importe fuera de `providers/`. Este módulo
está dentro, y es el único que lo hace.
"""

from __future__ import annotations

import logging
from typing import Any

from melora.providers.catalog import DEFAULT_LANGUAGE, resolve_language
from melora.providers.errors import UpstreamUnavailable
from melora.providers.youtube_music import YouTubeMusicCatalogProvider

logger = logging.getLogger(__name__)


def build_catalog_provider() -> YouTubeMusicCatalogProvider:
    """Construye el proveedor de YouTube Music.

    Sin credenciales: `ytmusicapi` funciona sin autenticar para búsqueda y
    lectura de álbumes, que es todo lo que M11 necesita. Autenticarlo serviría
    para la biblioteca personal de una cuenta de YouTube Music, y Melora no
    tiene ninguna ni la quiere -- la biblioteca es de Melora (D-03).

    Se importa dentro de la función y no arriba porque un fallo de importación
    aquí debe ser un fallo de **esta** operación, no de cargar el módulo: si
    `ytmusicapi` no está instalado, el servidor debe poder arrancar y decirlo al
    resolver, no morir al importar.
    """
    try:
        from ytmusicapi import YTMusic
    except ImportError as exc:  # pragma: no cover -- solo sin la dependencia
        raise UpstreamUnavailable(
            "ytmusicapi no está instalado: el catálogo de YouTube Music no está "
            "disponible."
        ) from exc

    default_client: Any = YTMusic()
    clients: dict[str, Any] = {DEFAULT_LANGUAGE: default_client}

    def client_for_language(language: str) -> Any:
        """Un cliente por idioma de la lista blanca, creado la primera vez que se pide.

        El de por defecto es el de siempre; el resto de operaciones no lo cambian.
        Se llama desde el bucle de eventos, así que el diccionario no se comparte
        entre hilos. Acotado por `SUPPORTED_LANGUAGES`: un idioma de fuera no crea
        nada.
        """
        language = resolve_language(language)
        if language not in clients:
            clients[language] = YTMusic(language=language)
        return clients[language]

    logger.info("proveedor de catálogo listo: YouTube Music (sin autenticar)")
    return YouTubeMusicCatalogProvider(default_client, client_for_language=client_for_language)
