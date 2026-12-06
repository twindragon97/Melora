"""Auditoría: el registro append-only de acciones sensibles.

`entry.py` es el dominio puro (los tipos y las reglas de contenido),
`store.py` escribe en `audit_event` y `retention.py` aplica la retención.
Nada de FastAPI aquí.
"""
