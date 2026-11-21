"""El error de la copia de seguridad, en su propio modulo para que no haya ciclo de importes.

Vivia en `database_dump.py`, y eso obligaba a `file_copy` a importar de alli --y a `database_dump` a esconder
un import dentro de una funcion para romper el ciclo--. Peor aun de cara a P2d: la exportacion del diario vive
dentro de `platform/security_journal/` por la prueba de escritor unico, y haria que ese paquete dependiera del
modulo del volcado. Un modulo sin dependencias propias lo evita de raiz.
"""

from __future__ import annotations


class BackupError(RuntimeError):
    """La copia no se pudo completar; si llego a crearse, su directorio se queda en `.partial`."""
