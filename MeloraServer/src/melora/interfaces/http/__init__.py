"""Única capa que puede importar `fastapi`, `starlette` y `pydantic`
(ADR-0010 §1.4). Traduce entre HTTP y la API plana de los módulos de
dominio; no contiene reglas de negocio.
"""
