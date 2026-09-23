"""Errores de dominio del núcleo técnico.

Ninguna excepción de este módulo depende del framework web (ADR-0010 §1.4):
la capa `interfaces/http/` es responsable de traducirlas a respuestas HTTP
cuando corresponda; los entrypoints de consola las traducen a códigos de
salida distintos de cero.
"""

from __future__ import annotations


class MeloraError(Exception):
    """Base de todos los errores de dominio de Melora."""


class ConfigurationError(MeloraError):
    """Falta una variable de entorno obligatoria o su valor es inválido."""


class DatabaseUnavailableError(MeloraError):
    """No fue posible conectar con PostgreSQL."""


class MigrationLockTimeoutError(MeloraError):
    """No se pudo obtener el advisory lock de migraciones dentro del plazo."""


class SchemaMismatchError(MeloraError):
    """La versión de esquema de la base de datos no coincide con la del código."""
