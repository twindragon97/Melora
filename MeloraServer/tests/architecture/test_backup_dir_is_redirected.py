"""La bateria nunca ve el volumen real de copias por omision.

Espejo de `test_instance_root_is_redirected.py`. Si alguien quita la fixture autouse de
`tests/conftest.py`, `load_settings()` y `create_app()` sin ajustes vuelven a apuntar a `/backups`, el
volumen del owner (puede ser su disco externo): una prueba que llegue al camino de copia escribiria ahi,
y ya ocurrio dos veces. Esta prueba es la que avisa.
"""

from __future__ import annotations

from pathlib import Path

from melora.platform import config
from melora.platform.config import Settings, load_settings

REAL_BACKUP_DIR = Path("/backups")


def _is_real(value: str) -> bool:
    path = Path(value)
    return path == REAL_BACKUP_DIR or REAL_BACKUP_DIR in path.parents


def test_la_funcion_del_directorio_de_copias_esta_redirigida() -> None:
    assert not _is_real(str(config.backup_volume_directory()))


def test_load_settings_no_ve_el_volumen_real() -> None:
    assert not _is_real(load_settings().backup_dir)


def test_settings_construido_a_mano_no_ve_el_volumen_real() -> None:
    settings = load_settings()
    fields = {name: getattr(settings, name) for name in Settings.__dataclass_fields__ if name != "backup_dir"}

    assert not _is_real(Settings(**fields).backup_dir)
