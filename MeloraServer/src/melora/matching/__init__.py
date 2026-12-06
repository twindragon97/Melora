"""Resolución de una pista a una grabación concreta.

El resolvedor no conoce Spotify ni YouTube Music: trabaja sobre el modelo
interno y sobre el puerto de `providers/`. Esa
separación es lo que permite el banco de regresión sin red.
"""
