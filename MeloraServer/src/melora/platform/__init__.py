"""Configuración, errores y logging.

Esta capa es Python puro: no importa `fastapi`, `starlette`, `pydantic` ni
`uvicorn` (ADR-0010 §1.4). Es la única capa que el resto del proyecto puede
importar sin restricciones.
"""
