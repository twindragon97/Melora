"""Resolución de una pista a una grabación concreta (M11, `matching-baseline.md`).

El resolvedor no conoce Spotify ni YouTube Music: trabaja sobre el modelo
interno y sobre el puerto de `providers/` (invariante 6 del contrato, §14). Esa
separación es lo que permite el banco de regresión sin red.
"""
