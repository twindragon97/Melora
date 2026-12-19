"""Errores de dominio del núcleo técnico.

Ninguna excepción de este módulo depende del framework web:
la capa `interfaces/http/` es responsable de traducirlas a respuestas HTTP
cuando corresponda; los entrypoints de consola las traducen a códigos de
salida distintos de cero.
"""

from __future__ import annotations


class MeloraError(Exception):
    """Base de todos los errores de dominio de Melora."""


class ConfigurationError(MeloraError):
    """Falta una variable de entorno obligatoria o su valor es inválido."""


class KeyringUnavailableError(ConfigurationError):
    """Falta el llavero, o le falta una versión de clave de la que depende el estado guardado.

    Subclase de `ConfigurationError` para que los entrypoints, que ya la
    traducen a una salida distinta de cero, la traten igual sin código nuevo.
    Tiene tipo propio para que un test pueda afirmar **este** fallo cerrado
    y no cualquier otro error de configuración: un test que aceptara
    `ConfigurationError` a secas aprobaría también con una clave mal escrita.
    """


class DatabaseUnavailableError(MeloraError):
    """No fue posible conectar con PostgreSQL."""


class DatabaseRejectedError(MeloraError):
    """PostgreSQL respondió y rechazó la conexión: credencial rechazada o base inexistente.

    A diferencia de `DatabaseUnavailableError`, reintentar no lo arregla: hay que corregir la
    configuración. El mensaje nombra roles y variables, nunca valores secretos.
    """


class MigrationLockTimeoutError(MeloraError):
    """No se pudo obtener el advisory lock de migraciones dentro del plazo."""


class OwnerBootstrapLockTimeoutError(MeloraError):
    """No se pudo obtener el advisory lock de bootstrap del Owner (clave 2) a tiempo."""


class PersonalizationLockTimeoutError(DatabaseUnavailableError):
    """No se pudo obtener a tiempo un advisory lock de personalización (clave 16 o 17).

    Es un `DatabaseUnavailableError`: las rutas que ya traducen ése a 503 traducen también éste.
    """


class SchemaMismatchError(MeloraError):
    """La versión de esquema de la base de datos no coincide con la del código."""


class WeakPasswordError(MeloraError):
    """La contraseña no cumple la política mínima de contraseñas.

    Nunca lleva la contraseña en el mensaje: quien la capture (bootstrap del
    Owner, y más adelante registro/cambio de contraseña) la traduce a un
    error de más alto nivel sin volver a citarla.
    """
