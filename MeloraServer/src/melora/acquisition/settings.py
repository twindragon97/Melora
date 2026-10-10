"""La cuota de solicitudes activas por usuario (D-57), configuración y no constante.

ADR-0005 §5.7: *"Configurable a nivel de servidor. No hay ningún valor rígido en
código."* `max_active_requests_per_user` es `None` cuando el operador no lo ha
fijado, y `None` significa **sin cuota**, no "cero" ni un límite inventado por
este código. Inventar un número aquí convertiría una decisión de producto que
todavía no se ha tomado en un hecho silencioso.

Aparte de `platform/config.py` por el mismo motivo que `matching/settings.py`:
el dominio declara la forma del ajuste; `platform/config.py` sabe leer
variables de entorno.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AcquisitionSettings:
    """Todo lo ajustable del pipeline de admisión, en un sitio."""

    #: `None` = sin cuota. Un entero fija el máximo de solicitudes **activas**
    #: (ADR-0005 §5.7, tabla de "Activas"): `job_requester.state = 'active'`
    #: sobre un job no terminal. Las diferidas, históricas y lo que ya está
    #: `available` nunca cuentan.
    max_active_requests_per_user: int | None = None
