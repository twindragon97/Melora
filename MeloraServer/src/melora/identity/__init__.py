"""Identity & Access (módulo 1 de ADR-0003 §64).

Cuentas, contraseñas, login, sesiones y bootstrap del Owner. M3 solo
implementa el mínimo del roadmap (`docs/specifications/m3-login.md`):
Argon2id (`passwords.py`) y el bootstrap del Owner (`bootstrap.py`). API
plana de Python, sin nada del framework web (ADR-0010 §1.4).
"""

from __future__ import annotations
