"""El llavero se carga en el arranque, no la primera vez que hace falta.

ADR-0006 §10: "si no existe ninguna en el primer arranque, el servidor genera
una y la escribe ... avisando en el log de que debe respaldarse". Durante M5b su
primer llamador en producción fue `melora delete-user`, así que la clave maestra
nacía la primera vez que alguien borraba un usuario.

La diferencia no es cosmética: el aviso de respaldar la clave aparecía a mitad
de un borrado en vez de en el primer arranque, y un llavero que simplemente no
estaba montado se descubría tarde, justo cuando ya hacía falta. Esta prueba fija
el momento.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from melora.entrypoints import api_entrypoint
from melora.platform.config import Settings


async def test_el_arranque_crea_la_clave_maestra_si_no_existe(
    test_db_env: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Primer arranque sin llavero: se genera, y queda escrito antes de servir."""
    key_file = tmp_path / "llavero" / "secret.key"
    monkeypatch.setenv("MELORA_SECRET_KEY_FILE", str(key_file))
    monkeypatch.delenv("MELORA_SECRET_KEY", raising=False)

    assert not key_file.exists()

    await api_entrypoint._load_keyring_or_fail(test_db_env)

    assert key_file.exists(), (
        "la clave tiene que nacer en el arranque, no la primera vez que una "
        "operación la necesita"
    )


async def test_el_arranque_reutiliza_la_clave_existente(
    test_db_env: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un segundo arranque no la regenera: una clave nueva no descifraría nada."""
    key_file = tmp_path / "llavero" / "secret.key"
    monkeypatch.setenv("MELORA_SECRET_KEY_FILE", str(key_file))
    monkeypatch.delenv("MELORA_SECRET_KEY", raising=False)

    await api_entrypoint._load_keyring_or_fail(test_db_env)
    primera = key_file.read_bytes()

    await api_entrypoint._load_keyring_or_fail(test_db_env)

    assert key_file.read_bytes() == primera
