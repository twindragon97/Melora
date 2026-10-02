"""Auditoría (ADR-0006 §13): el registro append-only de acciones sensibles.

`entry.py` es el dominio puro (los tipos y las reglas de contenido de §13.1),
`store.py` escribe en `audit_event` y `retention.py` aplica la retención de
§13.5. Nada de FastAPI aquí (ADR-0010 §1.4).
"""
