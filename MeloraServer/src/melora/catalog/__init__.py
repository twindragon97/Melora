"""Dominio de catálogo compartido: artista, álbum, pista (M6).

Python puro: nada de aquí importa FastAPI ni nada de `interfaces/` (AT-1..
AT-3 lo comprueban por análisis estático). `docs/specifications/m6-catalog.md`
§7 pasos 1-3 es la referencia; `docs/decisions/0001-canonical-music-identity.md`
fija el modelo.
"""

from __future__ import annotations
