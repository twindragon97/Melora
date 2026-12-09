"""La bateria de integracion nunca ve el volumen real de copias ni arranca la nocturna.

Hermana de `tests/architecture/test_instance_root_is_redirected.py`. `docker-compose.yml` pasa
`MELORA_NIGHTLY_BACKUP_ENABLED=true` al servicio `api`; sin las guardas de `conftest.py`, una prueba que entrase
al `lifespan` haria un `pg_dump` real en `/backups`, el volumen real de copias. Esta prueba es la que avisa si
alguien quita la fixture `_nightly_backup_off` o la redireccion de `backup_dir` en `test_settings`.
"""

from __future__ import annotations

import os
from pathlib import Path

from melora.platform.config import NIGHTLY_BACKUP_ENABLED_ENV, BACKUP_DIR, Settings, load_settings

REAL_BACKUP_DIR = Path(BACKUP_DIR)


def test_el_entorno_de_la_bateria_tiene_la_nocturna_apagada() -> None:
    assert os.environ[NIGHTLY_BACKUP_ENABLED_ENV] == "false"
    assert load_settings().nightly_backup_enabled is False


def test_los_ajustes_de_prueba_salen_con_la_nocturna_apagada(test_settings: Settings) -> None:
    assert test_settings.nightly_backup_enabled is False


def test_los_ajustes_de_prueba_no_apuntan_al_volumen_real_de_copias(test_settings: Settings) -> None:
    backup_dir = Path(test_settings.backup_dir)

    assert backup_dir != REAL_BACKUP_DIR
    assert REAL_BACKUP_DIR not in backup_dir.parents
