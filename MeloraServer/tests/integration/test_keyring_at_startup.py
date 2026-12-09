"""El llavero se carga en el arranque, no la primera vez que hace falta.

Si no existe ninguna clave en el primer arranque, el servidor genera una y la
escribe, avisando en el log de que debe respaldarse. Si el llavero se cargara
solo al primer uso (por ejemplo, en `melora delete-user`), la clave maestra
nacería la primera vez que alguien borrara un usuario.

La diferencia no es cosmética: el aviso de respaldar la clave aparecía a mitad
de un borrado en vez de en el primer arranque, y un llavero que simplemente no
estaba montado se descubría tarde, justo cuando ya hacía falta. Esta prueba fija
el momento.
"""

from __future__ import annotations

import base64
import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from melora.entrypoints import api_entrypoint
from melora.platform.config import Settings
from melora.platform.errors import KeyringUnavailableError
from tests.integration.test_owner_bootstrap import _truncate_identity_tables


@pytest.fixture(autouse=True)
async def _sin_valor_de_comprobacion(test_db_env: Settings):
    """Cada prueba trae su propio `tmp_path`, o sea su propia clave maestra.

    El valor de comprobacion de la clave es por base de datos, y `melora_ci` la
    comparten todas: sin esto, la segunda prueba choca con la clave de la
    primera. En produccion el llavero es estable y ese choque seria justo lo
    que la comprobacion existe para detectar.
    """
    await _borrar_estado_que_depende_de_la_clave(test_db_env)
    yield
    await _borrar_estado_que_depende_de_la_clave(test_db_env)


async def _borrar_estado_que_depende_de_la_clave(settings: Settings) -> None:
    """Deja la base como en un primer arranque: sin nada que dependa de una version de clave.

    `read_key_versions_in_use` (L-B) mira `user_tombstone`, `lastfm_link*`,
    `app_user` y `security_journal_entry`; si cualquiera tiene filas, un llavero
    ausente se trata como llavero perdido y el arranque se niega -- que es lo
    correcto en produccion, pero falso como premisa de "primer arranque" en la
    `melora_ci` compartida. Se reutiliza la lista de `test_owner_bootstrap`
    (todas las tablas que cuelgan de `app_user`, sin `CASCADE`) y se anaden las
    del diario y la lapida.
    """
    await _truncate_identity_tables(settings)
    engine = create_async_engine(settings.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE user_tombstone, security_journal_entry"))
            await connection.execute(text("DELETE FROM keyring_check"))
    finally:
        await engine.dispose()


async def test_un_usuario_con_digest_y_sin_fichero_de_clave_se_niega_a_generar_otra(
    test_db_env: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """L-B: un llavero perdido con digests guardados no genera una clave nueva."""
    user_id = uuid.uuid4()
    engine = create_async_engine(test_db_env.owner_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO app_user (id, username, email, display_name, password_hash, "
                    "role, status, created_at, updated_at, subject_digest, digest_key_version) "
                    "VALUES (:id, 'kr-lb', 'kr-lb@example.test', 'LB', "
                    "'$argon2id$v=19$m=19456,t=2,p=1$c2FsdHNhbHRzYWx0$aGFzaGhhc2hoYXNo', "
                    "'listener', 'active', now(), now(), "
                    "sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8')), 1)"
                ),
                {"id": user_id},
            )
    finally:
        await engine.dispose()

    key_file = tmp_path / "llavero" / "secret.key"
    monkeypatch.setenv("MELORA_SECRET_KEY_FILE", str(key_file))
    monkeypatch.delenv("MELORA_SECRET_KEY", raising=False)

    with pytest.raises(KeyringUnavailableError):
        await api_entrypoint._load_keyring_or_fail(test_db_env)

    assert not key_file.exists()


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


async def test_el_arranque_se_niega_con_una_clave_maestra_distinta(
    test_db_env: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Arrancar con la clave equivocada no puede pasar en silencio.

    El fallo cerrado ante una clave ausente cubre la que **falta**. Restaurar un backup
    en un anfitrion nuevo y poner cualquier base64 de 32 bytes en
    `MELORA_SECRET_KEY` pasaba: `key_versions_in_use - keyring.versions` es
    vacio mientras el llavero tenga la version 1, sin comprobar que sea *esa*.
    Y con la clave equivocada `compute_subject_digest` no vuelve a coincidir con
    ningun `user_tombstone`, asi que la seudonimizacion acuna seudonimos nuevos
    para las mismas personas.
    """
    primera = tmp_path / "primera" / "secret.key"
    monkeypatch.setenv("MELORA_SECRET_KEY_FILE", str(primera))
    monkeypatch.delenv("MELORA_SECRET_KEY", raising=False)
    await api_entrypoint._load_keyring_or_fail(test_db_env)

    # Otro anfitrion, otra clave, la misma base de datos restaurada.
    otra = tmp_path / "otra" / "secret.key"
    otra.parent.mkdir(parents=True)
    otra.write_bytes(base64.b64encode(os.urandom(32)))
    otra.chmod(0o600)
    monkeypatch.setenv("MELORA_SECRET_KEY_FILE", str(otra))

    with pytest.raises(KeyringUnavailableError) as excinfo:
        await api_entrypoint._load_keyring_or_fail(test_db_env)

    assert "restaure el llavero" in str(excinfo.value)
